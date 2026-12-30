"""Private content-addressed recovery files. Only the per-task head is mutable."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import stat
import tempfile

from pyramid_errors import PyramidError
from pyramid_files import _file_sha256
from pyramid_state import canonical_sha256


def require(ok, message):
    if not ok:
        raise PyramidError(message)


def regular(path):
    require(path.resolve() == path and path.is_file(), f"Missing or redirected recovery file: {path}")
    return path


def checkpoint_base():
    home = Path.home() / ".local/state/pyramid-task/checkpoints-v1"
    base = Path(os.environ.get("PYRAMID_CHECKPOINT_DIR", home)).expanduser()
    require(base.is_absolute() and not base.is_symlink(), "Choose an absolute private checkpoint directory")
    return base.resolve()


def _private_directory(directory, create=False, *, parents=False):
    if create:
        directory.mkdir(mode=0o700, parents=parents, exist_ok=True)
    try:
        info = directory.lstat()
    except FileNotFoundError:
        if create:
            raise
        return False
    require(stat.S_ISDIR(info.st_mode) and directory.resolve() == directory, "Unsafe checkpoint directory")
    if os.name == "posix":
        require(info.st_uid == os.getuid() and not (info.st_mode & 0o077),
                "Checkpoint directory must be private to its owner")
    return True


def workspace(paths, plan, create=False, *, legacy=False):
    base = checkpoint_base()
    require(not base.is_relative_to(paths["root"]), "Keep checkpoints outside the project")
    manifest = json.loads(paths["project"].read_bytes())
    # A copy can have the very same manifest and path as a retired checkout.
    # Keep the path in the key so a move does not transfer a draft either.
    facts = [str(paths["root"]), plan["plan_id"], manifest["created_at"]]
    _private_directory(base, create, parents=True)
    # Observers watch this prefix. Only the nested native identity selects a
    # writable slot. A path-only head can never become a current draft.
    prefix = base / canonical_sha256(facts)
    if legacy:
        _private_directory(prefix)
        return prefix
    for key in ("root", "meta", "lock"):
        try:
            info = paths[key].lstat()
        except FileNotFoundError:
            if key != "lock":
                raise
            facts.append(None)
        else:
            facts.append([info.st_dev, info.st_ino])
            if key == "lock":
                facts.append(info.st_ctime_ns)
    identity = canonical_sha256(facts)
    # Earlier native slots retain their history in place. Never move them,
    # merge two lineages or look for a draft in a sibling checkout.
    direct = base / identity
    folder = prefix / identity
    if _private_directory(direct):
        require(not (_private_directory(prefix) and _private_directory(folder)),
                "Found two checkpoint directories for this workspace")
        return direct
    _private_directory(prefix, create)
    _private_directory(folder, create)
    return folder


def object_path(folder, digest):
    require(isinstance(digest, str) and re.fullmatch("[0-9a-f]{64}", digest), "Invalid checkpoint digest")
    return folder / digest


def verified(folder, digest):
    path = regular(object_path(folder, digest))
    require(_file_sha256(path) == digest, "Damaged checkpoint object: " + digest)
    return path


def read(folder, digest):
    data = regular(object_path(folder, digest)).read_bytes()
    require(hashlib.sha256(data).hexdigest() == digest, "Damaged checkpoint record: " + digest)
    return json.loads(data)


def head_path(folder, node):
    return folder / (canonical_sha256(node) + ".head")


def latest(folder, node):
    head = head_path(folder, node)
    if not head.exists() and not head.is_symlink():
        return None
    digest = regular(head).read_text(encoding="ascii")
    object_path(folder, digest)
    return digest


def sync_dir(folder):
    if os.name == "posix":
        fd = os.open(folder, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def _store(folder, chunks, *, head=None):
    fd, name = tempfile.mkstemp(dir=folder, prefix=".saving-")
    try:
        h = hashlib.sha256()
        with os.fdopen(fd, "wb") as stream:
            for chunk in chunks:
                stream.write(chunk)
                h.update(chunk)
            stream.flush()
            os.fsync(stream.fileno())
        digest = h.hexdigest()
        target = head or object_path(folder, digest)
        if head is None and (target.exists() or target.is_symlink()):
            verified(folder, digest)
        else:
            os.replace(name, target)
        return digest
    finally:
        Path(name).unlink(missing_ok=True)


def put(folder, value):
    encoded = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    digest = hashlib.sha256(encoded.encode()).hexdigest()
    if object_path(folder, digest).exists():
        verified(folder, digest)
        return digest
    return _store(folder, [encoded.encode()])


def retain(folder, path):
    """Only copy files explicitly selected on the local CLI, never paths from task data."""
    require(not path.is_symlink() and path.is_file(), "Select an existing, regular evidence file")
    source = path.resolve()
    require(not source.is_relative_to(checkpoint_base()), "Cannot recursively retain recovery storage")
    with regular(source).open("rb") as stream:
        before = os.fstat(stream.fileno())
        require(stat.S_ISREG(before.st_mode), "Expected a regular evidence file")
        if before.st_size <= 65536:
            try:
                value = json.loads(stream.read())
            except (ValueError, UnicodeError):
                value = None
            require(not isinstance(value, dict) or value.get("schema") != "pyramid-consent-v1",
                    "Retain only the decision reference using --consent-file")
            stream.seek(0)
        digest = _store(folder, iter(lambda: stream.read(1024 * 1024), b""))
    after = source.stat()
    require(os.path.samestat(before, after) and (before.st_size, before.st_mtime_ns) ==
            (after.st_size, after.st_mtime_ns), "Evidence changed during capture")
    return str(source), digest


def publish(folder, node, digest):
    # Publish only after every referenced object is durable. A pre-commit interruption
    # leaves unreferenced objects but never a head pointing at an unfinished draft.
    sync_dir(folder)
    _store(folder, [digest.encode("ascii")], head=head_path(folder, node))
    sync_dir(folder)


def availability(paths, plan, node, *, moved=False):
    """Return availability and reason only. Never export draft text or a locator."""
    try:
        folder = workspace(paths, plan)
        digest = latest(folder, node)
        if digest:
            record = read(folder, digest)
            if (record["schema"] == "pyramid-checkpoint-v1" and record["node"] == node
                    and record["workspace"] == folder.name and record["draft"]):
                verified(folder, record["notes"])
                for ref in record["draft"].values():
                    verified(folder, ref)
                if latest(folder, node) == digest:
                    return "available", "current-workspace"
            return "unverified", "invalid-checkpoint"
        if latest(workspace(paths, plan, legacy=True), node):
            return "unverified", "legacy-path-binding"
        if moved:
            return "unavailable", "workspace-moved"
        return "absent", "no-local-head"
    except (OSError, ValueError, TypeError, KeyError, AttributeError, RuntimeError):
        return "unverified", "checkpoint-unreadable"
