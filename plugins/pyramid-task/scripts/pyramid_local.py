"""Local control data, separate from V3 files, snapshots and model inputs."""
from __future__ import annotations

import errno
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile

from pyramid_errors import PyramidError
from pyramid_files import fcntl, load_json


def fingerprint(value):
    raw = json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(raw.encode()).hexdigest()


def instance(root):
    binding = root.stat()
    return fingerprint([str(root), binding.st_dev, binding.st_ino])


def native(path):
    """Location-free file identity. A rename keeps it and a copy does not."""
    info = os.lstat(path)
    return f"{info.st_dev}:{info.st_ino}"


def check_local(paths, *names):
    """Never create a local file where it is tracked or could be picked up by Git."""
    root = paths["root"]
    for name in (".pyramid", ".pyramid/local-v1", *names):
        if (root / name).is_symlink():
            raise PyramidError("Local control data cannot use symbolic links")
    if not any((parent / ".git").exists() for parent in (root, *root.parents)):
        return
    for name in names:
        try:
            tracked = subprocess.run(["git", "ls-files", "-z", "--", name],
                                     cwd=root, capture_output=True, timeout=5, check=True)
            candidate = name + "/" if name == ".pyramid/local-v1" else name
            ignored = subprocess.run(["git", "check-ignore", "-q", "--", candidate],
                                     cwd=root, capture_output=True, timeout=5)
        except (OSError, subprocess.SubprocessError) as exc:
            raise PyramidError("Could not verify local Git exclusions") from exc
        if tracked.stdout or ignored.returncode:
            raise PyramidError("Require untracked Git-ignored local data: " + name)


def sync_dir(path):
    fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def sync_if_supported(path):
    """Some network and shared folders cannot be synced. The files in them still are."""
    try:
        sync_dir(path)
    except OSError as exc:
        if exc.errno not in (errno.EINVAL, errno.EBADF, errno.ENOTSUP, errno.EOPNOTSUPP):
            raise


def durable(path: Path, data, *, sync=sync_dir):
    if fcntl is None:
        raise PyramidError("Local writes require filesystem locking")
    if not path.parent.exists():
        path.parent.mkdir(mode=0o700, exist_ok=True)
        sync(path.parent.parent)
    fd, name = tempfile.mkstemp(dir=(path.parent / "local-v1" if path.name == "resource-claims.json" else path.parent),
                                prefix=".local-write-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(data, stream, separators=(",", ":"), allow_nan=False)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(name, path)
        sync(path.parent)
    finally:
        Path(name).unlink(missing_ok=True)


def read_local(path, maximum=8 << 20):
    if path.is_symlink() or not path.is_file() or path.stat().st_size > maximum:
        raise PyramidError("Missing or unsupported local record")
    return load_json(path)
