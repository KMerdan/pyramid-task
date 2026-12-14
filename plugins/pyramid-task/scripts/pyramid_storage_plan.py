"""Bounded storage accounting, cold snapshot eligibility and reader coordination."""
from __future__ import annotations

from contextlib import contextmanager, nullcontext
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess

from pyramid_errors import PyramidError
from pyramid_files import fcntl, load_json, _file_sha256, project_paths, parse_time
from pyramid_history import HistoryError, history_chronicles
from pyramid_graph import availability
from pyramid_stage_runner import pending_nodes
from pyramid_local import fingerprint
from pyramid_project_queries import validate_project
from pyramid_storage import load_project
from pyramid_state import active_claims

LOCAL = ".pyramid/local-v1"
RESERVE = 64 << 20
MAX_FILES = 100000
MAX_BYTES = 32 << 30


def ensure(ok, reason):
    if not ok:
        raise PyramidError(reason)


def archive_id(name):
    ensure(isinstance(name, str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,199}", name),
           "Invalid archive ID")
    return name


@contextmanager
def pin(path, *, exclusive=False, wait=False):
    """Directory lock. An interrupted process releases pins without expiry guesses."""
    ensure(fcntl is not None and not path.is_symlink(), "No safe reader coordination")
    fd = os.open(path, os.O_RDONLY)
    try:
        mode = fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH
        try:
            fcntl.flock(fd, mode if wait else mode | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise PyramidError("pinned") from error
        yield
    finally:
        os.close(fd)


def busy(path):
    try:
        with pin(path, exclusive=True):
            return False
    except (OSError, PyramidError):
        return True


def tracked(root, path):
    if not any((p / ".git").exists() for p in (root, *root.parents)):
        return False
    try:
        result = subprocess.run(["git", "ls-files", "--error-unmatch", "--",
                                 str(path.relative_to(root))], cwd=root,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5)
        return {0: True, 1: False}.get(result.returncode)
    except (OSError, subprocess.SubprocessError):
        return None


def usage_class(rel):
    first = rel.split("/", 1)[0]
    if first in ("archives", "events", "history", "model-runs", "dossiers", "handoffs"):
        return first
    if first == "reports":
        return "proof" if rel.startswith("reports/proof-artifacts/") else first
    if first == "local-v1":
        if rel.startswith("local-v1/packs/"):
            return "packages"
        if rel.startswith("local-v1/staging/"):
            return "staging"
        return "local-control"
    if first == "resource-claims.json":
        return "local-control"
    if first in ("ready.json", "graph.json", "pyramid.html"):
        return "views"
    if first in ("plan.json", "project.json", "head.json", "baseline.json", "assurance.json", "state.json"):
        return "current"
    return "other-protected"


def status(project, limit=10000, prior=None):
    ensure(1 <= limit <= MAX_FILES, "Invalid inventory bound")
    paths = project_paths(project)
    meta = paths["meta"]
    ensure(meta.is_dir() and not meta.is_symlink(), "Missing local project")
    groups, archives, warnings = {}, {}, set()
    stack = [(meta, None), (paths["docs"], "views"), (paths["root"] / "evidence", "external-evidence")]
    seen = 0
    while stack and seen < limit:
        parent, forced = stack.pop()
        if parent.resolve() != parent:
            warnings.add("symlink")
            continue
        if not parent.exists():
            continue
        with os.scandir(parent) as entries:
            for entry in entries:
                if seen >= limit:
                    warnings.add("truncated")
                    break
                seen += 1
                child = Path(entry.path)
                if entry.is_symlink():
                    warnings.add("symlink")
                    continue
                if entry.is_dir(follow_symlinks=False):
                    stack.append((child, forced))
                    if parent == paths["archives"]:
                        manifest = child / "manifest.json"
                        archives[child.name] = "manifest-present" if (
                            manifest.is_file() and not manifest.is_symlink()) else "incomplete"
                    continue
                if not entry.is_file(follow_symlinks=False):
                    warnings.add("special-file")
                    continue
                info = entry.stat(follow_symlinks=False)
                group = forced or usage_class(child.relative_to(meta).as_posix())
                total = groups.setdefault(group, dict(files=0, logical=0, allocated=0))
                total["files"] += 1
                total["logical"] += info.st_size
                if hasattr(info, "st_blocks"):
                    total["allocated"] += info.st_blocks * 512
                else:
                    total["allocated"] = None
    if stack:
        warnings.add("truncated")
    ensure(prior is None or prior >= 0, "Invalid prior size")
    delta = None if prior is None or warnings else groups.get("events", {}).get("logical", 0) - prior
    return dict(schema="pyramid-storage-status-v1", event_delta=delta, groups=groups, inspected=seen, warnings=sorted(warnings),
                archives=archives, git_tracked=tracked(paths["root"], meta),
                protected=["current", "events", "history", "proof", "handoffs", "model-runs"],
                growth="Compare event bytes across samples. Active events stay online.")


def files(source, checkpoint=lambda: None):
    """Manifest of a sealed V3 source. Reject links before accessing their targets."""
    result, total = [], 0
    ensure(source.is_dir() and not source.is_symlink(), "Invalid archive source")
    for directory, dirs, names in os.walk(source, onerror=raise_walk):
        dirs.sort()
        for name in sorted(dirs + names):
            checkpoint()
            path = Path(directory) / name
            # os.walk yields descendants of source. Slice the common prefix once
            # instead of constructing the full parent chain for every member.
            rel = "/".join(path.parts[len(source.parts):])
            info = path.lstat()
            is_dir = stat.S_ISDIR(info.st_mode)
            ensure(is_dir or stat.S_ISREG(info.st_mode), "Unsafe snapshot entry")
            ensure(not rel.startswith((".pyramid/local-v1", ".pyramid/resource-claims.json",
                                       ".pyramid/archives/")), "Local or nested snapshot data")
            size = 0 if is_dir else info.st_size
            total += size
            ensure(len(result) < MAX_FILES and total <= MAX_BYTES, "Snapshot exceeds limits")
            result.append(dict(path=rel, directory=is_dir, mode=info.st_mode & 0o777, size=size,
                               sha256=None if is_dir else _file_sha256(path)))
    return result


def raise_walk(error):
    raise error


def space(base, entries, *, rollback=0):
    size = sum(x["size"] for x in entries)
    # Include filesystem rounding, both ZIP headers, manifest and a full trial tree.
    overhead = sum(16384 + 8 * len(x["path"].encode()) for x in entries)
    needed = 2 * size + size // 50 + overhead + rollback + RESERVE
    free = shutil.disk_usage(base).free
    return dict(device=base.stat().st_dev, required=needed, free=free, reserve=RESERVE,
                shortfall=max(0, needed - free))


def validate_snapshot(source, name):
    meta = source / ".pyramid"
    m = load_json(source / "manifest.json")
    check = validate_project(source)
    state = load_json(meta / "state.json")
    lifecycle = state["lifecycle"]
    ensure(check["valid"] and check["project_format_version"] == 3
           and m["schema"] == "pyramid-archive-v1"
           and lifecycle["status"] == "archived"
           and lifecycle["archive_id"] == m["archive_id"] == name
           and lifecycle["archived_at"] == m["archived_at"]
           and lifecycle["archived_from_status"] == m["previous_status"]
           and parse_time(m["archived_at"]) is not None
           and all(m[k] == check[k] for k in ("plan_id", "graph_version", "revision"))
           and m["plan_sha256"] == _file_sha256(meta / "plan.json")
           and m["state_sha256"] == _file_sha256(meta / "state.json"), "Invalid archive")
    chronicles = history_chronicles(meta)
    if m["previous_status"] == "completed":
        ensure(any(c["chronicle_id"] == m["chronicle_id"] and c["outcome"] == "completed"
                   and c["plan_id"] == m["plan_id"] for c in chronicles), "Unverified completion")
    return m, state


def evidence(root, source, state):
    """Check known local evidence without sweeping the workspace or copying inputs."""
    refs = {}
    missing = set()

    def visit(value):
        if isinstance(value, dict):
            for key, obj in value.items():
                if key in ("reference", "completion_report", "change_dossier") and isinstance(obj, str):
                    refs.setdefault(obj, None)
                elif key == "evidence" and isinstance(obj, list):
                    for ref in obj:
                        if isinstance(ref, str):
                            refs.setdefault(ref, None)
                elif key == "path" and isinstance(obj, str) and "sha256" in value:
                    refs[obj] = value["sha256"]
                visit(obj)
        elif isinstance(value, list):
            for obj in value:
                visit(obj)

    visit(state)
    receipts = []
    for event in sorted((source / ".pyramid/events").glob("*.json")):
        payload = load_json(event).get("payload", {})
        if not isinstance(payload, dict):
            continue
        if "model_run" in payload:
            run = payload["model_run"]
            if not isinstance(run, dict) or run.get("schema") != "pyramid-model-run-v1":
                missing.add(fingerprint(event.name))
            else:
                receipts.append(fingerprint(run))
        for key in ("result", "audit"):
            visit(payload.get(key))
    external = {}
    for name, expected in refs.items():
        rel = Path(name)
        # Unresolved prose, remote paths and escaping names block offload.
        if rel.is_absolute() or ".." in rel.parts or not rel.parts or rel.parts[0] == ".git":
            missing.add(fingerprint(name))
            continue
        local = rel.parts[0] == ".pyramid"
        base = source if local else root
        target = base / rel
        if (not target.is_file() or target.resolve() != target
                or target.stat().st_size > 64 << 20):
            missing.add(fingerprint(name))
            continue
        actual = _file_sha256(target)
        if expected is not None and expected != actual:
            missing.add(fingerprint(name))
        if not local:
            external[fingerprint(name)] = actual
    return dict(external=len(external), digest=fingerprint(external), missing=len(missing),
                embedded_receipts=len(receipts), receipts_sha256=fingerprint(receipts))


def foreground(plan, state):
    if active_claims(state):
        return "active-or-paused"
    if pending_nodes(plan, state, None):
        return "pending-check"
    if state["lifecycle"]["status"] == "active" and any(
            availability(plan, state, n) in ("ready", "needs-rework") for n in plan["nodes"]):
        return "dispatchable"
    return None


def describe(root, source, active, plan_id, pinned=None):
    name = source.name
    row = dict(archive_id=name, archived_at="", blockers=[])
    blocked = row["blockers"]
    try:
        archive_id(name)
        ensure(not source.is_symlink() and source.is_dir(), "unsafe")
        if name != pinned and busy(source):
            blocked.append("pinned")
        with (nullcontext() if name == pinned else pin(source)):
            entries = files(source)
            m, state = validate_snapshot(source, name)
            details = evidence(root, source, state)
        row.update(archived_at=m["archived_at"], plan_id=m["plan_id"], chronicle_id=m.get("chronicle_id"),
                   manifest_sha256=_file_sha256(source / "manifest.json"),
                   source_sha256=fingerprint(entries), evidence=details,
                   space=space(root / ".pyramid", entries))
        if m["previous_status"] != "completed":
            blocked.append("not-completed")
        if m["plan_id"] == plan_id or name in active:
            blocked.append("current")
        if details["missing"]:
            blocked.append("missing-evidence")
        if row["space"]["shortfall"]:
            blocked.append("low-space")
        tracking = tracked(root, source)
        if tracking is not False:
            blocked.append("git-tracked" if tracking else "git-unknown")
        if source.stat().st_dev != (root / ".pyramid").stat().st_dev:
            blocked.append("different-volume")
    except (OSError, ValueError, KeyError, TypeError, AttributeError, HistoryError, PyramidError):
        blocked.append("incomplete-or-invalid")
    return row


def plan_storage(project, *, idle=False, pinned=None):
    paths, plan, state = load_project(project)
    root, archives = paths["root"], paths["archives"]
    ensure(not paths["meta"].is_symlink() and not archives.is_symlink(), "Unsafe archive root")
    active = state["lifecycle"]
    protected = {active.get("archive_id"), active.get("restored_from")}
    rows = []
    eligible_history = {(c["plan_id"], c["chronicle_id"]) for c in history_chronicles(paths["meta"])
                        if c["outcome"] == "completed"}
    from pyramid_resources import PUBLIC, REGISTRY, command
    holds, uncertain = set(), False
    if (root / PUBLIC).exists() or (root / REGISTRY).exists():
        try:
            result = command(root, "inspect")
            uncertain = result["status"] != "current"
            if not uncertain:
                holds = {r["intent"] for r in result["claims"]["resources"]
                         if r["claim"] != "released" or r["operation"] != "active"}
        except (PyramidError, OSError):
            uncertain = True
    if archives.is_dir():
        for child in archives.iterdir():
            ensure(len(rows) < 4096, "Archive inventory limit reached")
            row = describe(root, child, protected, plan["plan_id"], pinned)
            if (root / LOCAL / "packs" / child.name).exists():
                row["blockers"].append("package-present")
            if uncertain or row.get("plan_id") in holds:
                row["blockers"].append("resource-hold-or-unknown")
            if row.get("chronicle_id") and (row["plan_id"], row["chronicle_id"]) not in eligible_history:
                row["blockers"].append("unconfirmed-history")
            rows.append(row)
    rows.sort(key=lambda r: (r["archived_at"], r["archive_id"]))
    # An incomplete newer archive cannot displace the last complete rollback.
    for row in reversed(rows):
        if row.get("plan_id") != plan["plan_id"] and row.get("plan_id") and not (
                {"incomplete-or-invalid", "not-completed", "missing-evidence"} & set(row["blockers"])):
            row["blockers"].append("recent-rollback")
            break
    for row in rows:
        name = row["archive_id"]
        if name and any((".pyramid/archives/" + name + "/") in str(data) for data in (plan, state)):
            row["blockers"].append("referenced")
    defer = foreground(plan, state) if idle else None
    if busy(root) or (not pinned and busy(paths["meta"])):
        defer = "busy"
    if (paths["history"] / "transaction.json").exists() or (root / LOCAL / "switch.json").exists():
        defer = "recovery-required"
    candidate = next((r["archive_id"] for r in rows if not r["blockers"]), None)
    return dict(schema="pyramid-storage-plan-v1", archives=rows, deferred=defer,
                candidate=None if defer else candidate, context_id=state["context_id"])
