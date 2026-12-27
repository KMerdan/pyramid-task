"""Explain a 5.3 Check stop by the implementation or gate that produced it.

5.3 names a stop after its whole binding: plan revision, task state, lifecycle and
route. A replan or restore changes that name. The current ledger and the local
archives keep the values that name a stop saved right after its implementation or
since the last plan change. Any other stop stays unexplained.
"""
from contextlib import suppress
from itertools import product

from pyramid_errors import PyramidError
from pyramid_files import listed, load_json, project_paths
from pyramid_model_receipts import run_binding
from pyramid_state import _covered_assurance_tasks, audit_mutation_guard, canonical_sha256, lifecycle_state
from pyramid_storage import implementation_frontier, implementation_record, load_assurance_bundle


UNREADABLE = (PyramidError, OSError, ValueError, KeyError, TypeError, AttributeError)


def archives(paths):
    return {manifest.parent.name for manifest in paths["archives"].glob("*/manifest.json")}


def archive_state(paths, archive):
    """The sizes and times of what `recorded` reads. They change when an unreadable archive is repaired."""
    inside, found = project_paths(paths["archives"] / archive), []
    read = [inside[key] for key in ("plan", "state", "project", "baseline", "assurance")]
    with suppress(OSError):
        read += listed(inside["events"], ".json")
    for path in read:
        with suppress(OSError):
            item = path.stat()
            found.append([path.name, item.st_size, item.st_mtime_ns, item.st_ctime_ns])
    return canonical_sha256(found)


def implementations(paths):
    """Yield every ledger on disk: its archive, and the (plan ID, node, event ID, time, possible 5.3 names) in it.

    The current ledger has no archive. An unreadable one has no list, so its stops stay unexplained.
    """
    for archive in (None, *sorted(archives(paths))):
        try:
            entries = list(recorded(project_paths(paths["archives"] / archive) if archive else paths))
        except UNREADABLE:
            entries = None
        yield archive, entries


def recorded(paths):
    plan, state = load_json(paths["plan"]), load_json(paths["state"])
    if "model_policy" not in plan:
        return
    _, baseline, assurance = load_assurance_bundle(paths)
    nodes = {node["id"]: node for node in plan["nodes"]}
    events = [load_json(path) for path in listed(paths["events"], ".json")]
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
        yield plan["plan_id"], nid, None, None, set()
    for event in events:
        nid = event["node"]
        if event["type"] != "task.implemented" or nid not in nodes:
            continue
        # The binding of a gate covers only the work below it, so the name can mean any version of the gate.
        own = nid in _covered_assurance_tasks(plan, nodes[nid])
        yield plan["plan_id"], nid, event["id"], event["at"], set(names(event)) if own else set()
        if not own:
            yield plan["plan_id"], nid, None, None, set(names(event))
