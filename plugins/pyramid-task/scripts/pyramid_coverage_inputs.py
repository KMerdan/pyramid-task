"""Content binding for the project and executable line scope against a fixed Git commit."""
from __future__ import annotations

import difflib
import hashlib
import io
import os
import stat

from pyramid_coverage_planning import _local_git
from pyramid_coverage_policy import measured_source
from pyramid_errors import PyramidError
from pyramid_files import _file_sha256
from pyramid_state import canonical_sha256


def candidate(root, gate, *, capture=False):
    # C02 does not prescribe test filenames. Bind all project inputs, even
    # untracked tests and local helpers outside the measured source glob.
    hashes, sources = {}, {}

    def walk(folder):
        for item in folder.iterdir():
            name = item.relative_to(root).as_posix()
            if name in (".git", ".pyramid", "docs/tasks"):
                continue
            mode = item.lstat().st_mode
            if stat.S_ISDIR(mode):
                if item.name not in ("__pycache__", ".pytest_cache", "node_modules", ".venv", "venv"):
                    walk(item)
                continue
            if not stat.S_ISREG(mode):
                raise PyramidError("Coverage inputs must be regular project files")
            measured = measured_source(name, gate)
            if not measured and (name == ".coverage" or name.startswith(".coverage.")):
                continue
            if capture and measured:
                raw = item.read_bytes()
                hashes[name] = hashlib.sha256(raw).hexdigest()
                sources[name] = raw.splitlines()
            else:
                hashes[name] = _file_sha256(item)

    walk(root)
    return canonical_sha256(hashes), sources


def changed_lines(root, base, sources):
    """Compare worktree bytes including untracked files, without filters or external diff drivers."""
    entries = _local_git(root, "ls-tree", "-rz", base).split(b"\0")
    objects = {}
    for entry in entries:
        if entry:
            header, path = entry.split(b"\t", 1)
            mode, kind, oid = header.split()
            name = os.fsdecode(path)
            if name in sources and kind == b"blob" and mode.startswith(b"100"):
                objects[name] = oid
    data = b"".join(oid + b"\n" for oid in objects.values())
    stream = io.BytesIO(_local_git(root, "cat-file", "--batch", data=data))
    changed = {name: range(1, len(lines) + 1) for name, lines in sources.items()}
    for name, oid in objects.items():
        actual, kind, size = stream.readline().split()
        old = stream.read(int(size))
        if actual != oid or kind != b"blob" or len(old) != int(size) or stream.read(1) != b"\n":
            raise PyramidError("Cannot read coverage baseline")
        lines = sources[name]
        previous = old.splitlines()
        if previous == lines:
            changed[name] = set()
            continue
        diff = difflib.SequenceMatcher(None, previous, lines, autojunk=False)
        changed[name] = {n for op, _, _, start, end in diff.get_opcodes() if op != "equal"
                         for n in range(start + 1, end + 1)}
    return changed
