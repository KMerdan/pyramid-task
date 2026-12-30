"""Explicit, bounded reads of the private inventory and named V3 projects."""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from itertools import islice
import os
from pathlib import Path
import stat
import subprocess
import sys

import pyramid_identity as identity
import pyramid_identity_io as source
import pyramid_inventory as inventory
import pyramid_inventory_io as store
from pyramid_errors import PyramidError
from pyramid_files import load_json, project_paths, present
from pyramid_local import native, fingerprint, read_local
from pyramid_project_queries import inspect_lifecycle
from pyramid_storage import event_chain_validation_errors
from pyramid_worktree import checkout, enclosing, git

ERRORS = (OSError, ValueError, RuntimeError, KeyError, AttributeError, TypeError, subprocess.SubprocessError)
MAX_RECORDS = 20000
MAX_BYTES = 96 << 20
TASK_FIELDS = {"id", "execution", "verification", "owner", "lease_expires_at", "active_handoff_id",
               "paused_by", "pause_mode", "last_handoff_id", "last_paused_by"}
MAX_LINKED = 64
SKIP = {".git", ".hg", ".svn", ".pyramid", "node_modules", ".venv", "__pycache__"}
EXAMPLES = {"example", "examples", "fixture", "fixtures", "sample", "samples", "testdata"}
BACKUPS = {"backup", "backups", "snapshot", "snapshots", "archive", "archives", "staging"}


@dataclass
class Coverage:
    scope: str
    paths: int = 0
    indexed: int = 0
    excluded: Counter = field(default_factory=Counter)
    gaps: Counter = field(default_factory=Counter)

    def report(self):
        return dict(scope=self.scope, paths=self.paths, indexed=self.indexed,
                    complete=not self.gaps, gaps=dict(self.gaps), excluded=dict(self.excluded))


def classify(root):
    parts = {name.casefold() for name in root.parts}
    if parts & EXAMPLES:
        return "example"
    if parts & BACKUPS or root.name.casefold().endswith((".bak", ".backup", "-backup", "_backup")):
        return "backup"
    return "project"


def direct(root):
    """Refuse a redirected spelling before reading a candidate or a cached path."""
    if not root.is_absolute() or ".." in root.parts or ".pyramid" in root.parts:
        return False
    for parent in (*reversed(root.parents), root):
        try:
            if stat.S_ISLNK(parent.lstat().st_mode):
                return False
        except FileNotFoundError:
            break
    return True


def selected_path(value):
    root = Path(os.path.abspath(os.path.expanduser(value)))
    # macOS resolves /var and /tmp into /private. Do not dereference a
    # user-supplied path component to discover a project outside the selection.
    if sys.platform == "darwin" and root.parts[1:2] in (("var",), ("tmp",)):
        root = Path("/private", *root.parts[1:])
    if not direct(root):
        raise PyramidError("Select a directory outside snapshots and redirects")
    return root


def load_shard(path):
    if not store.checked_file(path):
        raise PyramidError("Missing inventory record")
    record = inventory.check(read_local(path))
    saved = record["observation"]
    if (store.key(saved) + ".json" != path.name or not Path(saved["path"]).is_absolute()
            or not isinstance(record["unfinished"], list) or not isinstance(record["history"], list)):
        raise PyramidError("Unusable inventory record")
    for row in record["unfinished"]:
        if (set(row) != TASK_FIELDS or not all(row[k] is None or isinstance(row[k], str) for k in row)
                or not row["id"] or row["execution"] not in ("planned", "working", "paused", "implemented",
                                                              "needs-rework")
                or row["verification"] not in ("unverified", "pending", "failed")):
            raise PyramidError("Invalid cached task")
    for ref in record["history"]:
        identity.text(ref["plan_id"])
        identity.text(ref["record_type"])
    identity.text(record["title"])
    identity.text(record["last_activity"])
    identity.text(record["validated_at"])
    inventory.reference(record["archive_id"])
    return record


def known(coverage):
    """Only explicit cross-project commands may enumerate the store."""
    values = {}
    try:
        folder = store.directory(create=False)
        with os.scandir(folder) as files:
            names = list(islice((p.name for p in files if p.name.endswith(".json")), MAX_RECORDS + 1))
        if len(names) > MAX_RECORDS:
            coverage.gaps["index-limit"] += 1
        remaining = MAX_BYTES
        for name in sorted(names[:MAX_RECORDS]):
            try:
                remaining -= (folder / name).lstat().st_size
                if remaining < 0:
                    coverage.gaps["index-size"] += 1
                    break
                values[name[:-5]] = load_shard(folder / name)
            except ERRORS:
                coverage.gaps["damaged-record"] += 1
    except FileNotFoundError:
        if coverage.scope == "known":
            coverage.gaps["index-absent"] += 1
    except ERRORS:
        coverage.gaps["index-unavailable"] += 1
    coverage.indexed = len(values)
    return values


def linked(root, coverage):
    """Explicitly authorized siblings only. Never follow an unconfirmed Git pointer."""
    repository, tree = checkout(root)
    if not repository or not tree["registered"]:
        coverage.gaps["git-unavailable"] += 1
        return
    selected = enclosing(root)
    relative = root.relative_to(selected)
    entries = git(root, "worktree", "list", "--porcelain", "-z").split("\0")
    roots = [Path(item[len("worktree "):]) for item in entries if item.startswith("worktree ")]
    if len(roots) > MAX_LINKED:
        coverage.gaps["linked-limit"] += 1
    for path in sorted(roots)[:MAX_LINKED]:
        if path == selected:
            continue
        if direct(path):
            other, candidate = checkout(path)
            if other == repository and candidate["registered"]:
                if candidate["native"] == tree["native"]:
                    continue
                component = path / relative
                if not direct(component):
                    coverage.excluded["linked-redirect"] += 1
                elif present(component):
                    yield component
                else:
                    coverage.excluded["component-absent"] += 1
                continue
        coverage.gaps["unverified-worktree"] += 1


def walk(roots, coverage, *, limit, include_linked):
    """Bound directory entries and depth, including exclusions. No recursive glob."""
    pending = []
    for name in roots:
        try:
            root = selected_path(name)
            pending.append((root, 0))
            if include_linked and direct(root):
                pending.extend((p, 0) for p in linked(root, coverage))
        except ERRORS:
            coverage.gaps["unreadable-root"] += 1
    visited = set()
    while pending:
        root, depth = pending.pop()
        if root in visited:
            continue
        visited.add(root)
        try:
            if not direct(root):
                coverage.excluded["redirect-or-snapshot"] += 1
                continue
            if coverage.paths >= limit:
                coverage.gaps["scan-limit"] += 1
                break
            coverage.paths += 1
            if present(root / ".pyramid"):
                yield root
            with os.scandir(root) as stream:
                for entry in stream:
                    if coverage.paths >= limit:
                        coverage.gaps["scan-limit"] += 1
                        return
                    coverage.paths += 1
                    if entry.name in SKIP:
                        coverage.excluded[entry.name] += 1
                    elif entry.is_symlink():
                        coverage.excluded["symlink"] += 1
                    elif entry.is_dir(follow_symlinks=False):
                        if depth >= 64:
                            coverage.gaps["depth-limit"] += 1
                        else:
                            pending.append((root / entry.name, depth + 1))
        except ERRORS:
            coverage.gaps["unreadable-root"] += 1


def current(root, prior=None):
    """Read one coherent commit without acquiring, repairing or creating project files."""
    if not direct(root):
        raise PyramidError("Redirected project location")
    meta = root / ".pyramid"
    if present(meta):
        if (meta.is_symlink() or (meta / "model-runs").is_symlink()
                or source.redirected(meta, source.listing(meta))):
            raise PyramidError("Redirected project metadata")
    before = source.stamp(root)
    seen, evidence = source.observe(root, prior)
    if seen["path"] != str(root):
        raise PyramidError("Redirected project location")
    if prior:
        decision = identity.decide(prior, (seen, evidence), last_known=(seen, evidence),
                                   decided_at=seen["observed_at"])
        if decision["relation"] != "continuous":
            return None, decision["last_known"]["status"], decision["reasons"]
    identity.check_prior(seen)
    paths = project_paths(root)
    if event_chain_validation_errors(paths):
        raise PyramidError("Invalid project event chain")
    revision = seen["revision"]
    plan, state = load_json(paths["plan"]), load_json(paths["state"])
    entries = load_json(root / ".pyramid/history/head.json")["entries"] if revision["ledger"] else []
    value = inventory.record(seen, plan, state, entries)
    closure_ready = False
    if revision["lifecycle"] == "active" and not value["unfinished"]:
        closure_ready = inspect_lifecycle(root, read_project=lambda _: (paths, plan, state))["closure_ready"]
    if before != source.stamp(root):
        raise PyramidError("Project changed during inspection")
    return dict(value=value, paths=paths, plan=plan, closure_ready=closure_ready, stamp=before), "verified", []


def candidate(root, saved):
    """Check just this location. Never open a prior's old path from a discovery read."""
    key = fingerprint([native(root), native(root / ".pyramid")])
    prior = saved.get(key, {}).get("observation")
    item, status, _ = current(root, prior)
    if not item:
        return key, None
    if key != store.key(item["value"]["observation"]):
        raise PyramidError("Location changed during discovery")
    moved = bool(prior and prior["path"] != str(root))
    item.update(location="moved" if moved else status, role=classify(root), reasons=[],
                moved_workspace=bool(prior and inventory.moved_workspace(saved[key], root)))
    return key, item


def discover(args, coverage, saved):
    """Compare in-scope candidates with native priors."""
    found = {}
    for root in walk(args.root, coverage, limit=args.scan_limit, include_linked=args.linked):
        try:
            key, item = candidate(root, saved)
            if not item:
                coverage.gaps["unverified-identity"] += 1
                continue
            found[key] = item
        except ERRORS:
            coverage.gaps["unverified-project"] += 1
    return found


def revisit(saved, coverage, *, limit):
    """Read only indexed locations. Keep a last-known row even on validation failure."""
    found = {}
    for key, record in sorted(saved.items()):
        seen = record["observation"]
        root = Path(seen["path"])
        item = None
        if coverage.paths >= limit:
            status, reasons = "uncertain", ["source-limit"]
        else:
            coverage.paths += 1
            try:
                item, status, reasons = current(root, seen)
            except ERRORS:
                status, reasons = "uncertain", ["source-unavailable"]
        if status == "absent" and "root-missing" not in reasons:
            status = "uncertain"  # A missing plan is not a missing worktree.
        if status not in ("verified", "absent", "replaced"):
            coverage.gaps[reasons[0] if reasons else status] += 1
        if item and seen["guard"] != item["value"]["observation"]["guard"]:
            reasons.append("newer-than-index")
        moved = bool(item and seen["identities"]["intent"]["id"] ==
                     item["value"]["observation"]["identities"]["intent"]["id"]
                     and inventory.moved_workspace(record, root))
        found[key] = dict(item or {"value": record}, role=classify(root), location=status, reasons=reasons,
                          moved_workspace=moved)
    return found


def task_rows(item, *, node=None, offset=0, limit=5):
    """Check private availability for visible tasks only. Include no draft fields."""
    from pyramid_recovery_status import describe

    tasks = item["value"]["unfinished"]
    if node is not None:
        tasks = [row for row in tasks if row["id"] == node]
        if not tasks:
            raise PyramidError("No such unfinished task in this intent")
    priority = {"paused": 0, "working": 1, "needs-rework": 2, "implemented": 3, "planned": 4}
    page = sorted(tasks, key=lambda t: (priority[t["execution"]], t["id"]))[offset:offset + limit]
    details = describe(item.get("paths"), item.get("plan"), [
        (t["id"], t["active_handoff_id"], t["paused_by"], t["execution"]) for t in page],
        moved=item.get("moved_workspace", item["location"] == "moved"))
    result = [dict(t, recovery=details[t["id"]]) for t in page]
    if result and "paths" in item and item["stamp"] != source.stamp(item["paths"]["root"]):
        raise PyramidError("Task source changed. Refresh the inventory view")
    return dict(tasks=result, omitted_tasks=len(tasks) - len(result),
                next_task_offset=offset + len(result) if offset + len(result) < len(tasks) else None)
