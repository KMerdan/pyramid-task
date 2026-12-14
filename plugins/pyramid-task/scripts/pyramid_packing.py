"""One verified export per maintenance window. The V3 directory remains authoritative."""
from __future__ import annotations

from contextlib import contextmanager
import os
import shutil
import uuid

from pyramid_files import _file_sha256, project_lock, project_paths
from pyramid_local import check_local, durable, fingerprint, instance, read_local, sync_dir
from pyramid_pack_io import contents, encode, package
from pyramid_storage_plan import (LOCAL, archive_id, busy, ensure, files, pin, plan_storage,
                                  space, validate_snapshot)


def prepare(paths):
    root = paths["root"]
    check_local(paths, LOCAL)
    local = root / LOCAL
    for target in (local, local / "packs", local / "staging"):
        ensure(target.resolve() == target, "Indirect staging path")
        if not target.exists():
            target.mkdir(mode=0o700)
            sync_dir(target.parent)
        ensure(target.stat().st_dev == paths["meta"].stat().st_dev, "Different staging volume")
    return local


def recover_stage(root):
    """Only while holding the domain lock. Never sweep unrelated temporary files."""
    local = root / LOCAL
    marker = local / "packing.json"
    if marker.exists():
        job = read_local(marker)
        ensure(job["instance"] == instance(root) and job["schema"] == "pyramid-pack-job-v1"
               and uuid.UUID(job["id"]).hex == job["id"], "Unknown packing job")
        target = local / "staging" / job["id"]
        ensure(target.resolve() == target, "Indirect packing job")
        if target.exists() and not any(target.iterdir()):
            target.rmdir()
        elif target.exists():
            ensure(read_local(target / "job.json") == job, "Unidentified staging data")
            shutil.rmtree(target)
            sync_dir(target.parent)
        marker.unlink()
        sync_dir(local)


@contextmanager
def staging(root, name, source_digest):
    local = root / LOCAL
    recover_stage(root)
    job = dict(schema="pyramid-pack-job-v1", instance=instance(root), archive_id=name,
               source_sha256=source_digest, id=uuid.uuid4().hex)
    temp = local / "staging" / job["id"]
    durable(local / "packing.json", job)
    try:
        durable(temp / "job.json", job)
        yield temp
    finally:
        recover_stage(root)


def boundary(phase):
    """Test seam for abrupt termination between durable publication steps."""


def pack(project, name, *, idle=False):
    name = archive_id(name)
    paths = project_paths(project)
    root, source = paths["root"], paths["archives"] / name
    ensure(source.resolve() == source and source.is_dir(), "Missing or indirect source")
    with pin(paths["meta"], exclusive=True):
        local = prepare(paths)
        recover_stage(root)
        target = package(root, name)
        ensure(not busy(source), "Archive has active readers")
        with pin(source):
            plan = plan_storage(root, pinned=name, idle=idle)
            selected = next((row for row in plan["archives"] if row["archive_id"] == name), None)
            ensure(not plan["deferred"] and selected, "Storage busy or recovery required")
            if target.exists():
                existing = contents(root, name)
                ensure(selected.get("source_sha256") == existing["source_sha256"],
                       "Source changed since export")
                return dict(status="already-packed", archive_id=name, retained=True)
            ensure(not selected["blockers"], "Ineligible archive: " + ", ".join(selected["blockers"]))
            head = _file_sha256(paths["head"])

            def checkpoint():
                ensure(not busy(root) and head == _file_sha256(paths["head"]),
                       "Foreground work or changed head. Retry later")

            entries = files(source, checkpoint)
            ensure(fingerprint(entries) == selected["source_sha256"], "Source changed")
            ensure(not space(local, entries)["shortfall"], "Insufficient pack space")
            archive, _ = validate_snapshot(source, name)
            with staging(root, name, selected["source_sha256"]) as temp:
                dest = temp / "bundle"
                dest.mkdir(mode=0o700)
                compressed = dest / "members.zip"
                encode(source, compressed, entries, checkpoint)
                boundary("zip")
                manifest = dict(schema="pyramid-pack-manifest-v1", members=entries,
                                source_sha256=selected["source_sha256"], archive=archive,
                                evidence=selected["evidence"])
                durable(dest / "manifest.json", manifest)
                catalog = dict(schema="pyramid-pack-catalog-v1", instance=instance(root),
                               archive_id=name, manifest_sha256=fingerprint(manifest),
                               sha256=_file_sha256(compressed), bytes=compressed.stat().st_size)
                durable(dest / "catalog.json", catalog)
                boundary("catalog")
                trial = temp / "trial"
                contents(root, name, folder=dest, destination=trial, checkpoint=checkpoint)
                ensure(files(trial, checkpoint) == entries, "Trial byte mismatch")
                validate_snapshot(trial, name)
                boundary("verified")
                fresh = plan_storage(root, pinned=name, idle=idle)
                now = next((r for r in fresh["archives"] if r["archive_id"] == name), {})
                ensure(not fresh["deferred"] and now and not now["blockers"]
                       and now["source_sha256"] == selected["source_sha256"]
                       and now["evidence"] == selected["evidence"], "Archive eligibility changed")
                with project_lock(paths):
                    checkpoint()
                    ensure(not target.exists(), "Concurrent publication")
                    os.rename(dest, target)
                    sync_dir(target.parent)
                boundary("published")
                return dict(status="packed", archive_id=name, retained=True,
                            source_bytes=sum(m["size"] for m in entries), zip_bytes=catalog["bytes"])
