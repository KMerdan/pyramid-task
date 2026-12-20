"""Replace the four model selections of an active routed intent.

Every receipt is bound to the selections, and a replan preserves them. This
owner-approved transaction is the only way to change them, so the ledger records
who moved the intent to another host or model, when and why.
"""
import copy

from pyramid_errors import PyramidError
from pyramid_files import project_lock, write_json
from pyramid_model_policy import policy_errors
from pyramid_model_receipts import policy_marker
from pyramid_state import canonical_sha256, check_expected_version, context_identity, require_active

EVENT_TYPE = "plan.models-reselected"
# The verification strategy was confirmed for the intent, not for a host.
CARRIED = ("lean", "lean_acceptance", "strategy")


def selections(policy):
    return {key: copy.deepcopy(policy[key]) for key in ("host", "roles", "resolved") if key in policy}


def next_policy(current, chosen):
    policy = selections(chosen)
    for key in CARRIED:
        if key in current:
            policy[key] = copy.deepcopy(current[key])
    errors = policy_errors(policy)
    if errors:
        raise PyramidError(errors[0])
    if policy == current:
        raise PyramidError("The intent already uses these model selections")
    return policy


def orphaned(paths, plan, state):
    """Work bound to the outgoing selections. It is reported, never blocked."""
    status = state["nodes"]
    primary = [node["id"] for node in plan["nodes"] if node["selection"] == "primary"]
    holds = paths["meta"] / "model-runs" / "checks"
    return {
        # An unsubmitted worker output keeps its old receipt and cannot be submitted.
        "working": [nid for nid in primary if status[nid]["execution"] == "working"],
        # A handoff fingerprint covers the plan file, so resume reports drift.
        "paused": [nid for nid in primary if status[nid]["execution"] == "paused"],
        # The next automatic Check uses the new Check model.
        "awaiting_check": [nid for nid in primary if status[nid]["execution"] == "implemented"
                           and status[nid]["verification"] == "pending"],
        "held_checks": len(list(holds.glob("*.hold.json"))) if holds.is_dir() else 0,
    }


def _prepare(plan, state, chosen, expected):
    check_expected_version(plan, state, expected)
    require_active(state, "change model selections")
    current = plan.get("model_policy")
    if current is None:
        raise PyramidError("This intent has no model selection")
    return current, next_policy(current, chosen)


def reselect_models(project, chosen, catalog_sha256, actor, reason, apply, expected=None, *, ports=None):
    if ports is None:
        from pyramid_plan_bundle import default_ports
        ports = default_ports()
    if not actor.strip() or not reason.strip():
        raise PyramidError("Changing model selections requires an actor and the owner's approval in the reason")
    paths, plan, state = ports.read_project(project)
    current, policy = _prepare(plan, state, chosen, expected)
    if not apply:
        return {
            "status": "preview",
            "graph_version": state["graph_version"],
            "context": context_identity(plan, state),
            "before": selections(current),
            "after": selections(policy),
            "carried": [key for key in CARRIED if key in current],
            "catalog_sha256": catalog_sha256,
            "orphaned": orphaned(paths, plan, state),
        }
    with project_lock(paths):
        paths, plan, state = ports.read_project(project)
        current, policy = _prepare(plan, state, chosen, expected)
        effects = orphaned(paths, plan, state)
        before = {"model_policy_sha256": canonical_sha256(current), **selections(current)}
        plan["model_policy"] = policy
        state["model_policy_sha256"] = canonical_sha256(policy)
        # Contracts, claims and the revision stay as they are. Only the route changes.
        write_json(paths["plan"], plan)
        write_json(policy_marker(paths, plan["plan_id"]), policy)
        event = ports.commit(
            paths,
            state,
            actor=actor,
            event_type=EVENT_TYPE,
            node=plan["intent"]["id"],
            before=before,
            after={"model_policy_sha256": state["model_policy_sha256"], **selections(policy)},
            payload={
                "reason": reason,
                "catalog_sha256": catalog_sha256,
                "carried": [key for key in CARRIED if key in current],
                "orphaned": effects,
            },
        )
    compiled = ports.compile_project(project)
    return {"status": "applied", "event": event, "orphaned": effects, **compiled}
