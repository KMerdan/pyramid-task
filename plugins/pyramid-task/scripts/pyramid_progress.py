"""Report recorded coverage without inferring deployment readiness from task counts."""
from pyramid_graph import EXECUTABLE_KINDS
from pyramid_state import canonical_sha256


def progress(plan, state, baseline, eligible):
    nodes = [n for n in plan["nodes"] if n["selection"] == "primary"]
    tasks = [n for n in nodes if n["kind"] in EXECUTABLE_KINDS]
    states = state["nodes"]
    diagnostics = []
    compatibility = []
    for node in nodes:
        item = states[node["id"]]
        checks = (item.get("last_audit") or {}).get("checks", [])
        for c in node["acceptance_criteria"]:
            if c.get("baseline_compatibility"):
                bound = any(check.get("criterion") == c["id"] and check["result"] == "passed"
                            and check.get("baseline_sha256") == canonical_sha256(baseline) for check in checks)
                compatibility.append(bool(baseline and bound and item["verification"] == "passed"))
        for check in checks:
            if check.get("failure_class"):
                diagnostics.append({"node": node["id"], **check})
    scope = [{"decision": d["id"], **d["deferral"]} for d in plan["decisions"] if "deferral" in d]
    status = "unknown" if not compatibility else "verified" if all(compatibility) else "unverified"
    release = "blocked" if not eligible or status == "unverified" else (
        "unknown" if status == "unknown" else "ready-for-approved-scope")
    return {"implemented": sum(states[t["id"]]["execution"] == "implemented" for t in tasks),
            "tasks": len(tasks), "verified": sum(states[n["id"]]["verification"] == "passed" for n in nodes),
            "claims": len(nodes), "baseline_compatibility": status,
            "release_readiness": release, "diagnostics": diagnostics, "deferrals": scope}
