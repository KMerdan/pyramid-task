"""One private shard per project instance. Never enumerate other projects."""
from __future__ import annotations

from contextlib import contextmanager
import os
from pathlib import Path
import stat
import sys
import time

import pyramid_identity as identity
import pyramid_identity_io as source
import pyramid_inventory as inventory
from pyramid_errors import PyramidError
from pyramid_files import _file_sha256, fcntl, load_json, project_paths
from pyramid_local import durable, fingerprint, read_local
from pyramid_storage import event_chain_validation_errors

WARNING = "Pyramid: inventory coverage degraded. The project commit succeeded."


def directory(root=None, *, create=True):
    override = os.environ.get("PYRAMID_INVENTORY_DIR")
    state = os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state"
    folder = Path(override or Path(state) / "pyramid-task/inventory-v1").expanduser()
    if not folder.is_absolute() or folder.is_symlink() or (root and folder.is_relative_to(root)):
        raise PyramidError("Require an absolute private inventory directory")
    folder = folder.resolve()
    if (root and folder.is_relative_to(root)) or ".pyramid" in folder.parts:
        raise PyramidError("Keep the inventory outside the project")
    if create:
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    return private_folder(folder)


def private_folder(folder):
    info = folder.lstat()
    if (not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid()
            or stat.S_IMODE(info.st_mode) != 0o700):
        raise PyramidError("Inventory directory must be private and writable")
    return folder


@contextmanager
def locked_source(root):
    """Serialize the reread and atomic publication with V3 writers, including old CLIs.

    Never create missing roots or locks. A busy source can be reconciled later.
    """
    meta = root / ".pyramid"
    lock = meta / "lock"
    if fcntl is None or meta.is_symlink() or not stat.S_ISREG(lock.lstat().st_mode):
        raise PyramidError("No inventory source lock")
    fd = os.open(lock, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        deadline = time.monotonic() + 0.5
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    raise
                time.sleep(0.01)
        if not os.path.samestat(os.fstat(fd), lock.lstat()):
            raise PyramidError("Source lock changed")
        yield
    finally:
        os.close(fd)


def checked_file(path):
    try:
        info = path.lstat()
    except FileNotFoundError:
        return False
    if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_size > 8 << 20
            or info.st_nlink != 1 or stat.S_IMODE(info.st_mode) != 0o600):
        raise PyramidError("Unsafe inventory file")
    return True


def generation_of(path):
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    return info.st_dev, info.st_ino, info.st_ctime_ns, info.st_size


def previous(path):
    if not checked_file(path):
        return None, False
    try:
        value = read_local(path)
        if (value.get("schema") != inventory.SCHEMA
                and str(value.get("schema")).startswith("pyramid-inventory-record-v")):
            raise ValueError("Unsupported inventory version")
        return inventory.check(value), False
    except (PyramidError, KeyError, TypeError, UnicodeError, RecursionError):
        # Damage is recoverable only from a new verified live read.
        return None, True


def continuity(prior, seen, evidence, paths, plan):
    """Prove the prior event directly on ordinary updates, without walking archives."""
    old = prior["revision"]["event"]
    event_path = paths["events"] / (old["id"] + ".json")
    if event_path.is_file() and not event_path.is_symlink() and _file_sha256(event_path) == old["sha256"]:
        evidence["events"] = [old]
    else:
        # A switch can move the previous event to a chronicle or an online archive.
        evidence["events"] = source.references(paths, plan, [], prior)
    result = identity.decide(prior, (seen, evidence), decided_at=seen["observed_at"])
    if result["relation"] != "continuous":
        raise PyramidError("Unconfirmed inventory continuity")


def key(observation):
    return fingerprint([observation["root"], observation["identities"]["project"]["metadata"]])


@contextmanager
def publishing(folder):
    """Serialize local decisions with the atomic replace, never wait on a project here."""
    if fcntl is None:
        raise PyramidError("Private inventory writes require locking")
    fd = os.open(folder, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        deadline = time.monotonic() + 0.5
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    raise
                time.sleep(0.01)
        if not os.path.samestat(os.fstat(fd), folder.lstat()):
            raise PyramidError("Private inventory changed")
        yield
    finally:
        os.close(fd)


def publish(path, value, previous):
    """Update reminder scope together with an atomic publication or verified move."""
    value = inventory.carry_workspace(value, previous)
    if value["observation"]["identities"]["repository"]:
        from pyramid_intent_warnings import preparing
        with preparing(path.parent, value["observation"], previous and previous["observation"]):
            durable(path, value)
    else:
        durable(path, value)


def refresh(project, *, event_id=None, discovered_guard=None):
    """Reconcile one named source. Return 'repaired' for damaged local coverage."""
    paths = project_paths(project)
    root, meta = paths["root"], paths["meta"]
    with locked_source(root):
        # A pending reselection must be finished by a normal command. Its
        # recovering reader would otherwise try to take this same lock again.
        try:
            paths["reselection"].lstat()
        except FileNotFoundError:
            pass
        else:
            raise PyramidError("Unfinished model reselection")
        before = source.stamp(root)
        seen, evidence = source.observe(root)
        identity.check_prior(seen)
        if seen["path"] != str(root) or event_chain_validation_errors(paths):
            raise PyramidError("Unverified inventory source")
        # Native directories survive moves and intent switches. The shard key is
        # just a lookup hint. Continuity still requires the shared identity rules.
        if discovered_guard and seen["guard"] != discovered_guard:
            raise PyramidError("Discovery observation changed")
        path = directory(root) / (key(seen) + ".json")
        generation = generation_of(path)
        record, damaged = previous(path)
        prior = record and record["observation"]
        plan = load_json(paths["plan"])
        if prior:
            if discovered_guard and prior["path"] != seen["path"]:
                raise PyramidError("Review the move with intents relink")
            continuity(prior, seen, evidence, paths, plan)
        revision = seen["revision"]
        if event_id and (revision["event"] or {}).get("id") != event_id:
            # A delayed caller must not publish an obsolete event or a replacement root.
            if prior and prior["guard"] == seen["guard"]:
                return "current"
            raise PyramidError("Superseded inventory refresh")
        # observe validated these files under this same lock, including ledger integrity.
        entries = load_json(meta / "history/head.json")["entries"] if revision["ledger"] else []
        value = inventory.record(seen, plan, load_json(paths["state"]), entries)
        with publishing(path.parent):
            if generation != generation_of(path) or before != source.stamp(root):
                raise PyramidError("Source changed during inventory refresh")
            publish(path, value, record)
        return "repaired" if damaged else "updated"


def after_commit(root, data):
    """Only outer command events publish. Ignore no-ops such as stale-handoff."""
    event = (data.get("reset") or data.get("created") or data).get("event")
    if not event:
        return
    try:
        if refresh(root, event_id=event["id"]) != "repaired":
            return
    except (Exception, KeyboardInterrupt):
        # A disposable index (including corrupt, unavailable or newer formats)
        # must never change the canonical command's result or expose private data.
        pass
    try:
        print(WARNING, file=sys.stderr)
    except (OSError, ValueError):
        pass
