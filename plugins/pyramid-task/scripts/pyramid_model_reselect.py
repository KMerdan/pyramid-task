"""Replace the four model selections of an active routed intent.

Every receipt is bound to the selections, and a replan preserves them. This
owner-approved transaction is the only way to change them, so the ledger records
who moved the intent to another host or model, when and why.
"""
import copy

from pyramid_check_holds import pending_holds
from pyramid_errors import PyramidError
from pyramid_files import load_json, project_lock, project_paths, write_json
from pyramid_model_policy import policy_errors
from pyramid_reselect_transaction import publication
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


def orphaned(plan, state):
    """Work bound to the outgoing selections. It is reported, never blocked."""
    status = state["nodes"]
    primary = [node["id"] for node in plan["nodes"] if node["selection"] == "primary"]
    return {
        # An unsubmitted worker output keeps its old receipt and cannot be submitted.
        "working": [nid for nid in primary if status[nid]["execution"] == "working"],
        # A handoff fingerprint covers the plan file, so resume reports drift.
        "paused": [nid for nid in primary if status[nid]["execution"] == "paused"],
        # The next automatic Check uses the new Check model.
        "awaiting_check": [nid for nid in primary if status[nid]["execution"] == "implemented"
                           and status[nid]["verification"] == "pending"],
    }


def review(paths, plan, state, policy, catalog_sha256, actor, reason):
    effects = orphaned(plan, state)
    holds = pending_holds(paths, plan, state, effects["awaiting_check"])
    effects["held_checks"] = len(holds)
    preview = {
        "graph_version": state["graph_version"],
        "context": context_identity(plan, state),
        "before": selections(plan["model_policy"]),
        "after": selections(policy),
        "carried": [key for key in CARRIED if key in policy],
        "catalog_sha256": catalog_sha256,
        "actor": actor,
        "reason": reason,
        "orphaned": effects,
        "holds": holds,
    }
    return {"status": "preview", **preview, "preview_sha256": canonical_sha256(preview)}


def reselect_models(project, chosen, catalog_sha256, actor, reason, apply, expected=None, *,
                    expected_preview=None, ports=None):
    if ports is None:
        from pyramid_plan_bundle import default_ports
        ports = default_ports()
    if not actor.strip() or not reason.strip():
        raise PyramidError("Changing model selections requires an actor and the owner's approval in the reason")
    if not catalog_sha256 or not catalog_sha256.strip():
        raise PyramidError("Supply the reviewed catalog fingerprint")
    if apply and (not isinstance(expected, dict) or expected.get("graph_version") is None
                  or not expected.get("context_id")):
        raise PyramidError("Supply --expected-version and --expected-context from the preview")
    paths = project_paths(project)
    if not paths["plan"].is_file():
        raise PyramidError("An existing routed intent is required to change model selections")
    with project_lock(paths):
        paths, plan, state = ports.read_project(project)
        check_expected_version(plan, state, expected)
        require_active(state, "change model selections")
        current = plan.get("model_policy")
        if current is None:
            raise PyramidError("This intent has no model selection")
        policy = next_policy(current, chosen)
        preview = review(paths, plan, state, policy, catalog_sha256, actor, reason)
        if not apply:
            return preview
        if not expected_preview or expected_preview != preview["preview_sha256"]:
            raise PyramidError("Supply --expected-preview from the exact approved preview. Review changes again.")
        generation = ports.event_id()
        before = {"model_policy_sha256": canonical_sha256(current), **selections(current)}
        plan["model_policy"] = policy
        state["model_policy_sha256"] = canonical_sha256(policy)
        state["selection_generation"] = generation
        with publication(paths, plan["plan_id"], generation) as status:
            write_json(paths["plan"], plan)
            write_json(policy_marker(paths, plan["plan_id"]), policy)
            ports.commit(
                paths, state, actor=actor, event_type=EVENT_TYPE, event_id=lambda: generation,
                node=plan["intent"]["id"], before=before,
                after={"model_policy_sha256": state["model_policy_sha256"], **selections(policy)},
                payload={k: preview[k] for k in ("reason", "catalog_sha256", "carried", "orphaned",
                                                  "holds", "preview_sha256")},
            )
        # A filesystem error may be reported just after the head was replaced.
        event = load_json(paths["events"] / (generation + ".json"))
    result = {"status": "applied", "event": event, "orphaned": preview["orphaned"], **status}
    if status.get("recovery_status"):
        return {**result, "projection_status": "pending",
                "next_action": "Fix the local write error and run compile. The model change is committed."}
    try:
        compiled = ports.compile_project(project)
    except (OSError, PyramidError) as exc:
        return {**result, "projection_status": "pending", "projection_error": str(exc),
                "next_action": "Run compile to regenerate projections. The model change is committed."}
    return {**compiled, **result}
