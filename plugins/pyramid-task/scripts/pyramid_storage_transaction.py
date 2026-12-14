"""Recoverable, local, multi-file publication for explicitly managed storage.

Prepare every output before the first move. Journal both generations, keep all
old entries until validation and reject a third generation during replay.
"""
from __future__ import annotations

import os
from pathlib import Path
import shutil
import uuid

from pyramid_files import _file_sha256, project_lock, project_paths
from pyramid_local import durable, fingerprint, instance, read_local, sync_dir
from pyramid_project_queries import validate_project
from pyramid_storage_plan import LOCAL, archive_id, ensure, files, pin, validate_snapshot

HOT = ("plan", "project", "baseline", "assurance", "events", "handoffs", "reports",
       "dossiers", "history", "state", "ready", "docs", "html", "head", "graph")
MARKER = LOCAL + "/switch.json"


def boundary(phase):
    """Fault seam for the interruption matrix."""


def version(path):
    ensure(path.resolve() == path, "Indirect transition path")
    if not path.exists():
        return None
    if path.is_dir():
        return fingerprint(files(path))
    ensure(path.is_file(), "Unsupported transition path")
    return _file_sha256(path)


def paths_for(root, key):
    if key.startswith("archive/"):
        return root / ".pyramid/archives" / archive_id(key.split("/", 1)[1])
    ensure(key in HOT, "Unrecognized switch entry")
    return project_paths(root)[key]


def record(root, job):
    durable(root / MARKER, {**job, "digest": fingerprint(job)})


def journal(root):
    raw = read_local(root / MARKER)
    signature = raw.pop("digest")
    ensure(raw["schema"] == "pyramid-storage-switch-v1" and raw["instance"] == instance(root)
           and signature == fingerprint(raw) and uuid.UUID(raw["id"]).hex == raw["id"]
           and raw["operation"] in ("restore", "materialize", "offload")
           and raw["phase"] in ("staging", "publishing", "verified"), "Untrusted transition")
    archive_id(raw["archive_id"])
    for entry in raw["entries"]:
        paths_for(root, entry["key"])
    return raw


def folder(root, job):
    location = root / LOCAL / "staging" / job["id"]
    ensure(location.resolve() == location, "Indirect transition staging")
    return location


def begin(root, operation, name):
    marker = root / MARKER
    ensure(not marker.exists(), "Run storage recover first")
    job = dict(schema="pyramid-storage-switch-v1", operation=operation, id=uuid.uuid4().hex,
               instance=instance(root), phase="staging", archive_id=name, entries=[])
    record(root, job)
    stage = folder(root, job)
    durable(stage / "owner.json", {"job": job["id"]})
    boundary("staging")
    return job, stage / "new"


def discard(root, job):
    stage = folder(root, job)
    if stage.exists():
        owner = stage / "owner.json"
        if any(stage.iterdir()):
            ensure(read_local(owner) == {"job": job["id"]}, "Unknown transition data")
            for item in stage.iterdir():
                if item == owner:
                    continue
                ensure(item.name in ("old", "new") and not item.is_symlink(),
                       "Unknown transition staging entry")
                shutil.rmtree(item)
            owner.unlink()
        stage.rmdir()
        sync_dir(stage.parent)
    (root / MARKER).unlink()
    sync_dir(root / LOCAL)


def persist_tree(root):
    for directory, _, names in os.walk(root, topdown=False):
        for name in names:
            path = Path(directory) / name
            ensure(path.is_file() and not path.is_symlink(), "Invalid staged file")
            with path.open("rb") as stream:
                os.fsync(stream.fileno())
        sync_dir(Path(directory))


def move(source, dest):
    ensure(not os.path.lexists(dest), "Transition destination has changed")
    created = []
    cursor = dest.parent
    while not cursor.exists():
        created.append(cursor)
        cursor = cursor.parent
    dest.parent.mkdir(parents=True, exist_ok=True)
    for item in reversed(created):
        sync_dir(item.parent)
    ensure(dest.resolve() == dest, "Indirect transition target")
    os.rename(source, dest)
    sync_dir(dest.parent)
    sync_dir(source.parent)


def prepare_commit(root, job, keys, *, expected=None):
    stage = folder(root, job)
    for key in keys:
        live = paths_for(root, key)
        new = paths_for(stage / "new", key)
        old_hash, new_hash = version(live), version(new)
        if expected is not None and key in expected:
            ensure(old_hash == expected[key], "Current state changed")
        if old_hash == new_hash:
            continue
        if key.startswith("archive/"):
            ensure(old_hash is None or job["operation"] == "offload" and new_hash is None,
                   "Cannot overwrite a rollback archive")
        job["entries"].append(dict(key=key, old=old_hash, new=new_hash))
    ensure(job["entries"], "Empty transition")
    persist_tree(stage)
    job["phase"] = "publishing"
    record(root, job)
    boundary("prepared")


def advance(root, job):
    stage = folder(root, job)
    entries = []
    for entry in job["entries"]:
        key = entry["key"]
        live, old, new = [paths_for(base, key) for base in (root, stage / "old", stage / "new")]
        actual = (version(live), version(old), version(new))
        a, b = entry["old"], entry["new"]
        ensure(actual in ((a, None, b), (None, a, b), (b, a, None)), "Concurrent change. Keep both generations")
        entries.append((live, old, new, a, b))
    for live, old, new, a, b in entries:
        if a is not None and not old.exists():
            move(live, old)
            boundary("saved")
        if b is not None and new.exists():
            move(new, live)
            boundary("installed")
    ensure(all(version(live) == b for live, old, new, a, b in entries), "Switch validation failed")
    if job["operation"] == "restore":
        ensure(validate_project(root)["valid"], "Restored V3 validation failed")
    for e in job["entries"]:
        if e["key"].startswith("archive/") and e["new"]:
            validate_snapshot(paths_for(root, e["key"]), e["key"].split("/", 1)[1])
    job["phase"] = "verified"
    record(root, job)
    boundary("verified")


def recover(project, *, apply=False, expected=None):
    root = Path(project).expanduser().resolve()
    marker = root / MARKER
    if not marker.exists():
        return dict(status="consistent")
    job = journal(root)
    key = fingerprint(job)
    if not apply:
        return dict(status="pending", operation=job["operation"], phase=job["phase"], expected=key)
    ensure(expected == key, "Stale recovery decision")
    from pyramid_local import check_local
    check_local(project_paths(root), LOCAL)
    with pin(root / ".pyramid", exclusive=True), project_lock(project_paths(root), recovery=True):
        ensure(journal(root) == job, "Concurrent recovery")
        if job["phase"] == "publishing":
            if job["operation"] == "offload":
                # No renewed retention approval after a crash. Restore the original.
                entry, = job["entries"]
                old = paths_for(folder(root, job) / "old", entry["key"])
                live = paths_for(root, entry["key"])
                if not live.exists() and version(old) == entry["old"]:
                    move(old, live)
                ensure(version(live) == entry["old"] and not old.exists(), "Offload source changed")
            else:
                advance(root, job)
        if job["phase"] == "verified":
            for entry in job["entries"]:
                ensure(version(paths_for(root, entry["key"])) == entry["new"],
                       "Newer work present. Retain recovery data")
            if job["operation"] == "offload":
                from pyramid_pack_io import contents
                contents(root, job["archive_id"])
        discard(root, job)
        return dict(status="recovered", operation=job["operation"])
