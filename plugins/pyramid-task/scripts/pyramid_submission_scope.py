"""Review an isolated task tree against its pre-edit inventory. No cleanup of user files."""
from __future__ import annotations

import json
import os
from pathlib import Path
import stat
import subprocess
import sys

from pyramid_changes import _path_matches
from pyramid_errors import PyramidError
from pyramid_files import _file_sha256
from pyramid_local import check_local, durable, fingerprint, instance, read_local
from pyramid_verification import uses_harness
from pyramid_parallel import _task_scopes
from pyramid_projection import batch_documents, node_doc_path

PRIVATE = ".pyramid/local-v1"


def inventory(root, exclude=()):
    """Include ignored files, deletions, modes, symlinks and staged-only edits."""
    root = Path(root).resolve()
    result = {}
    def fail(exc):
        raise PyramidError(f"Cannot inspect submission scope: {exc}") from exc

    try:
        for parent, dirs, names in os.walk(root, onerror=fail):
            folder = Path(parent)
            for name in list(dirs):
                if folder == root and name in {".git", ".pyramid"}:
                    dirs.remove(name)
                elif (folder / name).is_symlink():
                    dirs.remove(name)
                    names.append(name)
            for name in names:
                path = folder / name
                key = path.relative_to(root).as_posix()
                if key in {".git", ".pyramid"} or key in exclude:
                    continue
                meta = path.lstat()
                if stat.S_ISLNK(meta.st_mode):
                    value = ["link", os.readlink(path)]
                elif stat.S_ISREG(meta.st_mode):
                    value = [meta.st_mode, _file_sha256(path)]
                else:
                    raise PyramidError(f"Unsupported entry in isolated workspace: {key}")
                result[key] = fingerprint(value)
        if any((p / ".git").exists() for p in (root, *root.parents)):
            raw = subprocess.run(["git", "ls-files", "--stage", "-z", "--", "."],
                                 cwd=root, capture_output=True, check=True, timeout=15).stdout
            for entry in raw.split(b"\0"):
                if not entry:
                    continue
                mode, name = entry.split(b"\t", 1)
                key = os.fsdecode(name)
                if key not in exclude and not key.startswith(".pyramid/"):
                    result[key] = fingerprint([result.get(key), mode.decode("ascii")])
    except (OSError, subprocess.SubprocessError) as exc:
        fail(exc)
    return result


def _matches(path, patterns):
    # Preserve literal leading dots and whitespace when using the 4.6 matcher.
    if path != path.rstrip():
        return False
    return _path_matches("root/" + path, ["root/" + p.removeprefix("./") for p in patterns])


def check_delta(before, after, nodes, declared=None):
    paths = {p for p in before.keys() | after.keys() if before.get(p) != after.get(p)}
    scopes = [scope for node in nodes for scope in _task_scopes(node)]
    outside = sorted(p for p in paths if not _matches(p, scopes))
    if declared is not None and any(not isinstance(p, str) for p in declared):
        raise PyramidError("changed_files must contain only paths")
    missing = sorted(paths - set(declared)) if declared is not None else []
    if outside or missing:
        reason, names = ("outside scope", outside) if outside else ("not in changed_files", missing)
        raise PyramidError(f"Submission blocked ({reason}, {len(names)}): {names[:8]!r}. "
                           "Review changes. Preserve unrelated work. Retry only after correction.")
    return sorted(paths)


def _baseline(paths, plan, nid):
    return paths["root"] / PRIVATE / ("scope-" + fingerprint([plan["plan_id"], nid]) + ".json")


def _snapshot(paths, plan):
    docs = paths["docs"]
    generated = {docs/"README.md", docs/"INTENT.md"}
    if uses_harness(plan):
        generated.add(docs/"DEVELOPMENT_HARNESS.md")
    generated.update(node_doc_path(paths, node) for node in plan["nodes"])
    generated.update(path for path, _ in batch_documents(paths, plan))
    return inventory(paths["root"], {p.relative_to(paths["root"]).as_posix() for p in generated})


def reserve(paths, plan, nid):
    check_local(paths, PRIVATE)
    path = _baseline(paths, plan, nid)
    if path.exists() or path.is_symlink():
        raise PyramidError("Existing scope baseline requires reconciliation; do not overwrite it")
    files = _snapshot(paths, plan)
    record = dict(schema="pyramid-scope-baseline-v1", instance=instance(paths["root"]),
                  plan=plan["plan_id"], task=nid, files=files)
    record["digest"] = fingerprint(record)
    if len(json.dumps(record, separators=(",", ":"))) >= 8 << 20:
        raise PyramidError("Scope baseline exceeds local record limit")
    durable(path, record)


def review(paths, plan, node, result, required):
    nid = node["id"]
    path = _baseline(paths, plan, nid)
    if not (required or path.exists() or path.is_symlink()):
        return None
    check_local(paths, PRIVATE)
    try:
        identity = _record_identity(path)
        data = read_local(path)
    except (OSError, UnicodeError) as exc:
        raise PyramidError("Missing or unsupported local record") from exc
    digest = data.pop("digest", None)
    if (digest != fingerprint(data) or data.get("schema") != "pyramid-scope-baseline-v1"
            or data.get("instance") != instance(paths["root"]) or data.get("task") != nid
            or data.get("plan") != plan["plan_id"] or not isinstance(data.get("files"), dict)):
        raise PyramidError("Scope baseline mismatch; preserve the workspace for review")
    if result is not None:
        check_delta(data["files"], _snapshot(paths, plan), [node], result["changed_files"])
    return path, identity


def _record_identity(path):
    meta = path.lstat()
    return meta.st_dev, meta.st_ino, meta.st_size, meta.st_ctime_ns


def retire(record):
    """Local housekeeping cannot undo an already committed task transition."""
    path, identity = record
    try:
        if not path.parent.is_symlink() and _record_identity(path) == identity:
            path.unlink()
            return
    except FileNotFoundError:
        return
    except OSError:
        pass
    try:
        print(f"Task update committed. Review local scope record {path.name} before reuse. "
              "Do not repeat the update.", file=sys.stderr)
    except OSError:
        pass
