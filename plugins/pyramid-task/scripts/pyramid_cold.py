"""Explicit package-only retention, downgrade and cold restore."""
from __future__ import annotations

from contextlib import contextmanager
from pathlib import Path
import shutil

from pyramid_files import project_lock, project_paths, _file_sha256
from pyramid_errors import PyramidError
from pyramid_local import fingerprint, instance
from pyramid_pack_io import contents, metadata, package
from pyramid_packing import prepare
from pyramid_project_queries import list_archives, validate_project
from pyramid_state import active_claims, check_expected_version
from pyramid_storage import load_project
from pyramid_storage_plan import (LOCAL, archive_id, ensure, evidence, files, pin, plan_storage,
                                  space, validate_snapshot)
from pyramid_storage_transaction import (HOT, MARKER, advance, begin, discard, paths_for,
                                         prepare_commit, version)


def catalog(root):
    folder = root / LOCAL / "packs"
    ensure(folder.resolve() == folder, "Indirect package catalog")
    if not folder.is_dir():
        return []
    items = []
    for child in sorted(folder.iterdir()):
        try:
            _, manifest = metadata(root, child.name)
        except (OSError, ValueError, KeyError, TypeError, PyramidError):
            items.append(dict(archive_id=child.name, plan_id=None, status="unavailable",
                              directory_present=(root / ".pyramid/archives" / child.name).exists()))
            continue
        archive = manifest["archive"]
        items.append(dict(archive_id=child.name, plan_id=archive["plan_id"],
                          archived_at=archive["archived_at"],
                          directory_present=(root / ".pyramid/archives" / child.name).exists()))
    return items


def cold_match(root, reference):
    if not (root / LOCAL / "packs").is_dir():
        return None
    entries = list_archives(root) + [r for r in catalog(root) if not r["directory_present"]]
    matches = [r for r in entries if reference in (r["plan_id"], r["archive_id"])]
    ensure(len(matches) <= 1, "Ambiguous archive. Choose an exact archive ID")
    if matches and matches[0].get("directory_present") is False:
        ensure(matches[0].get("status") != "unavailable", "Damaged package metadata")
        return matches[0]["archive_id"]
    return None


def allocation(path):
    total = 0
    for member in path.rglob("*"):
        if member.is_file():
            stat = member.stat()
            ensure(hasattr(stat, "st_blocks") and stat.st_nlink == 1, "Unknown allocation or linked files")
            total += stat.st_blocks * 512
    return total


def review(root, name, backup, *, pinned=False):
    source = root / ".pyramid/archives" / archive_id(name)
    target = package(root, name)
    plan = plan_storage(root, pinned=name if pinned else None)
    row = next((r for r in plan["archives"] if r["archive_id"] == name), None)
    ensure(row and not plan["deferred"], "Missing source, busy or recovery pending")
    blockers = [b for b in row["blockers"] if b != "package-present"]
    ensure(not blockers, "Protected archive: " + ", ".join(blockers))
    manifest = contents(root, name)
    ensure(row["source_sha256"] == manifest["source_sha256"] and row["evidence"] == manifest["evidence"],
           "Changed source or external evidence")
    ensure(backup, "Supply an independent backup of the verified package")
    copy = Path(backup).expanduser().resolve(strict=True)
    ensure(copy.is_dir() and not copy.is_relative_to(root) and not root.is_relative_to(copy)
           and files(copy) == files(target), "Independent backup mismatch")
    ensure(contents(root, name, folder=copy) == manifest, "Unverified backup")
    original, packed, retained = allocation(source), allocation(target), allocation(copy)
    same_device = copy.stat().st_dev == source.stat().st_dev
    net = original - packed - (retained if same_device else 0)
    ensure(net > 0 and original and net * 5 >= original, "Insufficient net savings")
    policy = dict(instance=instance(root), archive_id=name, context_id=plan["context_id"],
                  head=_file_sha256(root / ".pyramid/head.json"), source=row["source_sha256"],
                  package=fingerprint(files(target)), backup=instance(copy), net=net,
                  registry=version(root / LOCAL / "resources.json"))
    return dict(status="preview", archive_id=name, original=original, package_bytes=packed,
                retained_backup=retained, same_volume=same_device, net_allocated=net,
                expected=fingerprint(policy))


@contextmanager
def transaction(root, operation, name):
    ensure(not (root / MARKER).exists(), "Run storage recover first")
    job, new = begin(root, operation, name)
    try:
        yield job, new
    except Exception:
        if job["phase"] == "staging":
            discard(root, job)
        raise
    else:
        ensure(job["phase"] == "verified", "Incomplete transition")
        discard(root, job)


def offload(project, name, backup, *, apply=False, expected=None, exclusive=False):
    root = project_paths(project)["root"]
    if not apply:
        return review(root, name, backup)
    ensure(exclusive and expected, "Confirm exclusive 4.6 access and approve the preview")
    paths = project_paths(root)
    source = paths["archives"] / archive_id(name)
    with pin(paths["meta"], exclusive=True), pin(source, exclusive=True), project_lock(paths):
        prepare(paths)
        # The exclusive source pin also bars concurrent maintenance and evidence readers.
        result = review(root, name, backup, pinned=True)
        ensure(result["expected"] == expected, "Stale offload decision")
        with transaction(root, "offload", name) as (job, _):
            prepare_commit(root, job, ["archive/" + name])
            ensure(job["entries"][0]["old"] == metadata(root, name)[1]["source_sha256"],
                   "Source changed before retirement")
            advance(root, job)
        return {**result, "status": "offloaded"}


def expand(root, name, new):
    target = paths_for(new, "archive/" + name)
    target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    manifest = contents(root, name, destination=target)
    ensure(files(target) == manifest["members"], "Restored bytes differ")
    _, state = validate_snapshot(target, name)
    ensure(evidence(root, target, state) == manifest["evidence"], "External proof changed")
    return target


def materialize(project, name):
    paths = project_paths(project)
    root = paths["root"]
    with pin(root), pin(paths["meta"], exclusive=True, wait=True), project_lock(paths):
        prepare(paths)
        dest = paths["archives"] / archive_id(name)
        if dest.exists():
            ensure(version(dest) == metadata(root, name)[1]["source_sha256"], "Archive already differs")
            return dict(status="already-materialized", archive_id=name)
        with transaction(root, "materialize", name) as (job, new):
            expand(root, name, new)
            prepare_commit(root, job, ["archive/" + name])
            advance(root, job)
        return dict(status="materialized", archive_id=name)


def restore_cold(root, name, actor, reason, expected_version, ports):
    """Run the existing lifecycle in isolation and publish the verified generation."""
    from pyramid_plan_lifecycle import restore_project
    paths = project_paths(root)
    with pin(root), pin(paths["meta"], exclusive=True, wait=True), project_lock(paths):
        prepare(paths)
        _, plan, state = load_project(root)
        check_expected_version(plan, state, expected_version)
        ensure(not active_claims(state), "Resolve active claims before restoring")
        ensure(validate_project(root)["valid"], "Invalid current generation")
        entries = metadata(root, name)[1]["members"]
        prior = {k: version(paths[k]) for k in HOT}
        size = 0
        for key in HOT:
            path = paths[key]
            if path.is_dir():
                # version() already validated the entry types. Space planning needs sizes only.
                size += sum(p.stat().st_size + 16384 for p in path.rglob("*"))
            elif path.exists():
                size += path.stat().st_size + 16384
        ensure(space(root, entries, rollback=3 * size)["shortfall"] == 0, "Insufficient rollback space")
        with transaction(root, "restore", name) as (job, new):
            expand(root, name, new)
            for key in HOT:
                src, dest = paths[key], paths_for(new, key)
                if src.exists():
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    if src.is_dir():
                        shutil.copytree(src, dest)
                    else:
                        shutil.copy2(src, dest)
            result = restore_project(new, name, actor, reason, expected_version,
                                     ports=ports, _origin=root)
            previous = result["previous_archive"]
            ensure(previous and previous != name and validate_project(new)["valid"],
                   "Incomplete staged restore")
            rollback = "archive/" + archive_id(previous)
            validate_snapshot(paths_for(new, rollback), previous)
            keys = list(HOT)
            if not paths_for(root, rollback).exists():
                keys.insert(0, rollback)
            else:
                ensure(state["lifecycle"].get("archive_id") == previous,
                       "Unexpected archive collision")
                validate_snapshot(paths_for(root, rollback), previous)
            prepare_commit(root, job, keys, expected=prior)
            advance(root, job)
        for key in ("graph", "docs", "ready"):
            result[key] = str(paths[key])
        return result
