"""Explicit V3 to V5 layout switch. Keep the lock inode and all evidence in place."""
import os
import shutil
import tempfile
from pathlib import Path

from pyramid_errors import PyramidError
from pyramid_files import fcntl, load_json, project_paths, write_json, _file_sha256, utc_now
from pyramid_state import active_claims, canonical_sha256
from pyramid_storage import load_project

MAPPING = {"graph.json": "views/graph.json", "ready.json": "views/ready.json"}
SWITCH = ("project.json", "head.json", *MAPPING, *MAPPING.values())


def inventory(meta):
    result = {}
    for p in meta.rglob("*"):
        name = p.relative_to(meta)
        if p.is_symlink():
            raise PyramidError(f"Refuse symlink during layout upgrade: {name}")
        if name.parts[0] in ("layout-backup", "layout-transaction.json", "lock"):
            continue
        if p.is_file():
            result[str(name)] = _file_sha256(p)
    return result


def preflight(root):
    paths, _, state = load_project(root)
    meta = paths["meta"]
    if load_json(paths["project"])["format_version"] != 3:
        raise PyramidError("Migration requires a V3 workspace")
    if active_claims(state) or state["lifecycle"]["status"] == "archived":
        raise PyramidError("Finish or release claims and restore archived work before migration")
    if (paths["history"] / "transaction.json").exists():
        raise PyramidError("Recover pending history transaction first")
    if (meta / "views").exists() or (meta / "layout-backup").exists():
        raise PyramidError("Existing views or backup. Inspect before migrating")
    before = inventory(meta)
    from pyramid_model_receipts import receipt_path, check_observation
    for receipt in (meta / "model-runs").glob("*.json"):
        if receipt.name.startswith("intent-"):
            continue
        run = load_json(receipt)
        binding = run.get("binding")
        digest = run.get("output_sha256")
        if (run.get("schema") != "pyramid-model-run-v1" or not isinstance(binding, dict)
                or not isinstance(digest, str) or receipt != receipt_path(paths, binding, digest)
                or binding.get("host") not in ("codex", "claude")
                or (binding["host"] == "claude" and not binding.get("resolved"))
                or not binding.get("model")):
            raise PyramidError("Invalid model receipt in migration input")
        check_observation(binding, run.get("observation"))
    for name in MAPPING:
        if load_json(meta / name).get("context") != load_json(paths["head"])["context"]:
            raise PyramidError("Compile fresh projections before migration")
    required = sum((meta / name).stat().st_size for name in before) * 2 + 1048576
    if shutil.disk_usage(meta).free < required:
        raise PyramidError("Insufficient space to stage verified copy")
    return {"from": 3, "to": 5, "paths": MAPPING, "required_bytes": required,
            "context": state["context_id"], "source": canonical_sha256(before),
            "references": ["manifest format", "head.files.project", "graph and ready paths"]}


def stage(root, preview, actor):
    meta = project_paths(root)["meta"]
    with tempfile.TemporaryDirectory(dir=meta.parent, prefix=".pyramid-stage-") as temp:
        base = Path(temp)
        old = base / "old/.pyramid"
        new = base / "new/.pyramid"
        shutil.copytree(meta, old)
        if canonical_sha256(inventory(old)) != preview["source"]:
            raise PyramidError("Snapshot changed during staging")
        shutil.copytree(old, new)
        (new / "views").mkdir()
        for source, target in MAPPING.items():
            (new / source).rename(new / target)
        manifest = load_json(new / "project.json")
        manifest.update(format_version=5, runtime_version="5.0.0", last_upgraded_at=utc_now(),
                        last_upgraded_by=actor, upgraded_from="3")
        write_json(new / "project.json", manifest)
        head = load_json(new / "head.json")
        head["files"]["project"] = _file_sha256(new / "project.json")
        write_json(new / "head.json", head)
        load_project(new.parent)
        from pyramid_publication import compile_project
        compile_project(new.parent)
        for name, moved in MAPPING.items():
            a, b = load_json(old / name), load_json(new / moved)
            for field in ("generated_at", "project", "history"):
                a.pop(field, None)
                b.pop(field, None)
            if a != b:
                raise PyramidError("Projection changed. Recompile before migrating.")
        index = Path("history/index.json")
        if (old / index).exists():
            shutil.copyfile(old / index, new / index)
        else:
            (new / index).unlink(missing_ok=True)
        previous, current = inventory(old), inventory(new)
        expected = previous.copy()
        for source, target in MAPPING.items():
            expected[target] = expected.pop(source)
        for name in ("head.json", "project.json", *MAPPING.values()):
            expected[name] = current[name]
        if current != expected or inventory(meta) != previous:
            raise PyramidError("Staged copy failed equivalence check")
        write_json(base / "receipt.json", {"before": previous, "after": current, "preview": preview})
        base.rename(meta / "layout-backup")


def switch(meta, direction, fault):
    backup = meta / "layout-backup"
    proof = load_json(backup / "receipt.json")
    if set(p.name for p in backup.iterdir()) != {"old", "new", "receipt.json"}:
        raise PyramidError("Unexpected migration backup content")
    for label, key in (("old", "before"), ("new", "after")):
        saved = backup / label / ".pyramid"
        if inventory(saved) != proof[key]:
            raise PyramidError("Backup changed")
    source = backup / ("new" if direction == "apply" else "old") / ".pyramid"
    target = proof["after" if direction == "apply" else "before"]
    load_project(source.parent)
    current = inventory(meta)
    for key in set(current) | set(target):
        if key not in SWITCH and current.get(key) != target.get(key):
            raise PyramidError("Workspace changed since migration")
        if key in SWITCH and current.get(key) not in (proof["before"].get(key), proof["after"].get(key)):
            raise PyramidError("Unexpected newer publication")
    journal = meta / "layout-transaction.json"
    write_json(journal, {"direction": direction, "source": proof["preview"]["source"]})
    fault("prepared")
    for name in SWITCH:
        path = meta / name
        if name in target:
            path.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp = tempfile.mkstemp(dir=meta.parent)
            os.close(fd)
            try:
                shutil.copyfile(source / name, tmp)
                os.replace(tmp, path)
            finally:
                Path(tmp).unlink(missing_ok=True)
        else:
            path.unlink(missing_ok=True)
        fault(name)
    if inventory(meta) != target:
        raise PyramidError("Layout verification failed")
    fault("verified")
    journal.unlink()
    if direction == "rollback":
        views = meta / "views"
        if views.exists() and not any(views.iterdir()):
            views.rmdir()
        with tempfile.TemporaryDirectory(dir=meta, prefix=".verified-rollback-") as scratch:
            backup.rename(Path(scratch) / "snapshot")
    return {"status": direction, "verified": True}


def layout(root, action="preview", actor=None, token=None, fault=lambda step: None):
    paths = project_paths(root)
    meta = paths["meta"]
    if not fcntl or meta.is_symlink() or paths["lock"].is_symlink() or not paths["lock"].is_file():
        raise PyramidError("A stable existing project lock with file locking is required")
    with paths["lock"].open("rb") as lock:
        try:
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise PyramidError("Project is busy") from exc
        if action == "preview":
            return preflight(root)
        if not actor or not actor.strip() or not token or action not in ("apply", "rollback"):
            raise PyramidError("Supply an actor and preview source digest")
        backup = meta / "layout-backup"
        if not backup.exists():
            preview = preflight(root)
            if action != "apply" or token != preview["source"]:
                raise PyramidError("Preview digest mismatch")
            stage(root, preview, actor)
        if backup.is_symlink() or any(p.is_symlink() for p in backup.rglob("*")):
            raise PyramidError("Refuse links in recovery snapshot")
        receipt = load_json(backup / "receipt.json")
        if token != receipt["preview"]["source"] or canonical_sha256(receipt["before"]) != token:
            raise PyramidError("Wrong migration receipt")
        return switch(meta, action, fault)
