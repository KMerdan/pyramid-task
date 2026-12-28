"""Recover a single route publication. The atomic head replacement commits it."""
from __future__ import annotations

import hashlib
import json
import os
import re
from contextlib import contextmanager

from pyramid_errors import PyramidError
from pyramid_files import _file_sha256, load_json
from pyramid_local import durable, sync_dir, sync_if_supported
from pyramid_model_receipts import policy_marker
from pyramid_resources import finish_reselection, prepare_reselection

SCHEMA = "pyramid-reselection-undo-v1"


def _require(condition):
    if not condition:
        raise PyramidError("Inconsistent model reselection journal. Preserve the project for recovery.")


def _read(path):
    _require(path.resolve() == path)
    return path.read_bytes().decode("utf-8") if path.exists() else None


def _replace(path, text, staging):
    # All five writes reuse the journal's one exclusive path outside the hashed
    # collections. Recovery also uses this path and can itself be interrupted.
    fd = os.open(staging, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    with os.fdopen(fd, "wb") as stream:
        stream.write(text.encode("utf-8"))
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(staging, path)
    sync_if_supported(path.parent)


def _restore(path, original, staging):
    if _read(path) == original:
        return
    if original is None:
        _discard(path)
    else:
        _replace(path, original, staging)


def _discard(path):
    path.unlink()
    sync_if_supported(path.parent)


def recover_locked(paths):
    """Never replay a journal over an unrelated head or remove a historical event."""
    journal = paths["reselection"]
    _require(journal.resolve() == journal)
    undo = load_json(journal)
    digest = undo.pop("sha256", None)
    _require(undo.get("schema") == SCHEMA and digest == _digest(undo))
    eid = undo["event_id"]
    _require(re.fullmatch(r"EVENT-[0-9]+T[0-9]+Z-[A-F0-9]{8}", eid))
    staging = paths["meta"] / f".{eid}.tmp"
    _require(undo.get("staging", staging.name) == staging.name and staging.resolve() == staging)
    event = paths["events"] / (eid + ".json")
    _require(event.resolve() == event)
    head = load_json(paths["head"])
    if head["event"]["id"] == eid:
        _require(head["event"]["sha256"] == _file_sha256(event))
        result = finish_reselection(paths, undo["resources"])
        _discard(journal)
        return result

    _require(_file_sha256(paths["head"]) == undo["head_sha256"])
    for name in ("plan", "state"):
        _require(hashlib.sha256(undo[name].encode()).hexdigest() == head["files"][name])
    plan = json.loads(undo["plan"])
    marker = policy_marker(paths, plan["plan_id"])
    if staging.exists():
        _require("staging" in undo and staging.is_file())
        _discard(staging)
    if event.exists():
        record = load_json(event)
        _require(record["id"] == eid and record["type"] == "plan.models-reselected"
                 and record["previous_event_id"] == head["event"]["id"]
                 and record["graph_version"] == head["context"]["graph_version"] + 1)
        event.unlink()
        sync_if_supported(event.parent)
    _restore(paths["state"], undo["state"], staging)
    _restore(marker, undo["marker"], staging)
    _restore(paths["plan"], undo["plan"], staging)
    _discard(journal)
    return None


def _digest(data):
    return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()


@contextmanager
def publication(paths, plan_id, event_id):
    """Caller holds the project lock. Recovery is idempotent even if interrupted."""
    marker = policy_marker(paths, plan_id)
    journal = paths["reselection"]
    _require(journal.resolve() == journal and not journal.exists())
    event = paths["events"] / (event_id + ".json")
    staging = paths["meta"] / f".{event_id}.tmp"
    _require(not event.exists() and not staging.exists() and staging.resolve() == staging)
    undo = dict(schema=SCHEMA, event_id=event_id, head_sha256=_file_sha256(paths["head"]),
                plan=_read(paths["plan"]), state=_read(paths["state"]), marker=_read(marker), staging=staging.name)
    undo["resources"] = prepare_reselection(paths)
    # Resource claims always need a folder that can be synced. Find out before anything changes.
    durable(journal, {**undo, "sha256": _digest(undo)}, sync=sync_dir if undo["resources"] else sync_if_supported)
    status = {}

    def write(path, data):
        _replace(path, json.dumps(data, ensure_ascii=False, indent=2) + "\n", staging)
        if path == event:
            # Keep the exact published event even when the head write returns a
            # late error or the file becomes unreadable after the commit.
            status["event"] = data

    try:
        yield write, status
    except Exception:
        if load_json(paths["head"])["event"]["id"] != event_id:
            recover_locked(paths)
            raise
    try:
        status.update(finish_reselection(paths, undo["resources"]))
        _discard(journal)
    except (OSError, PyramidError) as exc:
        # Keep the journal until the next reader completes the same release.
        status.update(recovery_status="pending", recovery_error=str(exc))
