"""Current intent projection. No host discovery, proof execution or history scans."""
from pyramid_graph import EXECUTABLE_KINDS
from pyramid_observer import observer_projection


# Explain recorded findings only. Formal transitions stay in pyramid_diagnosis.
ACTIONS = {
    "proof_gap": "Supply missing facts and explicitly re-audit the check.",
    "implementation_defect": "Repair the observed defect and recheck affected paths.",
    "external_prerequisite": "Restore the prerequisite and explicitly re-audit.",
    "interruption": "Resume the interrupted observation and explicitly re-audit.",
    "planning_defect": "Review the plan before further work.",
    "proposition_defect": "Review the claim and its acceptance criteria.",
    "axiom_conflict": "Resolve conflicting assumptions before continuing.",
}


def evidence_rows(packet, records, requirements):
    """Project authoritative harness results without selecting a verdict or running probes."""
    specs = {s["requirement"]: s for s in packet["contracts"]}
    capturable = {p["requirement"] for p in packet["proof_templates"]}
    for entry in requirements:
        key = entry["id"]
        spec = specs.get(key)
        if not spec:
            yield dict(requirement=key, action="unknown", reason="No candidate binding",
                       owner=None, runs=[], audited_runs=[])
            continue
        producer, source = spec["owner"].split("/", 1)
        item = records[producer]
        previous = set()
        audited = set()
        for field in ("last_result", "last_audit"):
            payload = item.get(field)
            proofs = payload.get("proofs") if isinstance(payload, dict) else None
            for proof in proofs if isinstance(proofs, list) else []:
                run = proof.get("run") if isinstance(proof, dict) else None
                if isinstance(run, dict) and run.get("id") and proof.get("requirement") == source:
                    rid = run["id"]
                    previous.add(rid)
                    if field == "last_audit" and item["verification"] == "passed":
                        audited.add(rid)
        runs = sorted(p["reuse_run"] for p in packet["reusable_proofs"] if p["requirement"] == key)
        if key not in capturable:
            action, reason = "blocked", "Resolve harness setup before capture"
            runs = []
        elif runs:
            action, reason = "reuse", "Validated observation; check coverage before audit"
        elif previous:
            action, reason = "refresh", "No recorded producer RUN validates for this candidate"
        else:
            action, reason = "collect", "No valid RUN found in current records"
        yield dict(requirement=key, owner=spec["owner"], action=action, reason=reason,
                   runs=runs, audited_runs=sorted(audited.intersection(runs)))


def findings(nodes, records):
    diagnoses = []
    for node in nodes:
        item = records[node["id"]]
        if item["verification"] == "passed":
            continue
        for check in (item.get("last_audit") or {}).get("checks") or []:
            if check["result"] == "failed":
                # Legacy unclassified checks may carry untyped optional fields.
                facts = check.get("missing_facts")
                resume = check.get("resume_when")
                diagnoses.append(dict(node=node["id"], check=check["id"],
                                      reason=check.get("failure_class", "unclassified"),
                                      action=ACTIONS.get(check.get("failure_class"),
                                                         "Inspect the failed observation before retrying."),
                                      missing=[s for s in facts if isinstance(s, str)]
                                      if isinstance(facts, list) else [],
                                      resume=resume if isinstance(resume, str) else None))
    return diagnoses


def node_status(node, records, summary, packet):
    """Retain node decisions from readiness_summary and the validated harness."""
    target = node["id"]
    focus = {k: summary[k] for k in ("target", "ready", "blockers", "refresh_inspection_ids", "audit_guard")}
    omitted = {k: v for k, v in summary["omitted_fields"].items() if k in focus}
    item = records[target]
    result = dict(schema="pyramid-node-status-v1", context=summary["context"], focus=focus,
                  verification=item["verification"], execution=item["execution"], omitted=omitted)
    rows = dict(evidence=list(evidence_rows(packet, records, node.get("required_evidence", []))),
                diagnoses=findings([node], records), setup_blockers=packet["setup_blockers"],
                holds=[dict(node=target, reason=item["blocker"])] if item.get("blocker") else [])
    for key, items in rows.items():
        result[key] = items[:8]
        if len(items) > 8:
            omitted[key] = len(items) - 8
    if omitted:
        result["details_query"] = f"inspect --status {target} --full --json"
    return result


def delivery_status(overview, graph, state, readiness, parallel_batch, full,
                    target, harness_for, closure_blockers):
    nodes = [n for n in graph["nodes"] if n["selection"] == "primary"]
    tasks = [n for n in nodes if n["kind"] in EXECUTABLE_KINDS]
    gates = [n for n in nodes if n["kind"] == "audit"]
    records = state["nodes"]
    active = overview["lifecycle"]["status"] == "active"
    stage = observer_projection(graph, graph["nodes"])["next_outcome"]
    if active and target is None:
        if stage:
            gate = stage["gate"]
            target = (gate["id"] if gate and gate["verification"] != "passed"
                      and gate["id"] in overview["pending_audits"] else stage["id"])
        elif overview["pending_audits"]:
            target = overview["pending_audits"][0]
        elif records[graph["intent"]["id"]]["verification"] != "passed":
            target = graph["intent"]["id"]
    focus = readiness(target, not full) if target else None
    packet = harness_for(target) if target else None
    groups = parallel_batch()["groups"] if active else []
    batch = None
    if groups:
        batch = {k: groups[0][k] for k in ("task_ids", "recommended_subagents", "isolation", "join_gate")}
    diagnoses = findings(nodes, records)
    result = {k: overview[k] for k in ("plan_id", "title", "revision", "graph_version", "context",
                                      "closure_ready", "verification_mode")}
    result.update(schema="pyramid-status-v1", intent=graph["intent"]["id"],
                  lifecycle=overview["lifecycle"]["status"], focus=focus,
                  outcome=stage["id"] if stage else None, suggested_batch=batch,
                  progress=dict(executable=len(tasks),
                                implemented=sum(records[n["id"]]["execution"] == "implemented" for n in tasks),
                                primary=len(nodes),
                                verified=sum(records[n["id"]]["verification"] == "passed" for n in nodes),
                                gates=len(gates),
                                passed_gates=sum(records[n["id"]]["verification"] == "passed" for n in gates)))
    rows = {"diagnoses": diagnoses, "gates": [
        dict(id=n["id"], verification=records[n["id"]]["verification"]) for n in gates]}
    focused = next((n for n in nodes if n["id"] == target), {})
    for key in ("acceptance_criteria", "required_evidence"):
        rows[key] = [{"id": entry["id"], "description": entry["description"]}
                     for entry in focused.get(key, [])]
    rows["closure_blockers"] = closure_blockers
    rows["setup_blockers"] = packet["setup_blockers"] if packet else []
    rows["evidence"] = list(evidence_rows(packet, records, rows["required_evidence"])) if packet else []
    rows["holds"] = [dict(node=n["id"], reason=records[n["id"]]["blocker"])
                     for n in nodes if active and records[n["id"]].get("blocker")]
    for key in ("ready", "working", "paused", "blocked"):
        rows[key] = overview[key] if active else []
    result["omitted"] = {}
    for key, items in rows.items():
        result[key] = items if full else items[:8]
        if len(items) > len(result[key]):
            result["omitted"][key] = len(items) - len(result[key])
    return result


def render_status(data):
    if data["schema"] == "pyramid-node-status-v1":
        lines = [f'Execution: {data["execution"]} · recorded verification: {data["verification"]}']
    else:
        lines = overview_lines(data)
    if (status := data.get("line_coverage")) and status["applicability"] == "required":
        lines.append(f'Line coverage · current {status["current"]["reason"]} · '
                     f'last decision {status["historical"]["verdict"] or "unknown"}')
    if activity := data.get("model_activity"):
        lines.append(f'Published stages · work {activity["work"]} · reviews {activity["review"]} '
                     f'({activity["focused"]} changes-only) · audit candidates {activity["audit"]}')
        if activity["triage"]:
            lines.append("Repeated findings across work rounds. Group by criterion and reproduce before more review.")
    if stale := data.get("stale_inspections"):
        lines.append(f'Stale inspections · {stale["in_scope"]} in scope · {stale["elsewhere"]} elsewhere. '
                     'Retain remaining checks for their own gates.')
    lines.extend(f'Hold {row["node"]}: {row["reason"]}' for row in data["holds"])
    focus = data["focus"]
    if focus:
        lines.append(f'{focus["target"]} · audit ready: {focus["ready"]}')
        lines.extend("  - " + b for b in focus["blockers"])
        for key, label in (("acceptance_criteria", "Criterion"), ("required_evidence", "Required evidence")):
            for entry in data.get(key, []):
                lines.append(f'  {label} {entry["id"]}: {entry["description"]}')
        lines.extend("  Setup: " + msg for msg in data["setup_blockers"])
        for row in data["evidence"]:
            ids = ", ".join(row["runs"])
            lines.append(f'  {row["action"].upper()} {row["requirement"]} · {row["reason"]} {ids}'.rstrip())
            if row["audited_runs"]:
                lines.append("    Producer audit: " + ", ".join(row["audited_runs"]))
        if focus["refresh_inspection_ids"]:
            lines.append("Refresh inspections: " + ", ".join(focus["refresh_inspection_ids"]))
        if focus.get("harness_query"):
            lines.append("Proof: " + focus["harness_query"])
    for row in data["diagnoses"]:
        lines.append(f'Last finding {row["node"]}/{row["check"]} · {row["reason"]}')
        lines.append("  Next: " + row["action"])
        lines.extend("  Missing: " + fact for fact in row["missing"])
        if row["resume"]:
            lines.append("  Resume when: " + row["resume"])
    for key in ("ready", "working", "paused", "blocked"):
        if data.get(key):
            lines.append(key.capitalize() + ": " + ", ".join(data[key]))
    if data.get("suggested_batch"):
        batch = data["suggested_batch"]
        lines.append("Possible parallel batch (not dispatched): " + ", ".join(batch["task_ids"])
                     + " · " + batch["isolation"])
    if data["omitted"] or (focus and focus.get("omitted_count")):
        node = " " + focus["target"] if focus else ""
        lines.append(f"Additional detail omitted. Use --status{node} --full --json.")
    return "\n".join(lines)


def overview_lines(data):
    p = data["progress"]
    lines = [f'{data["title"]} · {data["plan_id"]} / {data["intent"]} · {data["lifecycle"]}',
             f'Implemented {p["implemented"]}/{p["executable"]} executable nodes · '
             f'Verified {p["verified"]}/{p["primary"]} primary nodes · '
             f'Audits passed {p["passed_gates"]}/{p["gates"]}',
             f'Closure ready: {data["closure_ready"]} · {data["verification_mode"]}']
    lines.extend("Close blocked: " + msg for msg in data["closure_blockers"])
    if data["outcome"]:
        lines.append("Outcome in focus: " + data["outcome"])
    if data["gates"]:
        lines.append("Audit nodes: " + ", ".join(f'{g["id"]} ({g["verification"]})' for g in data["gates"]))
    return lines
