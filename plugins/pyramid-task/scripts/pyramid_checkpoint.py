"""Save an advisory working draft and reconstruct a local continuation. Never dispatch or mutate tasks."""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

import pyramid_checkpoint_io as store
from pyramid_disclosure import read_record, record_path
from pyramid_errors import PyramidError
from pyramid_files import load_json, parse_time, project_lock, utc_now
from pyramid_handoff import HANDOFF_DRAFT_FIELDS, _handoff_path, _validate_handoff_draft, handoff_fingerprint_drift
from pyramid_handoff_io import _handoff_fingerprint
from pyramid_knowledge import knowledge
from pyramid_stage_context import visible_notes
from pyramid_state import canonical_sha256, check_expected_guard, context_identity, require_active, task_mutation_guard
from pyramid_storage import load_assurance_bundle, load_project

IO_ERRORS = (OSError, ValueError, KeyError, TypeError, RuntimeError, AttributeError)
DRAFT = "pyramid-handoff-draft-v1"


def validate(draft):
    for field in HANDOFF_DRAFT_FIELDS:
        store.require(isinstance(draft.get(field), list), f"Expected a handoff list for {field}")
    errors = _validate_handoff_draft(draft)
    store.require(not errors, "Invalid checkpoint draft: " + ", ".join(errors))
    return draft


def snapshot(folder, digest, nid):
    record = store.read(folder, digest)
    store.require(record["schema"] == "pyramid-checkpoint-v1" and record["node"] == nid
                  and record["workspace"] == folder.name, "Checkpoint belongs to another task or workspace")
    draft = {key: store.read(folder, ref) for key, ref in record["draft"].items()}
    return record, validate(draft)


def lease(item):
    expires = parse_time(item.get("lease_expires_at"))
    return bool(item["execution"] == "working" and item["owner"] and expires and expires.tzinfo
                and expires > datetime.now(timezone.utc))


def owner(args):
    paths, plan, state = load_project(args.project)
    require_active(state, "save a private checkpoint")
    item = state["nodes"].get(args.node)
    store.require(item and item["owner"] == args.actor and lease(item), "Checkpoint requires a current owned lease")
    _, baseline, assurance = load_assurance_bundle(paths, plan)
    guard = task_mutation_guard(plan, state, args.node, baseline, assurance)
    check_expected_guard(guard, args.expected_guard, "task")
    return paths, plan, state, baseline, assurance


def draft_for(args, folder, previous):
    data = load_json(Path(args.handoff or args.delta).expanduser())
    if args.handoff:
        return validate(data), {}, []
    if previous:
        old, draft = snapshot(folder, previous, args.node)
        store.require(old["guard"] == args.expected_guard and old["actor"] == args.actor,
                      "Scope changed. Reconcile the old draft and save a complete handoff")
        kept, decisions = old["files"], old["decision_refs"]
        for digest in set(kept.values()):
            store.verified(folder, digest)
    else:
        draft = {"schema": DRAFT, **{field: [] for field in HANDOFF_DRAFT_FIELDS}}
        if "recommended_first_action" in data:
            draft["next_steps"] = [data["recommended_first_action"]]
        kept, decisions = {}, []
    store.require(data and "schema" not in data, "Supply handoff fields to replace")
    draft.update(data)
    return validate(draft), kept, decisions


def save(args):
    try:
        paths, plan, _, _, _ = owner(args)
        folder = store.workspace(paths, plan, create=True)
        previous = store.latest(folder, args.node)
        store.require(previous == args.previous, "Check the current checkpoint and supply its digest with --previous")
        draft, kept, decisions = draft_for(args, folder, previous)
        # A decision pointer can locate a withdrawal too. Never archive or replay a grant.
        for name in args.consent_file:
            path = record_path(paths["root"], name)
            scope = read_record(path)["scope"]
            store.require(scope.get("project_sha256") == canonical_sha256(str(paths["root"]))
                          and scope.get("node") == args.node, "Decision belongs to another project or task")
            if str(path) not in decisions:
                decisions.append(str(path))
        fingerprint = _handoff_fingerprint(paths)
        for name in args.keep:
            path = Path(name).expanduser()
            store.require(str(path.resolve()) not in decisions, "Retain only the decision reference")
            source, digest = store.retain(folder, path)
            kept[source] = digest
        references = {k: store.put(folder, v) for k, v in draft.items()}
        # Hashing/copying explicit files does not hold the project lock.
        store.require(fingerprint == _handoff_fingerprint(paths), "Worktree or plan changed during capture")
        with project_lock(paths):
            paths, plan, state, baseline, assurance = owner(args)
            store.require(store.workspace(paths, plan) == folder and store.latest(folder, args.node) == previous,
                          "Another save or project change won the race. Inspect before updating")
            notes = visible_notes(paths, plan, state, args.node, args.expected_guard, baseline, assurance)
            record = {"schema": "pyramid-checkpoint-v1", "workspace": folder.name, "node": args.node,
                      "actor": args.actor, "guard": args.expected_guard, "saved_at": utc_now(),
                      "context": context_identity(plan, state), "previous": previous, "draft": references,
                      "fingerprint": fingerprint, "files": kept, "decision_refs": decisions,
                      "notes": store.put(folder, notes)}
            old = store.read(folder, previous) if previous else {}
            if old and all(old.get(k) == v for k, v in record.items() if k not in ("saved_at", "previous")):
                digest, previous = previous, old["previous"]
            else:
                digest = store.put(folder, record)
                store.publish(folder, args.node, digest)
        return {"schema": "pyramid-checkpoint-saved-v1", "node": args.node, "checkpoint_id": digest,
                "previous": previous, "files": len(kept), "authority": "reference_only"}
    except IO_ERRORS as exc:
        raise PyramidError(f"Cannot save local checkpoint: {exc}") from exc


def row(folder, nid, item):
    return {"node": nid, "execution": item["execution"], "verification": item["verification"],
            "health": item["health"], "owner": item["owner"], "lease_expires_at": item["lease_expires_at"],
            "lease_active": lease(item), "handoff_id": item["active_handoff_id"],
            "checkpoint_id": store.latest(folder, nid) if folder else None}


def source_status(paths, name, digest):
    # Only revisit explicitly retained, ordinary worktree files. Never open an
    # external path, a draft reference, or a command from a recovered record.
    from pyramid_files import _file_sha256
    source = Path(name)
    if not source.is_relative_to(paths["root"]) or ".." in source.parts:
        return "outside-project"
    try:
        if source.resolve() != source or not source.is_file():
            return "unavailable"
        return "matches" if _file_sha256(source) == digest else "changed"
    except (OSError, RuntimeError):
        return "unavailable"


def saved_view(folder, digest, current, paths, notes, full):
    record, draft = snapshot(folder, digest, current["node"])
    drift = handoff_fingerprint_drift(record, _handoff_fingerprint(paths))
    if record["guard"] != current["guard"]:
        drift.append("task guard changed")
    if digest != current["checkpoint_id"]:
        drift.append("historical checkpoint")
    if not current["lease_active"] or current["owner"] != record["actor"]:
        drift.append("original lease unavailable")
    old_notes = store.read(folder, record["notes"])
    changed = old_notes != notes
    files, unavailable, changed_sources = [], [], 0
    for path, ref in record["files"].items():
        try:
            location = store.verified(folder, ref)
        except IO_ERRORS:
            unavailable.append(ref)
            continue
        status = source_status(paths, path, ref)
        if status in ("changed", "unavailable"):
            changed_sources += 1
        if full:
            files.append({"source": path, "sha256": ref, "copy": str(location), "source_status": status})
    if unavailable:
        drift.append("missing or damaged retained files")
    if changed_sources:
        drift.append("retained worktree sources changed or unavailable")
    result = {"id": digest, "previous": record["previous"], "saved_at": record["saved_at"],
              "summary": draft["summary"], "recommended_first_action": draft["recommended_first_action"],
              "drift": drift, "notes_changed": changed, "retained": len(record["files"]),
              "unavailable": unavailable, "decision_count": len(record["decision_refs"]),
              "checks": len(draft["checks"]), "blockers": len(draft["blockers"])}
    if full:
        result.update(draft=draft, files=files, decision_refs=record["decision_refs"], context=record["context"])
        if changed:
            result["historical_notes"] = old_notes
    return result


def continuation_row(folder, nid, item, *, listing=False):
    try:
        return row(folder, nid, item)
    except IO_ERRORS:
        if not listing and not item.get("active_handoff_id"):
            raise
        return row(None, nid, item)


def add_recovery_status(result, paths, plan, state):
    from pyramid_recovery_status import describe
    nodes = result["nodes"]
    details = describe(paths, plan, [
        (row["node"], row["handoff_id"], state["nodes"][row["node"]].get("paused_by"), row["execution"])
        for row in nodes])
    for row in nodes:
        row["recovery"] = details[row["node"]]
        if row["handoff_id"] and row["recovery"]["checkpoint"]["status"] != "available":
            row["checkpoint_id"] = None
    return result
def continuation_nodes(folder, state):
    return [continuation_row(folder, n, item, listing=True) for n, item in sorted(state["nodes"].items())
            if item["execution"] in ("paused", "working")]


def inspect_continuation(project, nid, full=False, checkpoint_id=None):
    try:
        paths, plan, state = load_project(project)
        try:
            folder = store.workspace(paths, plan)
        except IO_ERRORS:
            if checkpoint_id:
                raise
            folder = None  # An unavailable private store cannot hide a formal handoff.
        result = {"schema": "pyramid-continuation-v1", "authority": "reference_only",
                  "context": context_identity(plan, state), "nodes": []}
        if nid == "*":
            result["nodes"] = continuation_nodes(folder, state)
            return add_recovery_status(result, paths, plan, state)
        item = state["nodes"].get(nid)
        store.require(item, "Unknown continuation task")
        current = continuation_row(folder, nid, item)
        result["nodes"].append(current)
        add_recovery_status(result, paths, plan, state)
        _, baseline, assurance = load_assurance_bundle(paths, plan)
        guard = task_mutation_guard(plan, state, nid, baseline, assurance)
        current["guard"] = guard
        current["blocker"] = item.get("blocker")
        previous = item.get("last_handoff")
        if previous:
            handoff = load_json(_handoff_path(paths, previous["id"]))
            current["formal"] = {"id": handoff["id"], "sha256": canonical_sha256(handoff),
                                 "recommended_first_action": handoff["recommended_first_action"],
                                 "accepted_stale_drift": previous.get("accepted_stale_drift", [])}
            if full:
                current["formal"]["record"] = handoff
        view = knowledge(plan, state, nid)
        notes = visible_notes(paths, plan, state, nid, guard, baseline, assurance)
        current["memory"] = {"knowledge": len(view["items"]), "omitted": view["omitted"], "note_sets": len(notes)}
        if full:
            current["memory"].update(items=view["items"], worker_notes=notes)
        digest = checkpoint_id or current["checkpoint_id"]
        if digest:
            current["saved"] = saved_view(folder, digest, current, paths, notes, full)
        # Only an explicitly selected or successfully read draft can supply
        # saved content. A broken private head cannot hide a validated pause.
        store.require(load_json(paths["state"]) == state and
                      (not digest or store.latest(folder, nid) == current["checkpoint_id"]),
                      "Continuation changed during inspection. Refresh before acting")
        return result
    except IO_ERRORS as exc:
        raise PyramidError(f"Cannot inspect local recovery material: {exc}") from exc
