"""Select bounded, reproducible context for one routed worker."""
import json
from pathlib import PureWindowsPath

from pyramid_assurance_rules import assurance_summary
from pyramid_coverage_planning import repository_coverage_blockers
from pyramid_coverage_io import coverage_status
from pyramid_errors import PyramidError
from pyramid_files import load_json
from pyramid_graph import node_map
from pyramid_handoff import _handoff_path
from pyramid_model_receipts import current_worker_notes
from pyramid_proof_io import _audit_proof_dependencies, _proof_errors
from pyramid_results import _audit_prerequisite_errors
from pyramid_state import _covered_assurance_tasks, canonical_sha256, task_mutation_guard

DEFAULT_CONTEXT_BYTES = 48 * 1024
MAX_EXCERPT_BYTES = 4096


class PacketTooLarge(PyramidError):
    """Only the budget is wrong. Nothing was sent, and every record that the packet uses is intact."""


def encode_context(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def fields(record, keys):
    return {key: record[key] for key in keys if key in record}


def recovery_excerpt(background, entries, request):
    """Resolve only a value the packet builder already loaded from canonical records."""
    selector = set(request) - {"status", "source", "sha256"}
    if selector not in ({"index"}, {"key"}) or request.get("status") != "needs_context":
        raise PyramidError("Request one context index or key with status, source and sha256")
    for (_, value), entry in zip(background, entries):
        if entry["source"] != request.get("source") or entry["sha256"] != request.get("sha256"):
            continue
        if "index" in selector:
            index = request["index"]
            if type(index) is not int or not isinstance(value, list) or not 0 <= index < len(value):
                raise PyramidError("Requested context index is outside the referenced array")
            excerpt = value[index]
        else:
            key = request["key"]
            if not isinstance(key, str) or not isinstance(value, dict) or key not in value:
                raise PyramidError("Requested context key is absent from the referenced object")
            excerpt = value[key]
        size = len(encode_context(excerpt).encode())
        if size > MAX_EXCERPT_BYTES:
            raise PyramidError(f"Requested context excerpt exceeds {MAX_EXCERPT_BYTES} UTF-8 JSON bytes")
        return {**entry, **{k: request[k] for k in selector}, "value": excerpt}
    raise PyramidError("Context reference or digest no longer matches its canonical value")


def budget_report(packet, requested):
    """Exact minimum, including JSON delimiters, selectors and every source digest."""
    core = dict(packet)
    if "background" in core:
        core["background"] = [fields(e, ("source", "sha256")) for e in packet["background"]]
    minimum = len(encode_context(core).encode())
    return {"schema": "pyramid-context-budget-v1", "requested": requested, "minimum": minimum,
            "fits": minimum <= requested, "shortfall": max(0, minimum - requested),
            "preview_bytes": len(encode_context(packet).encode()),
            "required_value_bytes": {k: len(encode_context(v).encode()) for k, v in sorted(core.items())}}


def omitted(entry):
    return "value" not in entry and "value_from" not in entry


def pack_context(required, background, budget, recovery=None, *, preview=False, reclaimed=0):
    """Reserve exact source references first, then inline whole records in priority order."""
    entries = [{"source": source, "sha256": canonical_sha256(value)} for source, value in background]
    packet = {"schema": "pyramid-stage-context-v1", **required, "background": entries}
    retained = None
    if recovery is not None:
        base = pack_context(required, background, budget, reclaimed=reclaimed)
        retained = {entry["source"] for entry in base["background"] if not omitted(entry)}
        if recovery.get("source") in retained:
            raise PyramidError("Requested context is already present in the stage packet")
        packet["resolved_context"] = recovery_excerpt(background, entries, recovery)
    used = len(encode_context(packet).encode())
    if used > budget:
        if preview and recovery is None:
            return packet
        raise PacketTooLarge(f"Stage context requires at least {used} UTF-8 bytes to preserve its contract "
                             f"and sources. Increase --context-bytes (currently {budget}).")
    costs = [len(encode_context(value).encode()) + len(',"value":') for _, value in background]
    # Reserve the same whole records that fit before eliminating repetitions.
    # Otherwise one newly affordable large item can evict several later facts.
    reserved = [0] * len(costs)
    room = budget - used - reclaimed
    if retained is None and sum(costs) > room:
        for index, cost in enumerate(costs):
            if cost <= room:
                reserved[index] = cost
                room -= cost
    remaining = sum(reserved)
    included = {}
    for index, (entry, (_, value)) in enumerate(zip(entries, background)):
        if retained is not None and entry["source"] not in retained:
            continue
        remaining -= reserved[index]
        available = budget - used - remaining
        cost = costs[index]
        # Only point directly to an earlier complete value. Keep every original
        # source and digest, even when several checks observed identical bytes.
        earlier = included.get(entry["sha256"])
        if earlier is not None:
            ref_cost = len(',"value_from":') + len(str(earlier))
            if ref_cost < cost and ref_cost <= available:
                entry["value_from"] = earlier
                used += ref_cost
                continue
        if cost <= available:
            entry["value"] = value
            included.setdefault(entry["sha256"], index)
            used += cost
    return packet


def prior_record(record, role, source, background):
    # A blocked update can attach arbitrary diagnostic JSON. Only typed results
    # have result semantics. Leave other diagnostics as sourced background.
    checks = record.get("checks", [])
    proofs = record.get("proofs", [])
    if (record.get("schema") not in ("agent-result-v1", "audit-result-v1")
            or not isinstance(checks, list) or not isinstance(proofs, list)
            or not all(isinstance(p, dict) and isinstance(p.get("run", {}), dict) for p in proofs)):
        background.append((source, record))
        return {"source": source, "kind": "diagnostic"}
    summary = fields(record, ("outcome", "result", "recommended_action", "discovered_risks",
                              "suggested_graph_changes", "continuation_notes", "assurance", "acceptance_evidence"))
    summary["source"] = source
    summary["sha256"] = canonical_sha256(record)
    check_fields = ("command", "id", "result", "evidence")
    if record["schema"] == "audit-result-v1":
        check_fields += ("failure_class", "criterion", "source", "resume_when", "missing_facts")
    summary["checks"] = [fields(check, check_fields) for check in checks
                         if isinstance(check, dict) and (role == "check" or check.get("result") != "passed")]
    if role in ("execute", "check"):
        summary.update(fields(record, ("changed_files", "changed_assets")))
    if role == "check":
        summary.update(fields(record, ("affected_claims",)))
    if proofs:
        summary["proofs"] = [{"requirement": p.get("requirement"), "run": p.get("run", {}).get("id") or p.get("reuse_run")}
                             for p in proofs]
        if role == "check":
            background.append((source + "/proofs", proofs))
    return summary


def notes_before_claim(paths, plan, state, nid, baseline, assurance, *, proven=None):
    """Carry advice through a plain ownership change, never through rework or release."""
    item = state["nodes"][nid]
    if item["execution"] != "working" or not proven and not (paths["meta"] / "model-runs" / "notes").is_dir():
        return []
    for path in sorted(paths["events"].glob("*.json"), reverse=True):
        event = load_json(path)
        if event.get("node") != nid:
            continue
        if event["type"] != "task.taken" or event.get("after") != item:
            return []
        before = event["before"]
        if before["execution"] != "planned" or before["health"] != item["health"] or before["blocker"] != item["blocker"]:
            return []
        old_state = {**state, "nodes": {**state["nodes"], nid: before}}
        guard = task_mutation_guard(plan, old_state, nid, baseline, assurance)
        return current_worker_notes(paths, plan, nid, guard, state, proven=proven)
    return []


def visible_notes(paths, plan, state, nid, guard, baseline, assurance, *, proven=None):
    """One selection rule for the local restart view, routed stage memory and the report before a model change."""
    if "model_policy" not in plan:
        return []
    inherited = notes_before_claim(paths, plan, state, nid, baseline, assurance, proven=proven) if nid else []
    recent = current_worker_notes(paths, plan, nid, guard, state, proven=proven)
    replaced = {entry["operation"] for entry in recent}
    notes = [entry for entry in inherited if entry["operation"] not in replaced] + recent
    return sorted((e for e in notes if "unreadable" in e or e["notes"]),
                  key=lambda e: (e["operation"], e.get("output_sha256", "")))


def stage_handoff(handoff, source, previous):
    """Keep evidence, constraints and failures. Leave machine and session locators with the coordinator."""
    result = fields(handoff, ("summary", "decisions", "assumptions", "blockers", "risks", "next_steps",
                              "recommended_first_action", "changed_files", "changed_assets", "checks",
                              "running_resources"))
    refs = handoff["context_references"]
    result["context_references"] = [r for r in refs if not r.startswith(("~", "file:"))
                                    and not PureWindowsPath(r).anchor]
    hidden = len(refs) - len(result["context_references"])
    sessions = len(handoff["external_session_refs"])
    if hidden or sessions:
        result["local_only"] = {"references": hidden, "sessions": sessions, "handoff_sha256": canonical_sha256(handoff)}
    return dict(result, source=source, accepted_stale_drift=previous.get("accepted_stale_drift", []))


def stage_context(paths, plan, state, binding, packet, budget, baseline, assurance, frontier, recovery=None,
                  *, compare_notes=None, preview=False):
    role, operation, nid = binding["role"], binding["operation"], binding["node"]
    required = {"role": role, "operation": operation, "node": nid, "plan_id": plan["plan_id"],
                "revision": plan["revision"], "guard": binding["guard"]}
    if "rules" in state:
        from pyramid_rule_scope import stage_rules
        rules = stage_rules(paths["root"], plan, state, nid, operation)
        if rules:
            required["project_rules"] = rules
    if operation == "replan" and "coverage_gate" in plan:
        required["coverage_gate"] = plan["coverage_gate"]
    if operation in ("expand", "replan") and plan["model_policy"].get("strategy"):
        required["strategy"] = plan["model_policy"]["strategy"]
    if operation in ("expand", "replan") and plan["model_policy"].get("lean"):
        required["lean"] = True
        if plan["model_policy"].get("lean_acceptance"):
            required["lean_acceptance"] = plan["lean_acceptance"]
            required["acceptance_mode"] = plan["model_policy"]["lean_acceptance"]
        if operation == "expand":
            from pyramid_lean import contract_text
            required["planning_contracts"] = contract_text(plan)
    if operation in ("work", "audit") and plan["model_policy"].get("lean_acceptance"):
        from pyramid_acceptance import applicability
        if nid in applicability(plan)["formal"]:
            required["observation_table"] = {"schema": "lean-observation-v1", "internal": "lean-internal-v1",
                                             "inputs": plan["lean_acceptance"]["inputs"]}
    background = []
    reclaimed = 0
    nodes = node_map(plan)
    if packet:
        scope = {nid, *(dep["id"] for dep in packet["dependencies"])}
        if role == "check":
            scope.update(_covered_assurance_tasks(plan, nodes[nid]))
            scope.update(packet["audit_gates"])
        required["task"] = fields(packet, (
            "title", "purpose", "kind", "goal_trace", "dependencies", "blocked_by", "non_goals",
            "required_context", "allowed_write_scope", "commands", "deliverables", "acceptance_criteria",
            "required_evidence", "audit_gates", "assurance", "harness"))
        required["task"]["agent"] = fields(nodes[nid]["agent"], (
            "effect", "evidence_outputs", "generated_outputs"))
        if operation == "expand":
            required["target_contract"] = nodes[nid]
            required["incident_edges"] = [e for e in plan["edges"] if nid in (e["from"], e["to"])]
    else:
        scope = {node["id"] for node in plan["nodes"] if node["selection"] == "primary"}
        if assurance is not None:
            required["assurance"] = assurance_summary(baseline, assurance, implementation_frontier=frontier)
    if operation == "replan":
        required["current_plan"] = plan
    else:
        intent = plan["intent"]
        requirements = {req for target in scope for req in nodes[target]["source_requirements"]}
        required["intent"] = {**fields(intent, ("statement", "constraints", "non_goals", "assumptions")),
                              "success_evidence": [r for r in intent["success_evidence"] if not nid or r["id"] in requirements]}
        required["decisions"] = [fields(d, ("id", "question", "choice", "rationale", "evidence"))
                                 for d in plan["decisions"]]
        relevant = scope | set(packet["goal_trace"] if packet else [])
        evidence_ids = {eid for d in plan["decisions"] for eid in d["evidence"]}
        contradictions = []
        for index, fact in enumerate(plan["evidence"]):
            if not nid or fact["id"] in evidence_ids or relevant.intersection(fact["supports"] + fact["contradicts"]):
                background.append((f".pyramid/plan.json#/evidence/{index}", fact))
                if fact["contradicts"]:
                    contradictions.append(fields(fact, ("id", "claim", "source", "contradicts")))
        if contradictions:
            required["contradictions"] = contradictions
        if role in ("plan", "advise"):
            for index, decision in enumerate(plan["decisions"]):
                if decision["alternatives"]:
                    background.append((f".pyramid/plan.json#/decisions/{index}/alternatives", decision["alternatives"]))

    required["nodes"] = {}
    evidence_background = []
    for target in sorted(scope):
        item = state["nodes"][target]
        summary = fields(item, ("execution", "verification", "health", "blocker", "last_reopen"))
        summary["title"] = nodes[target]["title"]
        for key in ("last_result", "last_audit"):
            if isinstance(item.get(key), dict):
                source = f".pyramid/state.json#/nodes/{target}/{key}"
                summary[key] = prior_record(item[key], role, source, evidence_background)
        required["nodes"][target] = summary
    background = evidence_background + background

    if packet:
        item = state["nodes"][nid]
        previous = item.get("last_handoff")
        if previous:
            handoff_path = _handoff_path(paths, previous["id"])
            if handoff_path.resolve() != handoff_path:
                raise PyramidError("Stage handoff must be a canonical project file")
            handoff = load_json(handoff_path)
            source = f".pyramid/handoffs/{previous['id']}.json"
            required["last_handoff"] = stage_handoff(handoff, source, previous)
            locators = fields(handoff, ("context_references", "external_session_refs"))
            projected = fields(required["last_handoff"], ("context_references", "local_only"))
            reclaimed = max(0, len(encode_context(locators).encode()) - len(encode_context(projected).encode()))
            background.insert(0, (source + "#/progress", handoff["progress"]))
        if operation == "audit":
            from pyramid_probe_spec import has_probes
            if has_probes(plan):
                from pyramid_probe import evidence
                current = evidence(paths["root"], plan, state, nid)
                if current:
                    required["task"]["execution_probes"] = current
            policy = repository_coverage_blockers(paths["root"], plan)
            lines = coverage_status(paths, plan, state, policy_blockers=policy)
            blockers = (policy + _audit_prerequisite_errors(plan, state, nodes[nid], lines) +
                        _audit_proof_dependencies(paths, plan, state, nodes[nid]) +
                        _proof_errors(paths, plan, state, {nid}) + packet.get("assurance", {}).get("blockers", []))
            required["audit_blockers"] = sorted(set(blockers))
    notes_guard = packet["mutation_guards"]["task"] if packet else binding["guard"]
    visible = visible_notes(paths, plan, state, nid, notes_guard, baseline, assurance)
    # Rebuild with exactly the delivered notes before packing. A larger peer note
    # can otherwise evict a background value or exceed an exact byte budget.
    required["worker_notes"] = compare_notes(visible) if compare_notes else visible
    return pack_context(required, background, budget, recovery, preview=preview, reclaimed=reclaimed)
