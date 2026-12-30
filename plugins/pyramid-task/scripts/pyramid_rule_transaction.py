"""Recover plan publications that introduce or replace project policy.

The existing project head commits the change. A reset/restore already saved a
complete validated snapshot, so the journal holds only its ID and digest. A
replan needs undo images only for the files that can change before its head.
"""
from __future__ import annotations

from contextlib import contextmanager
import hashlib
import re
import shutil

from pyramid_errors import PyramidError
from pyramid_files import _file_sha256, load_json, present, write_json
from pyramid_local import fingerprint, native
from pyramid_state import canonical_sha256

FILES = ("plan", "state", "project", "baseline", "assurance")
COLLECTIONS = ("events", "handoffs", "reports", "dossiers")


def journal(paths):
    return paths["meta"] / "rule-publication.pending.json"


def _require(ok):
    if not ok:
        raise PyramidError("Inconsistent project rule publication. Preserve the checkout and restore a verified backup.")


def _read(path):
    _require(path.resolve() == path)
    return path.read_text(encoding="utf-8") if present(path) else None


def _sha(value):
    return hashlib.sha256(value.encode("utf-8")).hexdigest() if value is not None else None


def _backup(paths, archive_id, expected):
    _require(isinstance(archive_id, str) and archive_id not in {".", ".."}
             and "/" not in archive_id and "\\" not in archive_id)
    base = paths["archives"] / archive_id / ".pyramid"
    _require(base.resolve() == base and _file_sha256(base / "head.json") == expected)
    from pyramid_storage import _canonical_file_hashes
    _require(load_json(base / "head.json")["files"] ==
             _canonical_file_hashes({key: base / paths[key].name for key in (*FILES, *COLLECTIONS)}))
    return base


def recover_locked(paths):
    marker = journal(paths)
    _require(marker.resolve() == marker)
    undo = load_json(marker)
    check = undo.pop("sha256", None)
    _require(undo.get("schema") == "pyramid-rule-publication-v1" and check == fingerprint(undo)
             and undo["identity"] == native(paths["meta"]))
    current = _sha(_read(paths["head"]))
    if current and current != undo["head"]:
        # A later or unrelated head is never a rollback target.
        head = load_json(paths["head"])
        event_id = head["event"]["id"]
        _require(re.fullmatch(r"EVENT-[0-9]+T[0-9]+Z-[A-F0-9]{8}", event_id))
        event = paths["events"] / (event_id + ".json")
        _require(head["event"]["sha256"] == _file_sha256(event)
                 and load_json(event)["type"] == undo["event_type"]
                 and head["context"]["plan_id"] == undo["plan_id"]
                 and canonical_sha256(load_json(paths["state"]).get("rules")) == undo["rules"])
        marker.unlink()
        return
    archive = undo.get("archive")
    if archive:
        # Only the validated archived generation at the same root may replace
        # the incomplete switch. A second interrupted recovery repeats safely.
        base = _backup(paths, archive, undo["head"])
        for key in (*FILES, *COLLECTIONS, "head"):
            origin = base / paths[key].name
            target = paths[key]
            _require(target.resolve() == target)
            if key in COLLECTIONS:
                if present(target):
                    shutil.rmtree(target)
                if present(origin):
                    shutil.copytree(origin, target)
            elif present(origin):
                shutil.copy2(origin, target)
            else:
                target.unlink(missing_ok=True)
    else:
        _require(current == undo["head"])
        head = load_json(paths["head"]) if current else None
        for key in FILES:
            text = undo["before"][key]
            _require(not head or _sha(text) == head["files"][key])
            if _read(paths[key]) == text:
                continue
            if text is None:
                paths[key].unlink(missing_ok=True)
            else:
                # Preserve the original serialization and its exact head hash.
                staged = marker.with_suffix(".restore")
                _require(staged.resolve() == staged)
                staged.unlink(missing_ok=True)
                with staged.open("x", encoding="utf-8") as stream:
                    stream.write(text)
                staged.replace(paths[key])
        event_id = undo.get("event_id")
        if event_id:
            _require(re.fullmatch(r"EVENT-[0-9]+T[0-9]+Z-[A-F0-9]{8}", event_id))
            event = paths["events"] / (event_id + ".json")
            _require(event.resolve() == event)
            if present(event):
                entry = load_json(event)
                _require(entry["id"] == event_id and entry["type"] == undo["event_type"]
                         and entry["previous_event_id"] == (head and head["event"]["id"]))
                event.unlink()
    marker.unlink()


def enroll(paths, state, event, writer):
    """Bind the ledger to a second head-checked file, independent of state."""
    if event["type"] not in ("plan.created", "plan.restored", "plan.replanned",
                            "rule.exception-granted", "rule.exception-revoked"):
        return
    marker = journal(paths)
    if present(marker):
        data = load_json(marker)
        _require(data.pop("sha256") == fingerprint(data) and data["event_type"] == event["type"])
        data["event_id"] = event["id"]
        write_json(marker, {**data, "sha256": fingerprint(data)})
    if state.get("rules"):
        manifest = load_json(paths["project"])
        key = canonical_sha256(state["rules"])
        if manifest.get("rules_sha256") != key:
            writer(paths["project"], {**manifest, "rules_sha256": key})


@contextmanager
def publication(paths, plan, rules, event_type, archive=None):
    if not rules:
        yield
        return
    marker = journal(paths)
    _require(marker.resolve() == marker and not present(marker))
    head = _sha(_read(paths["head"]))
    data = dict(schema="pyramid-rule-publication-v1", identity=native(paths["meta"]),
                event_type=event_type, plan_id=plan["plan_id"], rules=canonical_sha256(rules), head=head)
    if archive:
        _backup(paths, archive, head)
        data["archive"] = archive
    else:
        data["before"] = {key: _read(paths[key]) for key in FILES}
    write_json(marker, {**data, "sha256": fingerprint(data)})
    try:
        yield
    except Exception:
        recover_locked(paths)
        raise
    marker.unlink()
