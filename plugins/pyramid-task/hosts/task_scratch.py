"""Trusted POSIX host adapter for bounded, disposable build side outputs."""
from __future__ import annotations

import hashlib
import os
from pathlib import Path
import stat
import uuid

from pyramid_local import fingerprint, instance
from pyramid_resource_contract import require, token
from pyramid_resources import command, host_teardown


def _key(meta):
    return meta.st_dev, meta.st_ino


class Scratch:
    """Keep this handle private and serialize access until close. Never adopt files."""

    def __init__(self, project, base, task, actor):
        self.project = Path(project).resolve(strict=True)
        base = Path(base)
        require(not base.is_symlink(), "Require a private host directory")
        self.base = base.resolve(strict=True)
        meta = self.base.stat()
        require(stat.S_ISDIR(meta.st_mode) and meta.st_uid == os.geteuid()
                and not meta.st_mode & 0o077 and not self.base.is_relative_to(self.project)
                and not self.project.is_relative_to(self.base), "Require a separate private host root")
        self.actor = actor
        self.rid = "scratch-" + uuid.uuid4().hex
        self.path = self.base / self.rid
        prior = command(self.project, "inspect")
        require(prior["status"] in ("current", "unenrolled"), "Reconcile resources first")
        self.expected = prior["expected"]
        self._request("register", dict(kind="temporary", scope="task", task=task, reason="build",
                                      ownership="created-exclusive", recovery="disposable"))
        self.path.mkdir(mode=0o700)
        self.entries = {}
        self.directory = os.open(self.path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            self.identity = self._binding()
            self._request("hold", dict(identity=self.identity))
        except BaseException:
            self.close()
            raise

    def _request(self, action, values):
        result = command(self.project, action, dict(actor=self.actor, resource_id=self.rid,
                         operation_id=uuid.uuid4().hex, expected=self.expected, values=values))
        self.expected = result["expected"]

    def _binding(self):
        require(self.directory is not None and not self.base.is_symlink()
                and self.base.resolve(strict=True) == self.base
                and _key(self.path.lstat()) == _key(os.fstat(self.directory))
                and not self.path.lstat().st_mode & 0o077, "Scratch directory changed")
        return fingerprint(["temporary", self.rid, instance(self.base), instance(self.path)])

    def write(self, name, data):
        """Create a new leaf and pin its original inode until handoff."""
        require(self._binding() == self.identity and isinstance(data, bytes))
        fd = os.open(token(name), os.O_RDWR | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                     0o600, dir_fd=self.directory)
        stream = os.fdopen(fd, "w+b")
        try:
            stream.write(data)
            stream.flush()
            self.entries[name] = (stream, hashlib.sha256(data).digest())
        except BaseException:
            stream.close()
            raise
        return self.path / name

    def _verify(self):
        require(self._binding() == self.identity
                and set(os.listdir(self.directory)) == set(self.entries), "Unexpected scratch contents")
        for name, (stream, digest) in self.entries.items():
            meta = os.stat(name, dir_fd=self.directory, follow_symlinks=False)
            require(stat.S_ISREG(meta.st_mode) and meta.st_nlink == 1
                    and _key(meta) == _key(os.fstat(stream.fileno())), "Scratch file replaced or shared")
            stream.seek(0)
            actual = hashlib.sha256()
            for block in iter(lambda: stream.read(65536), b""):
                actual.update(block)
            require(actual.digest() == digest, "Scratch output modified")

    def retire(self, *, authorized, exclusive, handoff, helpers_exited):
        """Host guarantees native exclusion throughout verification and removal."""
        require(all(flag is True for flag in (authorized, exclusive, handoff, helpers_exited)),
                "Require policy, native exclusion, handoff and joined helpers")
        self._verify()
        self._request("release", dict(identity=self.identity, reason="handoff"))

        def remove(item):
            require(item["kind"] == "temporary" and item["recovery"] == "disposable")
            self._verify()
            for name in self.entries:
                os.unlink(name, dir_fd=self.directory)
            self.path.rmdir()
            try:
                self.path.lstat()
            except FileNotFoundError:
                return dict(identity=self.identity, absent=True,
                            evidence=fingerprint([self.identity, sorted(self.entries)]))
            require(False, "Cannot verify absence")

        result = host_teardown(self.project, rid=self.rid, actor=self.actor, expected=self.expected,
                               identity=self.identity, authorization=authorized, handoff=handoff,
                               check_and_remove=remove)
        self.close()
        return result

    def close(self):
        """Drop private descriptors only. On interruption leave files for reconciliation."""
        for stream, _ in self.entries.values():
            stream.close()
        if self.directory is not None:
            os.close(self.directory)
            self.directory = None
