"""Read-only identity observations of explicitly named roots.

Reads the given root and its Git administrative files. A comparison also reads
the candidates and the prior's own path. Creates, locks and stores nothing.
"""
from __future__ import annotations

import os
from pathlib import Path
import stat
import time

import pyramid_identity as contract
from pyramid_errors import PyramidError
from pyramid_files import _file_sha256, load_json, utc_now
from pyramid_history import _canonical_sha256, _event_records, _records, history_paths
from pyramid_local import fingerprint, native, read_local
from pyramid_state import active_claims, context_identity, lifecycle_status
from pyramid_storage import load_project
from pyramid_worktree import checkout

CANONICAL = ("plan.json", "state.json", "project.json", "head.json", "baseline.json",
             "assurance.json", "events", "handoffs", "reports", "dossiers", "history",
             "archives", "local-v1")
FOLDERS = ("events", "handoffs", "archives", "history", "history/records")
COMMITTED = ("plan.json", "state.json", "head.json", "history/head.json", "local-v1/switch.json",
             "model-runs/reselection.pending.json")
ATTEMPTS, PAUSE = 3, 0.05
MAX_PRIOR, MAX_CANDIDATES = 1 << 20, 32


def listing(folder):
    """Map each name to whether it is a link. A refused read raises.

    Since Python 3.14 pathlib answers False when access is denied, which would
    turn an unreadable project into a missing one.
    """
    with os.scandir(folder) as entries:
        return {entry.name: entry.is_symlink() for entry in entries}


def redirected(meta, names):
    """A linked canonical entry would move the trusted boundary somewhere else."""
    if any(names.get(name) for name in (*CANONICAL, "lock")):
        return True
    for name in FOLDERS:
        try:
            if any(listing(meta / name).values()):
                return True
        except (FileNotFoundError, NotADirectoryError):
            continue
    return False


def references(paths, plan, events, prior):
    """Committed events still provable here, including closed and archived intents."""
    rows = [(plan["plan_id"], events)]
    rows += [(record["plan_id"], record["journey"].get("event_refs", []))
             for record in _records(paths["meta"]) if record["record_type"] == "intent-chronicle"]
    found = [dict(plan_id=plan_id, **{key: row.get(key) for key in ("graph_version", "id", "sha256")})
             for plan_id, listed in rows for row in listed]
    last = prior["revision"]["event"]
    if last and paths["archives"].is_dir():
        for folder in sorted(paths["archives"].iterdir()):
            path = folder / ".pyramid/events" / (last["id"] + ".json")
            if os.path.realpath(path) == str(path) and path.is_file() and _file_sha256(path) == last["sha256"]:
                found.append(dict(plan_id=None, graph_version=None, id=last["id"], sha256=last["sha256"]))
    return found


def verified(root, prior):
    """Return project facts and comparison evidence from one validated V3 read."""
    paths, plan, state = load_project(root, recover=False)
    head = load_json(paths["head"]) if paths["head"].exists() else None
    history = history_paths(paths["meta"])
    ledger = load_json(history["head"]) if history["head"].exists() else {"entries": []}
    events, entries, chains = _event_records(paths["events"]), ledger["entries"], []
    for entry in entries:
        chains.append(_canonical_sha256({"previous": chains[-1] if chains else None, "entry": entry}))
    anchors = []
    for name, path in (("lock", paths["lock"]),
                       *((("ledger", history["root"] / entries[0]["path"]),) if entries else ())):
        if path.exists():
            anchors.append(dict(file=name, native=native(path), changed_ns=str(os.lstat(path).st_ctime_ns)))
    latest = head["event"]["id"] if head else events[-1]["id"] if events else None
    event = next((row for row in events if row["id"] == latest), None)
    context = context_identity(plan, state)
    claims = {node: [state["nodes"][node].get(key) for key in ("execution", "owner", "active_handoff_id")]
              for node in active_claims(state)}
    facts = dict(
        project=dict(metadata=native(paths["meta"]), anchors=anchors),
        intent=dict(plan_id=plan["plan_id"],
                    genesis={key: events[0][key] for key in ("id", "sha256")} if events else None),
        tasks=[dict(node_id=node, claim=fingerprint(claim)) for node, claim in claims.items()])
    revision = dict(
        context_id=context["id"], plan_revision=context["plan_revision"],
        graph_version=context["graph_version"], lifecycle=lifecycle_status(state),
        event=event and {key: event[key] for key in ("id", "sha256", "type", "at")},
        head_sha256=fingerprint(head) if head else None,
        ledger=dict(origin=entries[0]["sha256"], chain_sha256=ledger["chain_sha256"],
                    entries=len(entries)) if entries else None)
    evidence = dict(chains=chains, events=references(paths, plan, events, prior) if prior else [])
    return facts, revision, evidence


def project(root, prior):
    """Return status, reason, facts, revision and evidence for one existing root."""
    meta = root / ".pyramid"
    try:
        if stat.S_ISLNK(os.lstat(meta).st_mode):
            return "unverified", "metadata-redirected", None
        names = listing(meta)
        if redirected(meta, names):
            return "unverified", "metadata-redirected", None
        # A bare lock is what a history query on a missing project leaves behind.
        if not any(name in names for name in CANONICAL):
            return "no-project", "project-missing", None
        if "local-v1" in names and "switch.json" in listing(meta / "local-v1"):
            return "unverified", "storage-pending", None
        result = verified(root, prior)
        return "verified", None if result[1]["ledger"] else "history-missing", result
    except (FileNotFoundError, NotADirectoryError):
        if not os.path.lexists(meta):
            return "no-project", "project-missing", None
        return "unverified", "project-invalid", None
    except OSError:
        return "unreachable", "unreadable", None
    except (AttributeError, KeyError, RuntimeError, TypeError, ValueError):
        return "unverified", "project-invalid", None


def snapshot(root):
    """An online archive or a storage stage holds valid V3 data but is never live."""
    return (root.parts[-3:-1] == (".pyramid", "archives")
            or root.parts[-5:-2] == (".pyramid", "local-v1", "staging"))


def nearest_device(root):
    """Device that still answers for this path. None means it cannot be known."""
    for folder in (root, *root.parents):
        try:
            return str(os.lstat(folder).st_dev)
        except (FileNotFoundError, NotADirectoryError):
            continue
        except OSError:
            break
    return None


def read(root, prior):
    status, reason, result, found, git = "absent", "root-missing", None, None, (None, None)
    notes = ["snapshot"] if snapshot(root) else []
    try:
        if stat.S_ISDIR(os.lstat(root).st_mode):
            found, git = native(root), checkout(root)
            status, reason, result = project(root, prior)
            if git[1] is None:
                notes.append("git-unreadable")
            elif not git[1]["registered"]:
                notes.append("worktree-unregistered")
    except (FileNotFoundError, NotADirectoryError):
        found, git = None, (None, None)
    except OSError:
        status, reason, found, git = "unreachable", "unreadable", None, (None, None)
    facts, revision, evidence = result or (dict(project=None, intent=None, tasks=[]), None,
                                           dict(chains=[], events=[]))
    return dict(root=found, role="snapshot" if "snapshot" in notes else "live", status=status,
                reasons=([reason] if reason else []) + notes, revision=revision,
                identities=dict(repository=git[0], checkout=git[1], **facts)), dict(
                    evidence, device=nearest_device(root))


def stamp(root):
    """Everything a commit, model change, storage switch or move replaces during one read."""
    marks, meta = [], root / ".pyramid"
    for path in (root, meta, *(meta / name for name in COMMITTED)):
        try:
            info = os.lstat(path)
        except OSError as error:
            marks.append(error.errno)
            continue
        marks.append((info.st_dev, info.st_ino) if stat.S_ISDIR(info.st_mode) else
                     (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns))
    return marks


def observe(place, prior=None):
    """Return one closed observation and the evidence that compares it with a prior."""
    root = Path(os.path.realpath(os.path.expanduser(place)))
    for attempt in range(ATTEMPTS):
        time.sleep(PAUSE * attempt)
        before = stamp(root)
        facts, evidence = read(root, prior)
        settled = before == stamp(root)
        # A writer between its event and its head, or in a model change, looks invalid for a moment.
        if settled and "project-invalid" not in facts["reasons"]:
            break
    if not settled:
        notes = [item for item in facts["reasons"] if item in contract.NOTES and item != "history-missing"]
        facts.update(status="unverified", reasons=["changed-while-reading", *notes], revision=None)
        facts["identities"].update(project=None, intent=None, tasks=[])
    return contract.seal(dict(facts, observed_at=utc_now(), path=str(root))), evidence


def compare(prior, target, candidates=()):
    """Judge the target against a saved observation and the prior's own path."""
    contract.check_prior(prior)
    seen = {}

    def place(path):
        key = os.path.realpath(os.path.expanduser(path))
        if key not in seen:
            seen[key] = observe(key, prior)
        return seen[key]

    return contract.decide(prior, place(target), [place(item) for item in candidates],
                           place(prior["path"]), decided_at=utc_now())


def confirm(target, guard):
    """Require the exact observed identity and revision. Safe inside the project lock."""
    seen = observe(target)[0]
    if not guard or seen["guard"] != guard:
        raise PyramidError("Stale or unverified identity. Observe the project again")
    return seen


def inspect_identity(target, prior=None, candidates=(), expected=None):
    contract.require(prior is None or expected is None,
                     "--expected-identity cannot be combined with --prior")
    contract.require(prior is not None or not candidates, "--candidate requires --prior")
    contract.require(len(candidates) <= MAX_CANDIDATES, f"Use at most {MAX_CANDIDATES} candidates")
    if expected is not None:
        return confirm(target, expected)
    if prior is None:
        return observe(target)[0]
    try:
        saved = read_local(Path(prior).expanduser(), MAX_PRIOR)
    except (OSError, RuntimeError, ValueError) as error:
        raise PyramidError("Could not read the prior identity observation") from error
    return compare(saved, target, candidates)
