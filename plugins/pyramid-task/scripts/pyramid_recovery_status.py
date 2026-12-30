"""Reference-only availability. No private content or locator leaves this module."""
from __future__ import annotations

import pyramid_checkpoint_io as checkpoints
import pyramid_inventory_io as store
import pyramid_resources as resources
from pyramid_files import utc_now
from pyramid_local import fingerprint, native
from pyramid_inventory import label, moved_workspace as moved_from_origin

ERRORS = (OSError, ValueError, RuntimeError, KeyError, AttributeError, TypeError)


def moved_workspace(paths, plan):
    """A prior is a hint to explain unavailability, never a path to open."""
    try:
        folder = store.directory(paths["root"], create=False)
        key = fingerprint([native(paths["root"]), native(paths["meta"])])
        prior, _ = store.previous(folder / (key + ".json"))
        return bool(prior and prior["observation"]["identities"]["intent"]["plan_id"] == plan["plan_id"]
                    and moved_from_origin(prior, paths["root"]))
    except ERRORS:
        return False


def consumers(paths):
    """Keep native consumers distinct from the holder even when local seals are lost."""
    try:
        root = paths["root"]
        if (root / resources.PRIVATE).is_symlink():
            return None
        current = resources.binding(paths)
        view = resources.view(root, resources.load_registry(root, current), current)
        if view["status"] == "protected":
            return None
        rows = (view["claims"] or {}).get("resources", [])
        return {task: len({c for row in rows if row.get("task") == task for c in row["consumers"]})
                for task in {r.get("task") for r in rows}}
    except ERRORS:
        return None


def describe(paths, plan, tasks, *, moved=None):
    """Input task tuples are (node ID, active handoff ID, paused by, execution)."""
    if moved is None:
        moved = moved_workspace(paths, plan) if paths else False
    counts = consumers(paths) if paths and tasks else None
    result = {}
    for node, active, actor, execution in tasks:
        formal = "verified" if active else "absent"
        reason = "validated-pause" if active else "no-active-handoff"
        if paths:
            status, why = checkpoints.availability(paths, plan, node, moved=moved)
        else:
            status, why = "unknown", "last-known-only"
            formal, reason = status, why
        at = utc_now()
        result[node] = dict(
            paused_by=label(actor), resource_consumers=None if counts is None else counts.get(node, 0),
            handoff=dict(status=formal, reason=reason, observed_at=at),
            checkpoint=dict(status=status, reason=why, observed_at=at),
            next_action="locate-source" if not paths else
                        "review-resume-guards" if execution == "paused" else "inspect-task")
    return result
