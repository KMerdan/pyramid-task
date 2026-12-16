"""Current intent projection. No host discovery, proof execution or history scans."""
from pyramid_graph import EXECUTABLE_KINDS
from pyramid_observer import observer_projection


def delivery_status(overview, graph, state, readiness, parallel_batch, full):
    nodes = [n for n in graph["nodes"] if n["selection"] == "primary"]
    tasks = [n for n in nodes if n["kind"] in EXECUTABLE_KINDS]
    gates = [n for n in nodes if n["kind"] == "audit"]
    records = state["nodes"]
    active = overview["lifecycle"]["status"] == "active"
    stage = observer_projection(graph, graph["nodes"])["next_outcome"]
    target = None
    if active:
        if stage:
            gate = stage["gate"]
            target = (gate["id"] if gate and gate["verification"] != "passed"
                      and gate["id"] in overview["pending_audits"] else stage["id"])
        elif overview["pending_audits"]:
            target = overview["pending_audits"][0]
        elif records[graph["intent"]["id"]]["verification"] != "passed":
            target = graph["intent"]["id"]
    focus = readiness(target, not full) if target else None
    groups = parallel_batch()["groups"] if active else []
    batch = None
    if groups:
        batch = {k: groups[0][k] for k in ("task_ids", "recommended_subagents", "isolation", "join_gate")}
    diagnoses = []
    for node in nodes:
        item = records[node["id"]]
        if item["verification"] == "passed":
            continue
        for check in (item.get("last_audit") or {}).get("checks", []):
            if check["result"] == "failed":
                diagnoses.append(dict(node=node["id"], check=check["id"],
                                      reason=check.get("failure_class", "unclassified"),
                                      missing=check.get("missing_facts", []),
                                      resume=check.get("resume_when")))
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
    for key in ("ready", "working", "paused", "blocked"):
        rows[key] = overview[key] if active else []
    result["omitted"] = {}
    for key, items in rows.items():
        result[key] = items if full else items[:8]
        if len(items) > len(result[key]):
            result["omitted"][key] = len(items) - len(result[key])
    return result


def render_status(data):
    p = data["progress"]
    lines = [f'{data["title"]} · {data["plan_id"]} / {data["intent"]} · {data["lifecycle"]}',
             f'Implemented {p["implemented"]}/{p["executable"]} executable nodes · '
             f'Verified {p["verified"]}/{p["primary"]} primary nodes · '
             f'Audits passed {p["passed_gates"]}/{p["gates"]}',
             f'Closure ready: {data["closure_ready"]} · {data["verification_mode"]}']
    if data["outcome"]:
        lines.append("Outcome in focus: " + data["outcome"])
    if data["gates"]:
        lines.append("Audit nodes: " + ", ".join(f'{g["id"]} ({g["verification"]})' for g in data["gates"]))
    focus = data["focus"]
    if focus:
        lines.append(f'{focus["target"]} · audit ready: {focus["ready"]}')
        lines.extend("  - " + b for b in focus["blockers"])
        for key, label in (("acceptance_criteria", "Criterion"), ("required_evidence", "Required evidence")):
            for entry in data[key]:
                lines.append(f'  {label} {entry["id"]}: {entry["description"]}')
        if focus["refresh_inspection_ids"]:
            lines.append("Refresh inspections: " + ", ".join(focus["refresh_inspection_ids"]))
        if focus.get("harness_query"):
            lines.append("Proof: " + focus["harness_query"])
    for row in data["diagnoses"]:
        lines.append(f'Last finding {row["node"]}/{row["check"]} · {row["reason"]}')
        lines.extend("  Missing: " + fact for fact in row["missing"])
        if row["resume"]:
            lines.append("  Resume when: " + row["resume"])
    for key in ("ready", "working", "paused", "blocked"):
        if data[key]:
            lines.append(key.capitalize() + ": " + ", ".join(data[key]))
    if data["suggested_batch"]:
        batch = data["suggested_batch"]
        lines.append("Possible parallel batch (not dispatched): " + ", ".join(batch["task_ids"])
                     + " · " + batch["isolation"])
    if data["omitted"] or (focus and focus.get("omitted_count")):
        lines.append("Additional detail omitted. Use --status --full --json.")
    return "\n".join(lines)
