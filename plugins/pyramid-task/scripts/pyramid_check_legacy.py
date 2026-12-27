"""Explain a 5.3 Check stop by the implementation that produced it.

5.3 names a stop after its whole binding: plan revision, task state, lifecycle and
route. A replan or restore changes that name. The current ledger and the local
archives keep the values that name a stop saved right after its implementation or
since the last plan change. Any other stop stays unexplained.
"""
from itertools import product

from pyramid_errors import PyramidError
from pyramid_files import load_json, project_paths
from pyramid_model_receipts import run_binding
from pyramid_state import audit_mutation_guard, canonical_sha256, lifecycle_state
from pyramid_storage import implementation_frontier, implementation_record, load_assurance_bundle


UNREADABLE = (PyramidError, OSError, ValueError, KeyError, TypeError, AttributeError)


def archives(paths):
    return {manifest.parent.name for manifest in paths["archives"].glob("*/manifest.json")}


def implementations(paths):
    """Yield every ledger on disk: its archive, and the (plan ID, node, event ID, possible 5.3 names) in it.

    The current ledger has no archive. An unreadable one is left out, so its stops stay unexplained.
    """
    for archive in (None, *sorted(archives(paths))):
        try:
            yield archive, list(recorded(project_paths(paths["archives"] / archive) if archive else paths))
        except UNREADABLE:
            continue


def recorded(paths):
    plan, state = load_json(paths["plan"]), load_json(paths["state"])
    if "model_policy" not in plan:
        return
    _, baseline, assurance = load_assurance_bundle(paths)
    nodes = {node["id"]: node for node in plan["nodes"]}
    events = [load_json(path) for path in paths["events"].glob("*.json")]
    # Archiving records the lifecycle under which earlier Checks ran.
    lifecycles = [lifecycle_state(state), *(e["before"] for e in events if e["type"] == "plan.archived")]
    frontier = implementation_frontier(paths)

    def names(event):
        nid = event["node"]
        # Its own event makes each name unique to one implementation of a reworked task.
        latest = {**frontier, nid: implementation_record(event)}
        # The task as it is now, then as this implementation left it.
        tasks = (plan["revision"], state["nodes"][nid]), (event["plan_revision"], event["after"])
        for (revision, item), lifecycle in product(tasks, lifecycles):
            guard = audit_mutation_guard(dict(plan, revision=revision),
                                         dict(state, lifecycle=lifecycle, nodes={**state["nodes"], nid: item}),
                                         nid, baseline, assurance, latest)
            yield canonical_sha256(run_binding(plan, "audit", nodes[nid], guard))

    for nid in nodes:
        # An outcome keeps one stop for the plan. 5.3 never saved any for it.
        yield plan["plan_id"], nid, None, set()
    for event in events:
        if event["type"] == "task.implemented" and event["node"] in nodes:
            yield plan["plan_id"], event["node"], event["id"], set(names(event))
