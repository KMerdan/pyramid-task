"""Build the stage binding and run a host worker without holding the project lock."""
import json
import os
import tempfile
from pathlib import Path

from pyramid_coverage_policy import coverage_blockers
from pyramid_errors import PyramidError
from pyramid_disclosure import compare_decision, describe, draft_context, draft_prompt, local_count, redact
from pyramid_activity import record_stage
from pyramid_model_activity import observe_dispatch
from pyramid_assurance_contracts import RUNTIME_VERSION
from pyramid_review import check_proof_bundle, check_size, focused_review
from pyramid_files import load_json, nested_too_deeply, parse_json, project_lock, write_json
from pyramid_graph import node_map
from pyramid_model_receipts import check_observation, helper_path, save_notes, record_run, run_binding
from pyramid_projection import task_packet
from pyramid_probe_spec import has_probes, work_spec_errors
from pyramid_rule_scope import has_mandatory
from pyramid_results import _validate_audit_result, continuation_errors
from pyramid_stage_context import PacketTooLarge, budget_report, encode_context, omitted, stage_context
from pyramid_state import canonical_sha256, context_identity, require_active
from pyramid_storage import implementation_frontier, load_assurance_bundle, load_project
from pyramid_validation import validate_candidate


class ContextRequested(PyramidError):
    """The worker asked for one more record, and the approval covered a single request."""

    def __init__(self, recovery):
        super().__init__("Check needs one more record. Review the request before authorizing another send")
        self.recovery = recovery


def active_binding(project, operation, nid, budget, recovery=None, *, profile="full", compare_notes=None, preview=False):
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
        if operation == "work" and (has_probes(plan) or has_mandatory(plan, state)):
            from pyramid_probe_gate import require_current_dependencies
            require_current_dependencies(paths, plan, state, node)
        packet = task_packet(plan, state, nid, baseline, assurance, frontier)
        guard = packet["mutation_guards"]["audit" if operation == "audit" else "task"]
        if operation == "audit" and state.get("rules"):
            from pyramid_rule_gate import guard as bind_rules
            guard = bind_rules(paths["root"], plan, state, nid, guard)
    binding = run_binding(plan, operation, node, guard, state=state)
    if profile != "full":
        if recovery:
            raise PyramidError("Drafts cannot retrieve historical records")
        from pyramid_rule_scope import stage_rules
        return binding, draft_context(binding, packet, profile, paths["root"], budget, preview=preview,
                                      rules_withheld=bool(stage_rules(paths["root"], plan, state, nid, operation)))
    return binding, stage_context(paths, plan, state, binding, packet, budget, baseline, assurance, frontier, recovery,
                                  compare_notes=compare_notes, preview=preview)


def requested_packet(project, binding, budget, base, *requests):
    """This packet with the record that a worker already asked for after it, and the request for that record.

    The first request that concerns this packet counts. Without one, or when it is damaged, the packet stays as it is.
    """
    for recovery in requests:
        try:
            check_observation(binding, recovery["observation"])
            if recovery["request"] and recovery["base_context_sha256"] == canonical_sha256(base):
                return active_binding(project, binding["operation"], binding["node"], budget,
                                      recovery=recovery["request"])[1], recovery
        except PacketTooLarge:
            raise  # Without the record the worker would only ask for it again.
        except (PyramidError, KeyError, TypeError, AttributeError):
            pass
    return base, None


def check_snapshot(project, binding, base, budget):
    """Recheck all authoritative fields. Only node helpers can reconcile unseen notes."""
    op, nid = binding["operation"], binding["node"]
    peers = []

    def compare(current):
        original = base["worker_notes"]
        if original == current:
            return current
        unseen = [e for e in current if e not in original]
        changed = {e["operation"] for e in unseen}
        removed = {e["operation"] for e in original if e not in current}
        if not changed or not removed.issubset(changed) or (op == "work" and "advise" in changed):
            return current
        peers.extend(unseen)
        return original

    reconcile = nid and op in ("review", "advise", "work") and "worker_notes" in base
    actual = active_binding(project, op, nid, budget, profile=base.get("profile", "full"),
                            compare_notes=compare if reconcile else None)
    if actual != (binding, base):
        raise PyramidError("Stage context changed during dispatch; refresh the packet")
    return peers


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
    if memory.get("project_rules"):
        prompt += ("\nApply project_rules within their scopes. Attempt a compliant solution first. "
                   "Report material conflicts with both sources. Never grant an exception or replace a missing proof.")
    if operation == "audit" and memory.get("task", {}).get("execution_probes"):
        prompt += ("\nFor a pass, include one evidence_bundle item per execution_probes requirement. "
                   "Use the exact proof_id, reviewer 'check' and explain adequacy. Reject inadequate probes "
                   "even if every target passed. Missing execution is a proof gap.")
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
    if any("value_from" in e for e in memory["background"]):
        prompt += ("\nvalue_from is the zero-based background index with the identical value. "
                   "Keep each source distinct. Repetition adds no independent proof.")
    if "resolved_context" in memory:
        prompt += ("\nUse resolved_context as historical evidence for the requested selector. "
                   "Complete the original task now. Only one retrieval is available.")
    elif any(omitted(entry) for entry in memory["background"]):
        prompt += ('\nIf an essential detail is missing, return a single control object instead of a result: '
                   '{"status":"needs_context","source":"<exact omitted source>","sha256":"<its digest>",'
                   '"index":0}. Use a zero-based array index or replace index with one object key named "key". '
                   'Request only from a reference lacking both value and value_from.')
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
        artifact = parse_json(body)
    except (ValueError, TypeError, RecursionError) as exc:
        raise PyramidError("Worker output was not a JSON object; retry with precise output instructions") from exc
    if not isinstance(artifact, dict):
        raise PyramidError("Worker output must be a JSON object")
    if nested_too_deeply(artifact):
        raise PyramidError("Worker output is nested too deeply; retry with precise output instructions")
    return artifact


@observe_dispatch
def dispatch_stage(paths, operation, nid, budget, selection, memory, instructions, output, *, worker, policy=None,
                   preflight=False, review_base=None, review_keep=(), recipient=None, classes=(),
                   consent_file=None, expected_prompt=None, show_prompt=False, retry_approval=None, requests=(),
                   audited=None):
    project = paths["root"]
    initial = operation == "plan"
    base_memory, recovery = memory, None
    if any(requests):
        with project_lock(paths):
            memory, recovery = requested_packet(project, selection, budget, base_memory, *requests)
    if not instructions:
        raise PyramidError("Supply the work instructions and evidence")
    supplied = instructions
    draft = memory.get("schema") == "pyramid-draft-context-v1"
    if draft:
        if operation not in ("work", "review", "advise") or not nid or review_base is not None:
            raise PyramidError("A draft cannot cover a formal stage or a changes-only review")
        instructions = redact(instructions, project)
    focus = None
    if review_base is not None:
        if operation != "review" or not nid:
            raise PyramidError("--review-base is only for an advisory review with --node")
        instructions, focus = focused_review(review_base, instructions, review_keep)
    if operation == "audit":
        check_proof_bundle(instructions)
    report = None
    enabled = operation in ("plan", "replan", "expand") and ((policy or {}).get("lean") or memory.get("lean"))
    acceptance = enabled and ((policy or {}).get("lean_acceptance") or memory.get("acceptance_mode"))
    if enabled:
        from pyramid_lean import FORMAT, check_plan, executable
        if not preflight:
            executable()
        instructions += "\n" + FORMAT
        if acceptance:
            from pyramid_acceptance import FORMAT as ACCEPTANCE_FORMAT, AUTO
            instructions += "\n" + ACCEPTANCE_FORMAT + (AUTO if acceptance == "auto" else "")
    strategy = (policy or {}).get("strategy") or memory.get("strategy")
    if strategy and operation in ("plan", "replan", "expand"):
        from pyramid_strategy import instructions as strategy_prompt
        instructions += strategy_prompt(strategy)

    def compose(context):
        if draft:
            prompt = draft_prompt(context, instructions)
            if local_count(prompt):
                raise PyramidError("Unresolved local path in the draft. Inspect and sanitize the input.")
        else:
            prompt = worker_prompt(operation, selection, context, instructions, wrapped=bool(enabled))
        check_size(selection["host"], prompt)
        return prompt

    prompt = compose(memory)
    prompt_sha = canonical_sha256(prompt)
    if draft and supplied != instructions and not preflight and expected_prompt is None:
        raise PyramidError("Local paths replaced. Inspect preflight --show-prompt and pin --expected-prompt-sha256.")
    if expected_prompt is not None and expected_prompt != prompt_sha:
        raise PyramidError("Request differs from the preview. Inspect the current inputs before dispatch.")
    if preflight or consent_file is not None:
        disclosure = describe(project, selection, memory, supplied, instructions, prompt, recipient, classes)
        if consent_file is not None:
            status = compare_decision(project, consent_file, disclosure, prompt_sha)
            disclosure["consent"] = status
            if not preflight and status not in ("scope-match", "prompt-match"):
                raise PyramidError(f"Local consent record: {status}. Stop and check the user's current decision.")
    if preflight:
        return {"schema": "pyramid-preflight-v1", "runtime_version": RUNTIME_VERSION,
                "budget": budget_report(memory, budget),
                "host": selection["host"], "model": selection["model"],
                "operation": operation, "node": nid, "input_bytes": len(supplied.encode()),
                "disclosure": disclosure, **({"draft_prompt": prompt} if show_prompt and draft else {}),
                "scope": "draft" if draft else ("changes-only" if focus else "full"), "prompt_chars": len(prompt),
                "prompt_bytes": len(prompt.encode()), "context_bytes": len(encode_context(memory).encode()),
                "prompt_sha256": prompt_sha, "dispatched": False}
    text, observed = worker(selection, prompt, project)
    artifact = read_artifact(text)
    single = retry_approval is not None and artifact.get("status") == "needs_context"
    if artifact.get("status") in ("needs_context", "needs_full_input") and not single and (
            draft or consent_file is not None or expected_prompt is not None):
        raise PyramidError("More context requested. No retry. Prepare and preview a new scoped input.")
    if artifact.get("status") == "needs_context" and recovery is None:
        check_observation(selection, observed)
        advertised = any(omitted(entry) and entry["source"] == artifact.get("source")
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
        if single:
            raise ContextRequested(recovery)
        prompt = compose(memory)
        prompt_sha = canonical_sha256(prompt)
        text, observed = worker(selection, prompt, project, kind="context_retry")
        artifact = read_artifact(text)
    if recovery is not None:
        check_observation(selection, observed)
        if recovery["observation"]["session"] == observed["session"]:
            raise PyramidError("Context retry must use a fresh worker session")
        if artifact.get("status") == "needs_context":
            raise PyramidError("One context retry is available per dispatch; no terminal output received")
    if focus and artifact.get("status") == "needs_full_input":
        raise PyramidError("Change review needs full input. Recheck scope and run review without --review-base.")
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
            if consent_file is not None or expected_prompt is not None:
                raise PyramidError("Repair needs another prompt. Preview it separately before sending.")
            check_size(selection["host"], prompt)
            response, observation = worker(selection, prompt, project, kind="repair")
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
    # Separate advisory excerpts from complete reviews, including empty findings.
    # Do not forward their notes as full-candidate history.
    raw = artifact
    if draft:
        notes = None
        artifact = {"schema": "pyramid-draft-v1", "profile": memory["profile"],
                    "prompt_sha256": prompt_sha, "proposal": raw}
    if focus:
        notes = None
        artifact = {"schema": "pyramid-change-review-v1", **focus, "review": raw}
    if initial:
        if not isinstance(artifact.get("plan_id"), str) or not artifact["plan_id"].strip():
            raise PyramidError("Planning output must be a candidate plan with a plan_id")
        # Preserve the coordinator's decision even if Plan forgot the field.
        # Never let a model invent a command, lower the bar or widen exclusions.
        if "coverage_gate" in artifact and artifact["coverage_gate"] != base_memory.get("coverage_gate"):
            raise PyramidError("Planning output changed the approved coverage gate")
        if "coverage_gate" in base_memory:
            artifact["coverage_gate"] = base_memory["coverage_gate"]
            if isinstance(artifact["coverage_gate"], dict) and artifact.get("schema_version") == 2:
                artifact["schema_version"] = 3
        artifact["model_policy"] = policy
        errors = validate_candidate(artifact)
        if enabled and errors:
            from pyramid_lean import repair_references
            previous = repair_references(artifact, errors, repair)
            if previous:
                errors = validate_candidate(artifact)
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
        if initial:
            from pyramid_rule_scope import planning_rules
            if planning_rules(paths) != base_memory.get("project_rules", []):
                raise PyramidError("Project rules changed during planning. Request a new plan.")
        peers = [] if initial else check_snapshot(project, binding, base_memory, budget)
        if operation == "work" and not draft and not peers:
            errors = work_spec_errors(artifact)
            if errors and has_probes(load_json(paths["plan"])):
                raise PyramidError("Invalid Execute submission: " + " ".join(errors))
        if peers and operation == "work":
            # Never issue a submittable work receipt for a worker that missed a finding.
            artifact = {"schema": "pyramid-draft-v1", "profile": "parallel-work",
                        "prompt_sha256": prompt_sha, "proposal": raw}
            notes = None
        receipt = record_run(paths, binding, artifact, observed, stage_context_sha256=canonical_sha256(memory), notes=notes,
                             recovery=recovery, lean=report, retry_approval=retry_approval, audited=audited,
                             project_rules=memory.get("project_rules"), attempt=worker.reference())
        publish_output(output, artifact)
        if nid and operation in ("review", "advise") and not draft and not focus:
            write_json(helper_path(paths, output), {"schema": "pyramid-helper-output-v1",
                                                    "prompt_sha256": prompt_sha, "model_run": receipt})
        if notes is not None and operation in ("advise", "review", "work"):
            save_notes(paths, receipt, peers)
        record_stage(paths, binding, raw, focused=bool(focus))
    result = {"output": str(output), "model_run": receipt}
    if initial and (warnings := coverage_blockers(artifact)):
        result["warnings"] = warnings
    if peers:
        result["reconciliation"] = {"status": "draft-only" if operation == "work" else "advisory",
                                    "observations": peers}
    return result
