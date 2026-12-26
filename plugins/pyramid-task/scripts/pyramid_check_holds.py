"""Check interruptions belong to an implementation, independently of its route.

Read and publish under project_lock. Never use an interruption as a receipt.
"""
from uuid import uuid4

from pyramid_errors import PyramidError
from pyramid_files import load_json, write_json
from pyramid_interruptions import ACTIONS
from pyramid_model_receipts import run_binding
from pyramid_state import audit_mutation_guard, canonical_sha256
from pyramid_storage import implementation_frontier, load_assurance_bundle


def hold_path(paths, binding, frontier):
    nid = binding["node"]
    implementation = frontier.get(nid, {}).get("event_id") or binding["guard"]
    key = canonical_sha256(["check", binding["plan_id"], nid, implementation])
    return paths["meta"] / "model-runs" / "checks" / (key + ".hold.json")


def legacy_routes(paths, plan_id):
    # 5.3 keyed each hold by the complete binding. Older reselections recorded
    # the previous role values and policy hash, so those keys can be recovered.
    for path in paths["events"].glob("*.json"):
        event = load_json(path)
        if event["type"] == "plan.models-reselected" and event.get("plan_id") == plan_id:
            yield event["before"]


def matching_holds(path, binding, routes):
    if not any(path.parent.glob("*.hold.json")):
        return {}
    legacy = {k: v for k, v in binding.items() if k != "selection_generation"}
    keys = {canonical_sha256(legacy)}
    for old in routes:
        previous = dict(legacy, host=old["host"], model=old["roles"]["check"],
                        policy_sha256=old["model_policy_sha256"])
        previous.pop("resolved", None)
        if "resolved" in old:
            previous["resolved"] = old["resolved"]["check"]
        keys.add(canonical_sha256(previous))
    candidates = [path, *(path.with_name(key + ".hold.json") for key in sorted(keys))]
    return {p: load_json(p) for p in candidates if p.exists()}


def require_audit_allowed(paths, binding):
    path = hold_path(paths, binding, implementation_frontier(paths))
    holds = matching_holds(path, binding, legacy_routes(paths, binding["plan_id"]))
    if holds and "denied" in describe_holds(binding, holds)["categories"]:
        raise PyramidError("Check denied. Review pending-checks before authorizing a retry")


def describe_holds(binding, holds):
    for saved in holds.values():
        category = saved.get("category")
        if (saved.get("schema") != "pyramid-interruption-v1" or not isinstance(category, str)
                or category not in ACTIONS or saved.get("authorizes_action") is not False
                or saved.get("automatic_retry") is not False or saved.get("next_action") != ACTIONS[category]):
            raise PyramidError("Inspect the damaged local Check interruption record")
    # A recovery decision covers exactly these outstanding holds and this recipient.
    digest = canonical_sha256([binding, sorted((p.name, record) for p, record in holds.items())])
    return {"node": binding["node"], "categories": sorted(h["category"] for h in holds.values()),
            "hold_sha256": digest}


def pending_holds(paths, plan, state, pending):
    folder = paths["meta"] / "model-runs" / "checks"
    if not pending or not any(folder.glob("*.hold.json")):
        return []
    _, baseline, assurance = load_assurance_bundle(paths, plan)
    frontier = implementation_frontier(paths)
    routes = list(legacy_routes(paths, plan["plan_id"]))
    nodes = {n["id"]: n for n in plan["nodes"]}
    result = []
    for nid in sorted(pending):
        guard = audit_mutation_guard(plan, state, nid, baseline, assurance, frontier)
        binding = run_binding(plan, "audit", nodes[nid], guard, state=state)
        holds = matching_holds(hold_path(paths, binding, frontier), binding, routes)
        if holds:
            result.append(describe_holds(binding, holds))
    return result


def record_hold(path, interruption):
    # Even two identical denials are independent decisions.
    write_json(path, dict(interruption, hold_id=uuid4().hex))
