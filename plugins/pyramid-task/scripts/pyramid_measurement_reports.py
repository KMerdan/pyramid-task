"""Read explicit test and line reports without running the project or walking its tree."""
from __future__ import annotations

import io
import json
import os
from pathlib import Path
import re
import stat
import tempfile
import unicodedata

from pyramid_coverage_planning import _local_git, _verify_base
from pyramid_coverage_reports import _lcov, _unique, junit_counts
from pyramid_errors import PyramidError

MAX_FILE = 8 << 20
COMMIT = r"[a-f0-9]{40}(?:[a-f0-9]{24})?"


def require(condition, message="Invalid measurement report"):
    if not condition:
        raise PyramidError(message)


def read_report(path, budget=MAX_FILE):
    info = path.lstat()
    require(stat.S_ISREG(info.st_mode) and info.st_size <= budget, "Expected a bounded regular file")
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as f:
        require(os.path.samestat(info, os.fstat(f.fileno())), "File replaced during measurement")
        raw = f.read(info.st_size + 1)
    after = path.lstat()
    require(os.path.samestat(info, after) and len(raw) == info.st_size and after.st_ctime_ns == info.st_ctime_ns,
            "File changed during measurement")
    return raw


def vitest_counts(raw):
    """Vitest's JSON reporter counts every case once, including pending and todo."""
    data = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=_unique)
    require(isinstance(data, dict))

    def count(key):
        n = data.get(key, 0 if key == "numTodoTests" else None)
        require(type(n) is int and 0 <= n <= 10**9)
        return n

    result = dict(passed=count("numPassedTests"), failed=count("numFailedTests"),
                  skipped=count("numPendingTests") + count("numTodoTests"))
    require(0 < sum(result.values()) == count("numTotalTests"), "Inconsistent Vitest totals")
    if "testResults" in data:
        require(isinstance(data["testResults"], list))
        seen = dict.fromkeys(result, 0)
        for suite in data["testResults"]:
            require(isinstance(suite, dict) and isinstance(suite.get("assertionResults"), list))
            for test in suite["assertionResults"]:
                require(isinstance(test, dict))
                status = test.get("status")
                if status in ("todo", "pending", "skipped", "disabled"):
                    status = "skipped"
                require(status in seen)
                seen[status] += 1
        require(seen == result, "Vitest assertions disagree with totals")
    return result


def safe_relative(name):
    return (not name.startswith("~") and not any(c in name for c in ":\\")
            and not any(unicodedata.category(c) in ("Cc", "Cf") for c in name)
            and not set(name.split("/")).intersection({"", ".", "..", ".git", ".pyramid"}))


def restrict_to_changes(root, base, sources, entries):
    """Diff only LCOV files against local Git blobs. New files keep every reported line."""
    names, objects, budget = list(sources), {}, 64 << 20
    for i in range(0, len(names), 64):
        tree = _local_git(root, "--literal-pathspecs", "ls-tree", "-lz", base, "--", *names[i:i + 64])
        for entry in filter(None, tree.split(b"\0")):
            metadata, path = entry.split(b"\t", 1)
            mode, kind, oid, size = metadata.split()
            name = os.fsdecode(path)
            if name in sources and kind == b"blob" and mode.startswith(b"100"):
                require(int(size) <= min(MAX_FILE, budget), "Coverage baseline exceeds measurement bounds")
                budget -= int(size)
                objects[name] = oid
    if not objects:
        return
    data = b"".join(oid + b"\n" for oid in objects.values())
    stream = io.BytesIO(_local_git(root, "cat-file", "--batch", data=data))
    # Use private bytes on both sides. Avoid project filters, external diff
    # drivers, and a second read of a possibly changing worktree path.
    with tempfile.TemporaryDirectory(prefix="pyramid-lines-") as private:
        for name, oid in objects.items():
            actual, kind, size = stream.readline().split()
            old = stream.read(int(size))
            require(actual == oid and kind == b"blob" and len(old) == int(size) and stream.read(1) == b"\n")
            _, lines = entries[name]
            if old == sources[name]:
                lines.clear()
                continue
            before = Path(private) / "before"
            before.write_bytes(old)
            patch = _local_git(Path(private), "diff", "--no-index", "--no-color", "--no-ext-diff",
                               "--no-textconv", "--text", "-U0", "--", "before", "-", data=sources[name])
            # A deleted range has zero new lines. Intersect against the
            # reported numbers without expanding a large hunk into a set.
            remaining = iter(sorted(lines))
            line = next(remaining, None)
            keep = set()
            for m in re.finditer(rb"^@@ -[0-9]+(?:,[0-9]+)? \+([0-9]+)(?:,([0-9]+))? @@", patch, re.M):
                start = int(m[1])
                end = start + (int(m[2]) if m[2] else 1)
                while line is not None and line < end:
                    if line >= start:
                        keep.add(line)
                    line = next(remaining, None)
            lines.intersection_update(keep)


def coverage(root, raw, base):
    if base:
        require(re.fullmatch(COMMIT, base), "Use the full local base commit")
        try:
            _verify_base(root, base)
        except PyramidError as error:
            raise PyramidError("Expected --base to identify a local Git commit") from error
    sources, entries = {}, {}
    budget = 64 << 20
    for name, hit, lines in _lcov(raw.decode("utf-8-sig")):
        name = name.removeprefix(str(root) + "/").removeprefix("./")
        require(safe_relative(name) and name not in entries and len(entries) < 2048,
                "Use unique project-relative LCOV source files")
        file = root / name
        require(file.resolve(strict=True) == file, "Redirected coverage source")
        source = read_report(file, min(MAX_FILE, budget))
        budget -= len(source)
        last = source.count(b"\n") + int(bool(source) and not source.endswith(b"\n"))
        require(max(lines, default=0) <= last, "Inconsistent LCOV line number")
        if base:
            sources[name] = source
        entries[name] = hit, lines
    require(any(lines for _, lines in entries.values()), "No executable lines in LCOV")
    if base:
        restrict_to_changes(root, base, sources, entries)
    covered, total, missing = 0, 0, []
    for name, (hit, lines) in entries.items():
        total += len(lines)
        covered += len(hit.intersection(lines))
        if len(missing) < 20:
            for n in sorted(lines - hit):
                label = f"{name}:{n}"
                if len(label.encode()) <= 240:
                    missing.append(label)
                if len(missing) == 20:
                    break
    record = dict(format="lcov", scope="project", files=len(entries),
                  covered=covered, total=total, uncovered=missing)
    if base:
        record.update(scope="changed", base=base)
    return record


def reports(args, root):
    require(args.junit or args.vitest or args.lcov, "Supply --junit, --vitest or --lcov")
    require((args.lcov or not args.scope) and (args.scope == "changed") == (args.base is not None)
            and args.base != "",
            "Use --base only with --lcov and --scope changed")
    result = {}
    if args.junit is not None:
        result["tests"] = dict(format="junit", **junit_counts(read_report(Path(args.junit))))
    if args.vitest is not None:
        result["tests"] = dict(format="vitest", **vitest_counts(read_report(Path(args.vitest))))
    if args.lcov is not None:
        result["coverage"] = coverage(root, read_report(Path(args.lcov)), args.base)
    return result
