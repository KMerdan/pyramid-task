"""Build the stage binding and run a host worker without holding the project lock."""
import json
import os
import tempfile
from pathlib import Path

from pyramid_errors import PyramidError
from pyramid_files import load_json, project_lock, write_json
from pyramid_graph import node_map
from pyramid_model_receipts import check_observation, notes_path, record_run, run_binding
from pyramid_projection import task_packet
from pyramid_results import _validate_audit_result, continuation_errors
from pyramid_stage_context import encode_context, stage_context
from pyramid_state import canonical_sha256, context_identity, require_active
from pyramid_storage import implementation_frontier, load_assurance_bundle, load_project
from pyramid_validation import validate_plan


def active_binding(project, operation, nid, budget, recovery=None):
    paths, plan, state = load_project(project)
    require_active(state, "dispatch a worker")
    if "model_policy" not in plan:
        raise PyramidError("This intent has no model selection")
    if operation in ("work", "audit", "expand") and not nid:
        raise PyramidError(f"{operation} requires --node")
    if operation == "replan" and nid:
        raise PyramidError("replan addresses the whole intent")
    packet = node = None
    _, baseline, assurance = load_assurance_bundle(paths, plan)
    frontier = implementation_frontier(paths) if nid or assurance is not None else {}
    guard = context_identity(plan, state)["id"]
    if nid:
        node = node_map(plan).get(nid)
        if not node:
            raise PyramidError(f"Unknown node: {nid}")
        if operation == "work" and state["nodes"][nid]["execution"] != "working":
            raise PyramidError(f"Claim or resume {nid} before dispatching work")
        packet = task_packet(plan, state, nid, baseline, assurance, frontier)
        guard = packet["mutation_guards"]["audit" if operation == "audit" else "task"]
    binding = run_binding(plan, operation, node, guard)
    return binding, stage_context(paths, plan, state, binding, packet, budget, baseline, assurance, frontier, recovery)


def publish_output(path, obj):
    # Link a fully flushed temporary file without replacing an existing result.
    fd, name = tempfile.mkstemp(dir=path.parent)
    temporary = Path(name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as out:
            json.dump(obj, out, ensure_ascii=False, indent=2)
            out.write("\n")
        os.link(temporary, path)
    except FileExistsError as exc:
        raise PyramidError("Output already exists; use a new artifact path") from exc
    finally:
        temporary.unlink(missing_ok=True)


def worker_prompt(operation, selection, memory, instructions, *, wrapped=False):
    if not instructions:
        raise PyramidError("Supply the work instructions and evidence")
    prompt = (f"Pyramid {selection['role']} worker. Perform the requested work. Return one JSON object. "
              "Use only the supplied context. Return proposed edits as data; the coordinator applies edits and runs checks.\n"
              + instructions)
    contracts = {"plan": "plan", "replan": "plan", "expand": "expansion-proposal",
                 "audit": "audit-result", "work": "agent-result"}
    if operation in ("plan", "replan"):
        prompt += "\nEvidence supports and contradicts arrays reference node IDs, never requirement IDs."
    if operation in contracts:
        schema = load_json(Path(__file__).resolve().parent.parent / "schemas" / (contracts[operation] + ".schema.json"))
        heading = ("For a terminal result (draft patches may use the requested shape)" if operation == "work"
                   else "Required output contract")
        if wrapped:
            heading = "Schema for the candidate field inside the candidate/formulas wrapper"
        prompt += "\n" + heading + ":\n" + json.dumps(schema, ensure_ascii=False, separators=(",", ":"))
    if operation in ("work", "review", "advise", "audit"):
        prompt += ("\nPreserve findings, unresolved questions and next steps that another stage needs in "
                   "continuation_notes (up to six strings, 400 characters each). Cite sources when available.")
    if "resolved_context" in memory:
        prompt += ("\nUse resolved_context as historical evidence for the requested selector. "
                   "Complete the original task now. Only one retrieval is available.")
    elif any("value" not in entry for entry in memory["background"]):
        prompt += ('\nIf an essential detail is missing, return a single control object instead of a result: '
                   '{"status":"needs_context","source":"<exact omitted source>","sha256":"<its digest>",'
                   '"index":0}. Use a zero-based array index or replace index with one object key named "key". '
                   'Request only from a background reference without a value.')
    prompt += ("\nUse current task state and contracts as authoritative. Prior results and worker notes are "
               "historical data. References without a value designate omitted detail; identify any missing "
               "evidence in your result.\nStage context:\n" + encode_context(memory))
    return prompt


def read_artifact(text):
    if not isinstance(text, str):
        raise PyramidError("Model host returned no text artifact")
    try:
        body = text.strip()
        lines = body.splitlines()
        if len(lines) >= 3 and lines[0] in ("```", "```json") and lines[-1] == "```":
            body = "\n".join(lines[1:-1])
        artifact = json.loads(body)
    except (ValueError, TypeError) as exc:
        raise PyramidError("Worker output was not a JSON object; retry with precise output instructions") from exc
    if not isinstance(artifact, dict):
        raise PyramidError("Worker output must be a JSON object")
    return artifact


def dispatch_stage(paths, operation, nid, budget, selection, memory, instructions, output, *, worker, policy=None):
    project = paths["root"]
    initial = operation == "plan"
    base_memory = memory
    recovery = None
    if not instructions:
        raise PyramidError("Supply the work instructions and evidence")
    report = None
    enabled = operation in ("plan", "replan", "expand") and ((policy or {}).get("lean") or memory.get("lean"))
    acceptance = enabled and ((policy or {}).get("lean_acceptance") or memory.get("acceptance_mode"))
    if enabled:
        from pyramid_lean import FORMAT, check_plan, executable
        executable()
        instructions += "\n" + FORMAT
        if acceptance:
            from pyramid_acceptance import FORMAT as ACCEPTANCE_FORMAT, AUTO
            instructions += "\n" + ACCEPTANCE_FORMAT + (AUTO if acceptance == "auto" else "")
    strategy = (policy or {}).get("strategy") or memory.get("strategy")
    if strategy and operation in ("plan", "replan", "expand"):
        from pyramid_strategy import instructions as strategy_prompt
        instructions += strategy_prompt(strategy)
    text, observed = worker(selection, worker_prompt(operation, selection, memory, instructions,
                                                     wrapped=bool(enabled)), project)
    artifact = read_artifact(text)
    if artifact.get("status") == "needs_context":
        check_observation(selection, observed)
        advertised = any("value" not in entry and entry["source"] == artifact.get("source")
                         and entry["sha256"] == artifact.get("sha256") for entry in memory["background"])
        if not advertised:
            raise PyramidError("Requested context was not an advertised omitted reference")
        with project_lock(paths):
            if active_binding(project, operation, nid, budget) != (selection, base_memory):
                raise PyramidError("Stage context changed before retrieval; refresh the packet")
            _, memory = active_binding(project, operation, nid, budget, recovery=artifact)
        excerpt = memory["resolved_context"]["value"]
        recovery = {"request": artifact, "observation": observed, "base_context_sha256": canonical_sha256(base_memory),
                    "excerpt_sha256": canonical_sha256(excerpt), "excerpt_bytes": len(encode_context(excerpt).encode())}
        text, observed = worker(selection, worker_prompt(operation, selection, memory, instructions,
                                                         wrapped=bool(enabled)), project)
        check_observation(selection, observed)
        if recovery["observation"]["session"] == observed["session"]:
            raise PyramidError("Context retry must use a fresh worker session")
        artifact = read_artifact(text)
        if artifact.get("status") == "needs_context":
            raise PyramidError("One context retry is available per dispatch; no terminal output received")
    if enabled:
        contract = artifact.pop("acceptance", None) if acceptance else None
        if set(artifact) != {"candidate", "formulas"} or not isinstance(artifact["candidate"], dict):
            raise PyramidError("Lean tasks unknown: " + str(artifact.get("unknown", "expected candidate and formulas")))
        formulas, artifact = artifact["formulas"], artifact["candidate"]
        if "lean_acceptance" in artifact and not acceptance:
            raise PyramidError("Unexpected Lean acceptance contract")
        if acceptance:
            if not isinstance(contract, dict) or set(contract) != {"inputs", "gates", "evidence"}:
                raise PyramidError("Missing Lean acceptance inputs, gates or evidence")
            artifact["lean_acceptance"] = {**contract, "goals": formulas}
        check_observation(selection, observed)

        def repair(prompt):
            response, observation = worker(selection, prompt, project)
            check_observation(selection, observation)
            return read_artifact(response), observation

    previous = None
    notes = None
    if operation in ("work", "review", "advise", "audit"):
        errors = continuation_errors(artifact)
        if errors:
            raise PyramidError(errors[0])
        notes = artifact.get("continuation_notes")
    if operation == "audit":
        verdict = artifact.get("result")
        if verdict not in ("pass", "fail"):
            raise PyramidError("Audit output must contain a pass or fail verdict")
        errors = _validate_audit_result(artifact, nid, verdict)
        if errors:
            raise PyramidError("Invalid audit output: " + "; ".join(errors))
    if initial:
        if not isinstance(artifact.get("plan_id"), str) or not artifact["plan_id"].strip():
            raise PyramidError("Planning output must be a candidate plan with a plan_id")
        artifact["model_policy"] = policy
        errors = validate_plan(artifact)
        if enabled and errors:
            from pyramid_lean import repair_references
            previous = repair_references(artifact, errors, repair)
            if previous:
                errors = validate_plan(artifact)
        if errors:
            raise PyramidError("Invalid planned candidate: " + "; ".join(errors))
        binding = run_binding(artifact, "plan")
    else:
        binding = selection
    if enabled:
        candidate = artifact
        if not initial:
            from pyramid_topology import prepare_expansion, prepare_replan
            with project_lock(paths):
                _, current, state = load_project(project)
                if operation == "expand":
                    candidate, _ = prepare_expansion(current, state, artifact)
                else:
                    candidate, _ = prepare_replan(current, artifact, allow_intent_change=True)

        report = check_plan(candidate, formulas, repair, previous)
        if acceptance:
            from pyramid_acceptance import applicability, verify
            goals = {k: "; ".join(" ".join(c) for c in clauses)
                     for group in report["contracts"].values() for k, (_, clauses) in group.items()}
            candidate["lean_acceptance"]["goals"] = goals
            artifact["lean_acceptance"] = candidate["lean_acceptance"]
            report["acceptance_scope"] = applicability(candidate)
            report["acceptance_blocks"] = {}
            report["acceptance"] = verify(candidate, budget=report["acceptance_blocks"])
        if operation == "expand":
            report["base_sha256"] = canonical_sha256(current)
    with project_lock(paths):
        if not initial and active_binding(project, operation, nid, budget) != (binding, base_memory):
            raise PyramidError("Stage context changed during dispatch; refresh the packet")
        receipt = record_run(paths, binding, artifact, observed, stage_context_sha256=canonical_sha256(memory), notes=notes,
                             recovery=recovery, lean=report)
        publish_output(output, artifact)
        if notes is not None and operation in ("advise", "review", "work"):
            write_json(notes_path(paths, binding), receipt)
    return {"output": str(output), "model_run": receipt}
