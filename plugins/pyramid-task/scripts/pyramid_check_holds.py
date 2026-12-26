"""Check interruptions belong to an implementation, independently of its route.

Read and publish under project_lock. Never use an interruption as a receipt.
"""
from contextlib import contextmanager
from uuid import uuid4

from pyramid_errors import PyramidError
from pyramid_files import fcntl, load_json, project_lock, write_json
from pyramid_interruptions import ACTIONS, diagnose, interruption
from pyramid_local import durable
from pyramid_model_receipts import run_binding
from pyramid_stage_dispatch import check_snapshot
from pyramid_state import audit_mutation_guard, canonical_sha256
from pyramid_storage import implementation_frontier, load_assurance_bundle


def hold_path(paths, binding, frontier):
    nid = binding["node"]
    implementation = frontier.get(nid, {}).get("event_id") or binding["guard"]
    key = canonical_sha256(["check", binding["plan_id"], nid, implementation])
    return paths["meta"] / "model-runs" / "checks" / (key + ".hold.json")


def legacy_history(paths, plan_id):
    # 5.3 used the entire binding as a key. A switch changes the route and
    # restore changes lifecycle.restored_from, even for the same implementation.
    routes, lifecycles = [], []
    for path in paths["events"].glob("*.json"):
        event = load_json(path)
        if event.get("plan_id") != plan_id:
            continue
        if event["type"] == "plan.models-reselected":
            routes.append(event["before"])
        if event["type"] == "plan.archived" and event["before"].get("status") == "active":
            lifecycles.append(event["before"])
    return routes, lifecycles


def legacy_keys(binding, guards, routes):
    legacy = {k: v for k, v in binding.items() if k != "selection_generation"}
    variants = [legacy]
    for old in routes:
        previous = dict(legacy, host=old["host"], model=old["roles"]["check"],
                        policy_sha256=old["model_policy_sha256"])
        previous.pop("resolved", None)
        if "resolved" in old:
            previous["resolved"] = old["resolved"]["check"]
        variants.append(previous)
    return {canonical_sha256(dict(variant, guard=guard)) for guard in guards for variant in variants}


def current_holds(paths, binding, *, frontier=None, history=None):
    if frontier is None:
        frontier = implementation_frontier(paths)
    path = hold_path(paths, binding, frontier)
    candidates = [path, path.with_suffix(".pending")]
    if history is not None or any(p.name.endswith(".hold.json") for p in path.parent.iterdir()):
        routes, lifecycles = history or legacy_history(paths, binding["plan_id"])
        guards = {binding["guard"]}
        if lifecycles:
            plan, state = load_json(paths["plan"]), load_json(paths["state"])
            _, baseline, assurance = load_assurance_bundle(paths, plan)
            for lifecycle in lifecycles:
                # Keep the current implementation frontier. Only the archived
                # lifecycle fields are eligible to differ in a restored guard.
                guards.add(audit_mutation_guard(plan, dict(state, lifecycle=lifecycle), binding["node"],
                                                baseline, assurance, frontier))
        candidates.extend(path.with_name(key + ".hold.json") for key in sorted(legacy_keys(binding, guards, routes)))
    return path, {p: load_json(p) for p in candidates if p.exists()}


def authorize_retry(info, token, reference):
    categories = set(info["categories"]) - {"approval-timeout"}
    if not (categories and categories <= {"denied", "unconfirmed"} and token == info["hold_sha256"]
            and reference and reference.strip()):
        raise PyramidError("Retry requires the current denied Check and explicit approval")
    return {"hold_sha256": token, "reference_sha256": canonical_sha256(reference)}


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
    if not pending or not folder.is_dir() or not any(
            p.name.endswith((".hold.json", ".hold.pending")) for p in folder.iterdir()):
        return []
    _, baseline, assurance = load_assurance_bundle(paths, plan)
    frontier = implementation_frontier(paths)
    history = legacy_history(paths, plan["plan_id"])
    nodes = {n["id"]: n for n in plan["nodes"]}
    result = []
    for nid in sorted(pending):
        guard = audit_mutation_guard(plan, state, nid, baseline, assurance, frontier)
        binding = run_binding(plan, "audit", nodes[nid], guard, state=state)
        _, holds = current_holds(paths, binding, frontier=frontier, history=history)
        if holds:
            result.append(describe_holds(binding, holds))
    return result


def record_hold(path, interruption):
    # Even two identical denials are independent decisions.
    writer = durable if fcntl is not None else write_json
    writer(path, dict(interruption, hold_id=uuid4().hex))


class UnconfirmedCheck(PyramidError):
    """The request cannot safely be treated as retryable."""


WAITING = {"policy", "denied", "approval-timeout", "side-effect", "proof", "disclosure", "unconfirmed"}


@contextmanager
def audit_attempt(paths, hold, binding, memory, budget, *, retry, clear):
    """Caller owns the Check claim. A crash or failed denial write leaves a durable stop."""
    pending = hold.with_suffix(".pending")
    with project_lock(paths):
        # The per-node claim serializes holds. The route can still have changed.
        check_snapshot(paths["root"], binding, memory, budget)
        try:
            # A fresh ID consumes the prior retry token before contacting the host.
            record_hold(pending, interruption("unconfirmed"))
        except (PyramidError, OSError) as exc:
            raise UnconfirmedCheck(f"Check not sent. Cannot save its pending status: {exc}") from exc
    try:
        yield
    except UnconfirmedCheck:
        # The host completed but the verified candidate could not be published.
        raise
    except (PyramidError, OSError) as exc:
        diagnostic = diagnose(str(exc))
        try:
            with project_lock(paths):
                if diagnostic["category"] in WAITING:
                    record_hold(hold, diagnostic)
                # An approved retry that fails must never restore the original token.
                if not retry:
                    pending.unlink()
        except (PyramidError, OSError) as error:
            raise UnconfirmedCheck(f"{exc}. Check remains blocked. Cannot save its outcome: {error}") from error
        if retry and diagnostic["category"] not in WAITING:
            raise UnconfirmedCheck(f"{exc}. The previous approval has been consumed.") from exc
        raise
    else:
        try:
            with project_lock(paths):
                # Remove the fresh marker last. Interrupted cleanup must never
                # expose exactly the same hold set as before the approved send.
                for previous in clear:
                    if previous != pending:
                        previous.unlink(missing_ok=True)
                pending.unlink()
        except (PyramidError, OSError) as error:
            raise UnconfirmedCheck(f"Check remains blocked. Cannot clear its pending status: {error}") from error
