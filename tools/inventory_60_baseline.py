#!/usr/bin/env python3
"""Repeatable CLI baseline fixture and observation matrix for issue #60 / #50.

This maintainer harness runs real Pyramid Task CLI subprocesses inside disposable
temporary Git and non-Git projects with isolated private state directories.
It compares pinned v5.3.0 (db2844c0a7e81641e82f0efbdf3fabf11af52ac6) against
the current repository plugin without modifying production runtime logic or
implementing cross-worktree discovery.
"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
from importlib import metadata as importlib_metadata
import json
import os
from pathlib import Path
import platform
import re
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
from typing import Any


REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CANDIDATE_PLUGIN = REPO_ROOT / "plugins" / "pyramid-task"
PINNED_BASELINE_REF = "db2844c0a7e81641e82f0efbdf3fabf11af52ac6"
SCHEMA_MATRIX = "pyramid-inventory-60-baseline-v1"
SCHEMA_JOURNAL_SAMPLES = "pyramid-inventory-60-journal-samples-v1"

PLAN_ID = "PLAN-001"
TASK_ID = "RESEARCH-101"
EXPECTED_CLASSIFICATIONS = ("live", "historical", "uncertain", "outside_scope")
FIXED_COMMIT_DATE = "2026-12-20T12:00:00+00:00"
GIT = shutil.which("git")


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _safe_json(text: str) -> Any:
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return None


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


_USER_PATH_PATTERNS = (
    re.compile(r"/Users/[^/\s'\"<>]+"),
    re.compile(r"/home/[^/\s'\"<>]+"),
    re.compile(r"[A-Za-z]:\\Users\\[^\\\s'\"<>]+"),
)


def _redact_string(text: str, replacements: list[tuple[str, str]]) -> str:
    result = text
    for needle, token in replacements:
        if needle:
            result = result.replace(needle, token)
    for pattern in _USER_PATH_PATTERNS:
        result = pattern.sub("<USER_HOME>", result)
    return result


def redact(value: Any, replacements: list[tuple[str, str]]) -> Any:
    if isinstance(value, str):
        return _redact_string(value, replacements)
    if isinstance(value, Path):
        return _redact_string(str(value), replacements)
    if isinstance(value, list):
        return [redact(item, replacements) for item in value]
    if isinstance(value, dict):
        return {
            _redact_string(str(key), replacements): redact(item, replacements)
            for key, item in value.items()
        }
    return value


def _build_replacements(
    sandbox_root: Path | None = None,
    *,
    sandbox_token: str = "<SANDBOX>",
    plugin_root: Path | None = None,
    plugin_token: str = "<PLUGIN>",
    extra: list[tuple[str, str]] | None = None,
) -> list[tuple[str, str]]:
    pairs: list[tuple[str, str]] = []
    if extra:
        pairs.extend(extra)
    if sandbox_root is not None:
        resolved = sandbox_root.resolve()
        pairs.append((str(resolved), sandbox_token))
        if str(sandbox_root) != str(resolved):
            pairs.append((str(sandbox_root), sandbox_token))
    if plugin_root is not None:
        resolved = plugin_root.resolve()
        pairs.append((str(resolved), plugin_token))
        if str(plugin_root) != str(resolved):
            pairs.append((str(plugin_root), plugin_token))
    repo_resolved = REPO_ROOT.resolve()
    pairs.append((str(repo_resolved), "<REPO_ROOT>"))

    def _add_path_variants(raw_path: str | Path | None, token: str) -> None:
        if not raw_path:
            return
        text = str(raw_path).rstrip("/\\")
        if len(text) <= 1:
            return
        pairs.append((text, token))
        try:
            resolved_text = str(Path(text).resolve()).rstrip("/\\")
            if len(resolved_text) > 1 and resolved_text != text:
                pairs.append((resolved_text, token))
        except OSError:
            pass

    for env_key in ("HOME", "USERPROFILE"):
        _add_path_variants(os.environ.get(env_key), "<USER_HOME>")
    for py_root in (
        sys.base_prefix,
        sys.prefix,
        sys.base_exec_prefix,
        sys.exec_prefix,
        Path(sys.executable).resolve().parent,
        Path(os.__file__).resolve().parent,
    ):
        _add_path_variants(py_root, "<PYTHON_PREFIX>")
    # Sort longest needles first so specific paths are replaced before prefixes.
    seen: set[tuple[str, str]] = set()
    ordered: list[tuple[str, str]] = []
    for needle, token in sorted(pairs, key=lambda item: len(item[0]), reverse=True):
        if needle and (needle, token) not in seen:
            seen.add((needle, token))
            ordered.append((needle, token))
    return ordered


def _plugin_metadata(plugin_root: Path, label: str, expected_ref: str | None = None) -> dict[str, Any]:
    manifest_path = plugin_root / ".codex-plugin" / "plugin.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8")) if manifest_path.exists() else {}
    has_identity = (plugin_root / "scripts" / "pyramid_identity.py").is_file()
    return {
        "label": label,
        "plugin_version": manifest.get("version"),
        "expected_ref": expected_ref,
        "supports_identity_inspect": has_identity,
    }


@contextmanager
def export_git_ref_plugin(repo_root: Path, git_ref: str):
    if GIT is None:
        raise RuntimeError("git is required to export a baseline ref")
    verify = subprocess.run(
        [GIT, "-C", str(repo_root), "rev-parse", "--verify", f"{git_ref}^{{commit}}"],
        capture_output=True,
        text=True,
        timeout=15,
    )
    if verify.returncode != 0:
        raise RuntimeError(f"Git ref {git_ref} is not available in {repo_root}: {verify.stderr.strip()}")
    commit_sha = verify.stdout.strip()
    with tempfile.TemporaryDirectory(prefix="pyramid-60-baseline-export-") as temp_dir:
        temp_path = Path(temp_dir).resolve()
        archive_path = temp_path / "baseline.tar"
        archived = subprocess.run(
            [GIT, "-C", str(repo_root), "archive", "--format=tar", "-o", str(archive_path), commit_sha, "plugins/pyramid-task"],
            capture_output=True,
            text=True,
            timeout=30,
        )
        if archived.returncode != 0:
            raise RuntimeError(f"Failed to export {commit_sha}: {archived.stderr.strip()}")
        extract_root = temp_path / "tree"
        extract_root.mkdir()
        with tarfile.open(archive_path, "r") as bundle:
            if sys.version_info >= (3, 12):
                bundle.extractall(extract_root, filter="data")
            else:
                bundle.extractall(extract_root)
        yield extract_root / "plugins" / "pyramid-task", commit_sha


def _snapshot_tree(root: Path) -> tuple[dict[str, str], dict[str, str | None]]:
    """Capture directory listings (including empty dirs and lock files) and content hashes."""
    listing: dict[str, str] = {}
    hashes: dict[str, str | None] = {}
    if not root.exists():
        return listing, hashes

    def walk(directory: Path) -> None:
        try:
            entries = sorted(os.scandir(directory), key=lambda entry: entry.name)
        except PermissionError:
            rel = str(directory.relative_to(root)) if directory != root else "."
            listing[rel] = "unreadable_dir"
            return
        for entry in entries:
            path = Path(entry.path)
            rel = str(path.relative_to(root))
            try:
                info = path.lstat()
            except PermissionError:
                listing[rel] = "unreadable"
                hashes[rel] = "<unreadable>"
                continue
            if stat.S_ISLNK(info.st_mode):
                listing[rel] = "symlink"
                try:
                    hashes[rel] = f"symlink:{os.readlink(path)}"
                except OSError:
                    hashes[rel] = "symlink:<unreadable>"
            elif stat.S_ISDIR(info.st_mode):
                listing[rel] = "dir"
                walk(path)
            elif stat.S_ISREG(info.st_mode):
                listing[rel] = "file"
                try:
                    hashes[rel] = _sha256_file(path)
                except PermissionError:
                    hashes[rel] = "<unreadable>"
            else:
                listing[rel] = "other"

    walk(root)
    return listing, hashes


def _git_registered_roots(repo: Path, env: dict[str, str], replacements: list[tuple[str, str]]) -> list[dict[str, Any]]:
    if GIT is None or not repo.exists():
        return []
    result = subprocess.run(
        [GIT, "-C", str(repo), "worktree", "list", "--porcelain"],
        env=env,
        capture_output=True,
        text=True,
        timeout=15,
    )
    if result.returncode != 0:
        return [{"error": _redact_string(result.stderr.strip(), replacements)}]
    entries: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None
    for raw_line in result.stdout.splitlines():
        line = raw_line.strip()
        if not line:
            if current is not None:
                entries.append(current)
                current = None
            continue
        if line.startswith("worktree "):
            if current is not None:
                entries.append(current)
            raw_path = line.split(" ", 1)[1]
            try:
                norm_path = str(Path(raw_path).resolve())
            except OSError:
                norm_path = raw_path
            current = {
                "worktree": _redact_string(norm_path, replacements),
                "head": None,
                "branch": None,
                "bare": False,
                "detached": False,
                "prunable": None,
                "locked": None,
            }
        elif current is not None:
            if line.startswith("HEAD "):
                current["head"] = line.split(" ", 1)[1]
            elif line.startswith("branch "):
                current["branch"] = line.split(" ", 1)[1]
            elif line == "bare":
                current["bare"] = True
            elif line == "detached":
                current["detached"] = True
            elif line.startswith("prunable"):
                current["prunable"] = line
            elif line.startswith("locked"):
                current["locked"] = line
    if current is not None:
        entries.append(current)
    return entries


def _read_task_state_summary(root: Path, replacements: list[tuple[str, str]]) -> dict[str, Any]:
    """Read-only filesystem summary of a project's canonical plan, state, history, and archives."""
    try:
        exists = root.exists()
    except PermissionError:
        return {"root_status": "unreachable", "error": "permission_denied"}
    if not exists:
        return {"root_status": "absent"}
    try:
        os.listdir(root)
    except PermissionError:
        return {"root_status": "unreachable", "error": "permission_denied"}

    meta = root / ".pyramid"
    if not meta.exists():
        return {"root_status": "no_project"}
    try:
        meta_entries = sorted(os.listdir(meta))
    except PermissionError:
        return {"root_status": "unreachable", "error": "permission_denied"}

    plan_path = meta / "plan.json"
    state_path = meta / "state.json"
    if not plan_path.is_file() or not state_path.is_file():
        return {"root_status": "no_project", "meta_entries": meta_entries}

    try:
        plan = json.loads(plan_path.read_text(encoding="utf-8"))
        state = json.loads(state_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return {"root_status": "unreadable", "error": _redact_string(str(exc), replacements)}

    nodes_by_id = {node["id"]: node for node in plan.get("nodes", []) if isinstance(node, dict) and "id" in node}
    tasks: dict[str, dict[str, Any]] = {}
    unfinished_primary: list[dict[str, Any]] = []
    for nid, item in sorted(state.get("nodes", {}).items()):
        last_handoff = item.get("last_handoff") if isinstance(item.get("last_handoff"), dict) else {}
        entry = {
            "id": nid,
            "execution": item.get("execution"),
            "verification": item.get("verification"),
            "owner": item.get("owner"),
            "lease_expires_at": item.get("lease_expires_at"),
            "active_handoff_id": item.get("active_handoff_id"),
            "paused_by": item.get("paused_by"),
            "pause_mode": item.get("pause_mode"),
            "last_handoff_id": last_handoff.get("id"),
            "last_paused_by": last_handoff.get("paused_by"),
        }
        tasks[nid] = entry
        node_spec = nodes_by_id.get(nid, {})
        if (
            node_spec.get("selection") == "primary"
            and node_spec.get("kind") in {"research", "contract", "implementation", "audit"}
            and item.get("verification") != "passed"
        ):
            unfinished_primary.append(entry)

    archives_dir = meta / "archives"
    archives: list[dict[str, Any]] = []
    if archives_dir.is_dir():
        for child in sorted(archives_dir.iterdir()):
            manifest_path = child / "manifest.json"
            if child.is_dir() and manifest_path.is_file():
                try:
                    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
                    archives.append(
                        {
                            "archive_id": manifest.get("archive_id", child.name),
                            "plan_id": manifest.get("plan_id"),
                            "previous_status": manifest.get("previous_status"),
                            "relative_path": f".pyramid/archives/{child.name}",
                        }
                    )
                except (OSError, json.JSONDecodeError):
                    archives.append({"archive_id": child.name, "relative_path": f".pyramid/archives/{child.name}"})

    chronicles: list[dict[str, Any]] = []
    ledger_record_count = 0
    records_dir = meta / "history" / "records"
    if records_dir.is_dir():
        for record_path in sorted(records_dir.glob("*.json")):
            ledger_record_count += 1
            try:
                record = json.loads(record_path.read_text(encoding="utf-8"))
                if record.get("record_type") == "intent-chronicle" or record.get("chronicle_id"):
                    chronicles.append(
                        {
                            "chronicle_id": record.get("chronicle_id"),
                            "plan_id": record.get("plan_id"),
                            "outcome": record.get("outcome"),
                            "graph_version": record.get("graph_version"),
                        }
                    )
            except (OSError, json.JSONDecodeError):
                chronicles.append({"file": record_path.name, "error": "unreadable"})

    lifecycle = state.get("lifecycle", {}) if isinstance(state.get("lifecycle"), dict) else {}
    return {
        "root_status": "project",
        "plan_id": plan.get("plan_id"),
        "title": plan.get("title"),
        "graph_version": state.get("graph_version"),
        "lifecycle_status": lifecycle.get("status"),
        "archived_from_status": lifecycle.get("archived_from_status"),
        "archive_id": lifecycle.get("archive_id"),
        "restored_from": lifecycle.get("restored_from"),
        "tasks": tasks,
        "unfinished_primary": unfinished_primary,
        "archives": archives,
        "ledger_record_count": ledger_record_count,
        "chronicle_count": len(chronicles),
        "chronicles": chronicles,
    }


def _canonical_digest(value: Any) -> str:
    raw = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _diff_snapshots(before: dict[str, Any], after: dict[str, Any]) -> dict[str, Any]:
    b_list, a_list = before["directory_listing"], after["directory_listing"]
    b_hash, a_hash = before["content_hashes"], after["content_hashes"]
    dir_added = sorted(set(a_list) - set(b_list))
    dir_removed = sorted(set(b_list) - set(a_list))
    dir_type_changed = sorted(k for k in set(b_list) & set(a_list) if b_list[k] != a_list[k])
    hash_added = sorted(set(a_hash) - set(b_hash))
    hash_removed = sorted(set(b_hash) - set(a_hash))
    hash_changed = sorted(k for k in set(b_hash) & set(a_hash) if b_hash[k] != a_hash[k])
    git_changed = before["git_registered_roots"] != after["git_registered_roots"]
    task_changed = before["task_states"] != after["task_states"]
    changed = any(
        [
            dir_added,
            dir_removed,
            dir_type_changed,
            hash_added,
            hash_removed,
            hash_changed,
            git_changed,
            task_changed,
        ]
    )
    return {
        "changed": changed,
        "directory_added": dir_added,
        "directory_removed": dir_removed,
        "directory_type_changed": dir_type_changed,
        "hashes_added": hash_added,
        "hashes_removed": hash_removed,
        "hashes_changed": hash_changed,
        "git_registered_roots_changed": git_changed,
        "task_states_changed": task_changed,
    }


class FixtureSandbox:
    """Isolated temporary workspace for one destructive or inspection scenario."""

    def __init__(self, scenario: str, plugin_root: Path, plugin_token: str) -> None:
        self.scenario = scenario
        self.plugin_root = plugin_root.resolve()
        self.cli_script = self.plugin_root / "scripts" / "pyramid.py"
        self.assets = self.plugin_root / "assets"
        self.supports_identity = (self.plugin_root / "scripts" / "pyramid_identity.py").is_file()
        self._temp = tempfile.TemporaryDirectory(prefix=f"pyramid-60-{scenario}-")
        self.root = Path(self._temp.name).resolve()
        self.home = self.root / "home"
        self.state_home = self.root / "private-state"
        self.inventory_dir = self.state_home / "pyramid-task" / "inventory-v1"
        self.work = self.root / "work"
        self.inputs = self.root / "inputs"
        for directory in (self.home, self.state_home, self.work, self.inputs):
            directory.mkdir(parents=True, exist_ok=True)
        (self.home / ".gitconfig").write_text(
            "[maintenance]\n\tauto = false\n[gc]\n\tauto = 0\n[init]\n\tdefaultBranch = main\n",
            encoding="utf-8",
        )
        path_parts = [str(Path(GIT).parent)] if GIT else []
        path_parts.append(os.defpath)
        self.env = {
            "PATH": os.pathsep.join(filter(None, path_parts)),
            "HOME": str(self.home),
            "XDG_STATE_HOME": str(self.state_home),
            "PYRAMID_INVENTORY_DIR": str(self.inventory_dir),
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_TERMINAL_PROMPT": "0",
            "PYRAMID_USAGE": "off",
            "PYTHONDONTWRITEBYTECODE": "1",
        }
        self._chmod_restore: list[tuple[Path, int]] = []
        self.replacements = _build_replacements(
            self.root,
            sandbox_token=f"<SANDBOX:{scenario}>",
            plugin_root=self.plugin_root,
            plugin_token=plugin_token,
        )

    def __enter__(self) -> FixtureSandbox:
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()

    def close(self) -> None:
        for path, mode in reversed(self._chmod_restore):
            try:
                if path.exists():
                    os.chmod(path, mode)
            except OSError:
                pass
        self._chmod_restore.clear()
        self._temp.cleanup()

    def chmod_guarded(self, path: Path, mode: int) -> None:
        original_mode = stat.S_IMODE(path.lstat().st_mode)
        self._chmod_restore.append((path, original_mode))
        os.chmod(path, mode)

    def write_input_json(self, filename: str, payload: dict[str, Any]) -> Path:
        target = self.inputs / filename
        target.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        return target

    def result_json(self, nid: str, criteria: list[str]) -> Path:
        return self.write_input_json(
            f"{nid}-result.json",
            {
                "schema": "agent-result-v1",
                "task": nid,
                "outcome": "implemented",
                "changed_files": [f"work/{nid}.txt"],
                "checks": [{"command": "python3 -m unittest", "result": "passed"}],
                "acceptance_evidence": [
                    {"criterion": criterion, "result": "passed", "reference": f"evidence/{criterion}.txt"}
                    for criterion in criteria
                ],
                "discovered_risks": [],
                "suggested_graph_changes": [],
            },
        )

    def audit_json(self, nid: str, result: str = "pass") -> Path:
        return self.write_input_json(
            f"{nid}-audit.json",
            {
                "schema": "audit-result-v1",
                "target": nid,
                "result": result,
                "checks": [
                    {
                        "id": f"CHECK-{nid}",
                        "result": "passed" if result == "pass" else "failed",
                        "evidence": [f"evidence/{nid}.txt"],
                    }
                ],
                "affected_claims": [nid],
                "recommended_action": "advance" if result == "pass" else "replan",
            },
        )

    def git(self, cwd: Path, *args: str, extra_env: dict[str, str] | None = None) -> str:
        if GIT is None:
            raise RuntimeError("git executable is required for Git fixtures")
        env = dict(self.env)
        if extra_env:
            env.update(extra_env)
        cmd = [
            GIT,
            "-C",
            str(cwd),
            "-c",
            "user.name=Fixture",
            "-c",
            "user.email=fixture@example.invalid",
            "-c",
            "commit.gpgsign=false",
            "-c",
            "maintenance.auto=false",
            "-c",
            "gc.auto=0",
            *args,
        ]
        completed = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=30)
        if completed.returncode != 0:
            raise RuntimeError(f"git {' '.join(args)} failed ({completed.returncode}): {completed.stdout}{completed.stderr}")
        return completed.stdout.strip()

    def init_git_repo(
        self,
        root: Path,
        *,
        branch: str = "main",
        seed_text: str = "fixture repository seed\n",
        commit_message: str = "Initial fixture commit",
        fixed_date: str | None = None,
    ) -> str:
        root.mkdir(parents=True, exist_ok=True)
        self.git(root, "init", "--quiet", "-b", branch)
        (root / "README.md").write_text(seed_text, encoding="utf-8")
        self.git(root, "add", "README.md")
        extra_env = (
            {"GIT_AUTHOR_DATE": fixed_date, "GIT_COMMITTER_DATE": fixed_date}
            if fixed_date is not None
            else None
        )
        self.git(root, "commit", "--quiet", "-m", commit_message, extra_env=extra_env)
        return self.git(root, "rev-parse", "HEAD")

    def add_worktree(self, main_repo: Path, dest: Path, branch: str) -> Path:
        self.git(main_repo, "worktree", "add", "--quiet", "-b", branch, str(dest))
        return dest

    def cli(
        self,
        project_root: Path,
        *args: str,
        expect_exit: int | None = 0,
    ) -> dict[str, Any]:
        cmd = [sys.executable, "-B", str(self.cli_script), *args, "--project", str(project_root), "--json"]
        completed = subprocess.run(cmd, cwd=self.work, env=self.env, capture_output=True, text=True, timeout=45)
        parsed = _safe_json(completed.stdout)
        if expect_exit is not None and completed.returncode != expect_exit:
            raise RuntimeError(
                f"CLI {' '.join(args)} exited {completed.returncode} (expected {expect_exit}): "
                f"stdout={completed.stdout!r} stderr={completed.stderr!r}"
            )
        redacted_cmd = ["python3", "-B", *redact([str(self.cli_script), *args, "--project", str(project_root), "--json"], self.replacements)]
        return {
            "command": redacted_cmd,
            "exit_code": completed.returncode,
            "json": redact(parsed, self.replacements) if parsed is not None else None,
            "stdout_redacted": None if parsed is not None else _redact_string(completed.stdout.strip(), self.replacements),
            "stderr_redacted": _redact_string(completed.stderr.strip(), self.replacements) if completed.stderr.strip() else "",
        }

    def create_plan(self, root: Path, *, plan_path: Path | None = None, actor: str = "planner") -> dict[str, Any]:
        return self.cli(
            root,
            "create",
            "--mode",
            "greenfield",
            "--actor",
            actor,
            "--plan",
            str(plan_path or (self.assets / "example-plan.json")),
            expect_exit=0,
        )

    def take_and_pause_handoff(
        self,
        root: Path,
        *,
        node: str = TASK_ID,
        actor: str = "worker",
        reason: str = "Pause in handoff mode for inventory baseline",
    ) -> tuple[dict[str, Any], str]:
        self.cli(root, "take", "--node", node, "--actor", actor, expect_exit=0)
        paused = self.cli(
            root,
            "pause",
            "--node",
            node,
            "--actor",
            actor,
            "--reason",
            reason,
            "--mode",
            "handoff",
            "--handoff",
            str(self.assets / "example-handoff-draft.json"),
            expect_exit=0,
        )
        handoff_id = paused["json"]["handoff"]["id"]
        return paused, handoff_id

    def complete_and_audit_node(self, root: Path, nid: str, criteria: list[str], *, actor: str = "worker") -> None:
        self.cli(root, "take", "--node", nid, "--actor", actor, expect_exit=0)
        self.cli(
            root,
            "update",
            "--node",
            nid,
            "--actor",
            actor,
            "--status",
            "implemented",
            "--result",
            str(self.result_json(nid, criteria)),
            expect_exit=0,
        )
        self.cli(
            root,
            "audit",
            "--node",
            nid,
            "--actor",
            "auditor",
            "--result",
            "pass",
            "--evidence",
            str(self.audit_json(nid)),
            expect_exit=0,
        )

    def complete_all_nodes_and_close(self, root: Path) -> dict[str, Any]:
        self.complete_and_audit_node(root, "RESEARCH-101", ["AC-101-01"])
        self.complete_and_audit_node(root, "CONTRACT-102", ["AC-102-01"])
        self.complete_and_audit_node(root, "TASK-201", ["AC-201-01", "AC-201-02"])
        self.complete_and_audit_node(root, "GATE-290", ["AC-290-01"], actor="audit-worker")
        self.cli(
            root,
            "audit",
            "--node",
            "OUTCOME-010",
            "--actor",
            "auditor",
            "--result",
            "pass",
            "--evidence",
            str(self.audit_json("OUTCOME-010")),
            expect_exit=0,
        )
        self.cli(
            root,
            "audit",
            "--node",
            "INTENT-001",
            "--actor",
            "owner",
            "--result",
            "pass",
            "--evidence",
            str(self.audit_json("INTENT-001")),
            expect_exit=0,
        )
        return self.cli(root, "close", "--actor", "owner", expect_exit=0)

    def snapshot_state(
        self,
        *,
        git_repos: dict[str, Path] | None = None,
        project_roots: dict[str, Path] | None = None,
    ) -> dict[str, Any]:
        listing, hashes = _snapshot_tree(self.work)
        git_state = {
            name: _git_registered_roots(repo, self.env, self.replacements)
            for name, repo in sorted((git_repos or {}).items())
        }
        task_state = {
            name: _read_task_state_summary(path, self.replacements)
            for name, path in sorted((project_roots or {}).items())
        }
        state_listing, _ = _snapshot_tree(self.state_home)
        return {
            "directory_listing": listing,
            "content_hashes": hashes,
            "git_registered_roots": git_state,
            "task_states": task_state,
            "private_state_entries": sorted(state_listing),
        }

    def inspected_cli(
        self,
        project_root: Path,
        *args: str,
        expect_exit: int | None = 0,
        git_repos: dict[str, Path] | None = None,
        project_roots: dict[str, Path] | None = None,
    ) -> dict[str, Any]:
        before = self.snapshot_state(git_repos=git_repos, project_roots=project_roots)
        call = self.cli(project_root, *args, expect_exit=expect_exit)
        after = self.snapshot_state(git_repos=git_repos, project_roots=project_roots)
        diff = _diff_snapshots(before, after)
        return {
            **call,
            "before_summary": {
                "entry_count": len(before["directory_listing"]),
                "file_count": len(before["content_hashes"]),
                "directory_listing_sha256": _canonical_digest(before["directory_listing"]),
                "content_hashes_sha256": _canonical_digest(before["content_hashes"]),
                "git_registered_roots": before["git_registered_roots"],
                "task_states": {
                    k: {
                        "root_status": v.get("root_status"),
                        "plan_id": v.get("plan_id"),
                        "lifecycle_status": v.get("lifecycle_status"),
                        "graph_version": v.get("graph_version"),
                        "unfinished_primary_ids": [t["id"] for t in v.get("unfinished_primary", [])],
                    }
                    for k, v in before["task_states"].items()
                },
                "private_state_entries": before["private_state_entries"],
            },
            "after_summary": {
                "entry_count": len(after["directory_listing"]),
                "file_count": len(after["content_hashes"]),
                "directory_listing_sha256": _canonical_digest(after["directory_listing"]),
                "content_hashes_sha256": _canonical_digest(after["content_hashes"]),
                "git_registered_roots": after["git_registered_roots"],
                "task_states": {
                    k: {
                        "root_status": v.get("root_status"),
                        "plan_id": v.get("plan_id"),
                        "lifecycle_status": v.get("lifecycle_status"),
                        "graph_version": v.get("graph_version"),
                        "unfinished_primary_ids": [t["id"] for t in v.get("unfinished_primary", [])],
                    }
                    for k, v in after["task_states"].items()
                },
                "private_state_entries": after["private_state_entries"],
            },
            "before_after_diff": diff,
            "private_state_changed": before["private_state_entries"] != after["private_state_entries"],
        }

    def save_raw_identity_observation(self, root: Path, filename: str) -> tuple[Path | None, dict[str, Any] | None]:
        if not self.supports_identity:
            return None, None
        cmd = [sys.executable, "-B", str(self.cli_script), "inspect", "--identity", "--project", str(root), "--json"]
        completed = subprocess.run(cmd, cwd=self.work, env=self.env, capture_output=True, text=True, timeout=30)
        if completed.returncode != 0:
            raise RuntimeError(f"inspect --identity failed: {completed.stdout}{completed.stderr}")
        raw = json.loads(completed.stdout)
        prior_path = self.inputs / filename
        prior_path.write_text(json.dumps(raw), encoding="utf-8")
        return prior_path, redact(raw, self.replacements)


def _run_abc_core(plugin_root: Path, plugin_token: str) -> dict[str, Any]:
    with FixtureSandbox("abc-core", plugin_root, plugin_token) as box:
        repo_b = box.work / "B"
        wt_a = box.work / "A"
        wt_c = box.work / "C"
        box.init_git_repo(repo_b, branch="main")
        box.add_worktree(repo_b, wt_a, "wt-a")
        box.create_plan(wt_a)
        _, handoff_id = box.take_and_pause_handoff(wt_a)

        roots_before = {"A": wt_a, "B": repo_b}
        repos = {"main": repo_b}

        a_validate = box.inspected_cli(wt_a, "validate", git_repos=repos, project_roots=roots_before)
        a_lifecycle = box.inspected_cli(wt_a, "lifecycle", git_repos=repos, project_roots=roots_before)
        a_paused = box.inspected_cli(wt_a, "inspect", "--paused", git_repos=repos, project_roots=roots_before)
        prior_a_path, prior_a_obs = box.save_raw_identity_observation(wt_a, "prior-a.json")

        b_lifecycle = box.inspected_cli(repo_b, "lifecycle", git_repos=repos, project_roots=roots_before)
        b_preview = box.inspected_cli(
            repo_b,
            "new-intent",
            "--plan",
            str(box.assets / "example-plan.json"),
            "--actor",
            "planner",
            "--reason",
            "Check whether main worktree B surfaces linked worktree A",
            "--mode",
            "greenfield",
            "--preview",
            git_repos=repos,
            project_roots=roots_before,
        )

        # Move linked worktree A -> C via Git.
        box.git(repo_b, "worktree", "move", str(wt_a), str(wt_c))
        roots_after = {"A": wt_a, "B": repo_b, "C": wt_c}

        # Keep #58 separate: inspect A only with lifecycle (and identity when available), never history.
        a_after_move_lifecycle = box.inspected_cli(wt_a, "lifecycle", git_repos=repos, project_roots=roots_after)
        a_after_move_identity = (
            box.inspected_cli(wt_a, "inspect", "--identity", git_repos=repos, project_roots=roots_after)
            if box.supports_identity
            else None
        )
        c_validate = box.inspected_cli(wt_c, "validate", git_repos=repos, project_roots=roots_after)
        c_lifecycle = box.inspected_cli(wt_c, "lifecycle", git_repos=repos, project_roots=roots_after)
        c_paused = box.inspected_cli(wt_c, "inspect", "--paused", git_repos=repos, project_roots=roots_after)
        c_identity_decision = (
            box.inspected_cli(
                wt_c,
                "inspect",
                "--identity",
                "--prior",
                str(prior_a_path),
                git_repos=repos,
                project_roots=roots_after,
            )
            if box.supports_identity and prior_a_path is not None
            else None
        )

        preview_json = b_preview["json"] or {}
        b_warnings = preview_json.get("warnings") or []
        b_transition = preview_json.get("transition") or []
        b_action = b_transition[0] if b_transition else None
        c_paused_items = (c_lifecycle["json"] or {}).get("paused") or []
        c_handoff_id = c_paused_items[0].get("handoff_id") if c_paused_items else None

    # Isolate the destructive resume check at C in its own fresh sandbox.
    with FixtureSandbox("abc-resume-at-c", plugin_root, plugin_token) as resume_box:
        repo_b2 = resume_box.work / "B"
        wt_a2 = resume_box.work / "A"
        wt_c2 = resume_box.work / "C"
        resume_box.init_git_repo(repo_b2, branch="main")
        resume_box.add_worktree(repo_b2, wt_a2, "wt-a")
        resume_box.create_plan(wt_a2)
        _, resume_handoff_id = resume_box.take_and_pause_handoff(wt_a2)
        resume_box.git(repo_b2, "worktree", "move", str(wt_a2), str(wt_c2))
        c_resume = resume_box.cli(
            wt_c2,
            "resume",
            "--node",
            TASK_ID,
            "--actor",
            "next-worker",
            "--handoff",
            resume_handoff_id,
            expect_exit=0,
        )
        c_validate_after_resume = resume_box.inspected_cli(
            wt_c2,
            "validate",
            git_repos={"main": repo_b2},
            project_roots={"A": wt_a2, "B": repo_b2, "C": wt_c2},
        )

    return {
        "handoff_id": handoff_id,
        "a_before_move": {
            "validate": a_validate,
            "lifecycle": a_lifecycle,
            "paused": a_paused,
            "identity_observation": prior_a_obs,
        },
        "b_without_supplying_a": {
            "lifecycle": b_lifecycle,
            "new_intent_preview": b_preview,
            "observed_current": (b_lifecycle["json"] or {}).get("current"),
            "observed_preview_transition": b_transition,
            "observed_preview_action": b_action,
            "observed_preview_warnings": b_warnings,
            "revealed_a": (b_lifecycle["json"] or {}).get("current") is not None or bool(b_warnings),
        },
        "after_move_a_to_c": {
            "a_lifecycle": a_after_move_lifecycle,
            "a_identity": a_after_move_identity,
            "a_still_absent": not a_after_move_lifecycle["before_after_diff"]["changed"]
            and a_after_move_lifecycle["after_summary"]["task_states"]["A"]["root_status"] == "absent",
            "c_validate": c_validate,
            "c_lifecycle": c_lifecycle,
            "c_paused": c_paused,
            "c_identity_decision": c_identity_decision,
            "c_retained_same_handoff": c_handoff_id == handoff_id,
        },
        "isolated_resume_validation_at_c": {
            "handoff_id": resume_handoff_id,
            "resume": c_resume,
            "accepted": (c_resume["json"] or {}).get("status") == "resumed",
            "validate_after_resume": c_validate_after_resume,
        },
        "baseline_omission_vs_intended": {
            "baseline_observed": (
                "Main worktree B reported lifecycle current=null and new-intent --preview recommended create "
                "with zero warnings; moving A to C preserved the valid paused handoff at C while A became absent."
            ),
            "intended_inventory_behavior_50_ac1": (
                "From B, a per-user inventory should surface C/A's paused RESEARCH-101 task and handoff without "
                "supplying A's path, warn before creating a matching intent, and surface C for review after the move."
            ),
            "candidate_acceptance_status": "not_implemented_in_60_baseline_only",
        },
    }


def _run_one_git_trial(plugin_root: Path, plugin_token: str, index: int) -> dict[str, Any]:
    with FixtureSandbox(f"git-trial-{index}", plugin_root, plugin_token) as box:
        repo_b = box.work / "B"
        wt_a = box.work / "A"
        box.init_git_repo(repo_b, branch="main", seed_text=f"git trial {index}\n")
        box.add_worktree(repo_b, wt_a, f"wt-trial-{index}")
        box.create_plan(wt_a)
        _, handoff_id = box.take_and_pause_handoff(wt_a)
        roots = {"A": wt_a, "B": repo_b}
        repos = {"main": repo_b}
        b_lifecycle = box.inspected_cli(repo_b, "lifecycle", git_repos=repos, project_roots=roots)
        b_preview = box.inspected_cli(
            repo_b,
            "new-intent",
            "--plan",
            str(box.assets / "example-plan.json"),
            "--actor",
            "planner",
            "--reason",
            f"Git trial {index} preview",
            "--mode",
            "greenfield",
            "--preview",
            git_repos=repos,
            project_roots=roots,
        )
        preview_json = b_preview["json"] or {}
        warnings = preview_json.get("warnings") or []
        transition = preview_json.get("transition") or []
        action = transition[0] if transition else None
        return {
            "trial": index,
            "handoff_id": handoff_id,
            "b_current": (b_lifecycle["json"] or {}).get("current"),
            "b_preview_transition": transition,
            "b_preview_action": action,
            "b_preview_warnings": warnings,
            "b_revealed_a": (b_lifecycle["json"] or {}).get("current") is not None,
            "b_warned_before_create": bool(warnings),
            "readonly_diff_changed": b_lifecycle["before_after_diff"]["changed"]
            or b_preview["before_after_diff"]["changed"],
        }


def _run_git_trials(plugin_root: Path, plugin_token: str, trials: int, *, workers: int = 1) -> dict[str, Any]:
    indices = list(range(1, trials + 1))
    if workers > 1 and trials > 1:
        with ThreadPoolExecutor(max_workers=min(workers, trials)) as pool:
            records = list(pool.map(lambda idx: _run_one_git_trial(plugin_root, plugin_token, idx), indices))
    else:
        records = [_run_one_git_trial(plugin_root, plugin_token, idx) for idx in indices]
    return {
        "trials_run": len(records),
        "b_revealed_a_count": sum(1 for r in records if r["b_revealed_a"]),
        "b_warned_before_create_count": sum(1 for r in records if r["b_warned_before_create"]),
        "readonly_mutation_count": sum(1 for r in records if r["readonly_diff_changed"]),
        "trials": records,
    }


def _run_git_reused_path_control(plugin_root: Path, plugin_token: str) -> dict[str, Any]:
    # Sub-control A: new independent repo at A reusing A's name, branch, and commit content
    # (distinct commit object), even if old .pyramid metadata is placed at A.
    with FixtureSandbox("git-reused-path-stale", plugin_root, plugin_token) as box:
        repo_b = box.work / "B"
        wt_a = box.work / "A"
        wt_c = box.work / "C"
        orig_head = box.init_git_repo(repo_b, branch="main", seed_text="shared repo seed\n", commit_message="Seed commit")
        box.add_worktree(repo_b, wt_a, "wt-a")
        box.create_plan(wt_a)
        _, handoff_id = box.take_and_pause_handoff(wt_a)
        prior_a_path, _ = box.save_raw_identity_observation(wt_a, "prior-a.json")
        box.git(repo_b, "worktree", "move", str(wt_a), str(wt_c))

        reused_head = box.init_git_repo(
            wt_a,
            branch="wt-a",
            seed_text="shared repo seed\n",
            commit_message="Seed commit",
            fixed_date="2026-12-21T00:00:00+00:00",
        )
        shutil.copytree(wt_c / ".pyramid", wt_a / ".pyramid", symlinks=True)
        resume_copied = box.cli(
            wt_a,
            "resume",
            "--node",
            TASK_ID,
            "--actor",
            "next-worker",
            "--handoff",
            handoff_id,
            expect_exit=0,
        )
        identity_copied = (
            box.inspected_cli(
                wt_a,
                "inspect",
                "--identity",
                "--prior",
                str(prior_a_path),
                "--candidate",
                str(wt_c),
                git_repos={"main": repo_b, "reused_A": wt_a},
                project_roots={"A": wt_a, "B": repo_b, "C": wt_c},
            )
            if box.supports_identity and prior_a_path is not None
            else None
        )
        stale_outcome = {
            "original_head": orig_head,
            "reused_repo_head": reused_head,
            "same_branch": "wt-a",
            "handoff_id": handoff_id,
            "resume_status": (resume_copied["json"] or {}).get("status"),
            "drift": (resume_copied["json"] or {}).get("drift"),
            "rejected_old_handoff": (resume_copied["json"] or {}).get("status") == "stale-handoff",
            "identity_decision": identity_copied["json"] if identity_copied else None,
        }

    # Sub-control B: new independent repo at A reusing A's name, branch, and exact commit SHA
    # (deterministic author/committer timestamp), initialized as a fresh Pyramid project.
    with FixtureSandbox("git-reused-path-same-sha", plugin_root, plugin_token) as box:
        repo_b = box.work / "B"
        wt_a = box.work / "A"
        wt_c = box.work / "C"
        orig_head = box.init_git_repo(
            repo_b,
            branch="main",
            seed_text="exact commit seed\n",
            commit_message="Deterministic seed commit",
            fixed_date=FIXED_COMMIT_DATE,
        )
        box.add_worktree(repo_b, wt_a, "wt-a")
        box.create_plan(wt_a)
        _, old_handoff_id = box.take_and_pause_handoff(wt_a)
        prior_a_path, _ = box.save_raw_identity_observation(wt_a, "prior-a-same-sha.json")
        box.git(repo_b, "worktree", "move", str(wt_a), str(wt_c))

        reused_head = box.init_git_repo(
            wt_a,
            branch="wt-a",
            seed_text="exact commit seed\n",
            commit_message="Deterministic seed commit",
            fixed_date=FIXED_COMMIT_DATE,
        )
        box.create_plan(wt_a)
        _, new_handoff_id = box.take_and_pause_handoff(wt_a, actor="replacement-worker")
        resume_old = box.cli(
            wt_a,
            "resume",
            "--node",
            TASK_ID,
            "--actor",
            "next-worker",
            "--handoff",
            old_handoff_id,
            expect_exit=2,
        )
        identity_same_sha = (
            box.inspected_cli(
                wt_a,
                "inspect",
                "--identity",
                "--prior",
                str(prior_a_path),
                "--candidate",
                str(wt_c),
                git_repos={"main": repo_b, "reused_A": wt_a},
                project_roots={"A": wt_a, "B": repo_b, "C": wt_c},
            )
            if box.supports_identity and prior_a_path is not None
            else None
        )
        same_sha_outcome = {
            "original_head": orig_head,
            "reused_repo_head": reused_head,
            "exact_commit_sha_reused": orig_head == reused_head,
            "same_branch": "wt-a",
            "old_handoff_id": old_handoff_id,
            "new_handoff_id": new_handoff_id,
            "resume_exit_code": resume_old["exit_code"],
            "resume_error": (resume_old["json"] or {}).get("error"),
            "rejected_old_handoff": resume_old["exit_code"] == 2,
            "identity_decision": identity_same_sha["json"] if identity_same_sha else None,
        }

    return {
        "independent_repo_with_copied_metadata": stale_outcome,
        "independent_repo_exact_name_branch_commit_sha": same_sha_outcome,
        "all_rejected_old_handoff": stale_outcome["rejected_old_handoff"] and same_sha_outcome["rejected_old_handoff"],
    }


def _run_non_git_trials(plugin_root: Path, plugin_token: str, trials: int) -> dict[str, Any]:
    records: list[dict[str, Any]] = []
    for index in range(1, trials + 1):
        with FixtureSandbox(f"non-git-trial-{index}", plugin_root, plugin_token) as box:
            orig = box.work / "orig"
            copy_dir = box.work / "exact-copy"
            orig.mkdir()
            box.create_plan(orig)
            _, handoff_id = box.take_and_pause_handoff(orig)
            prior_orig_path, _ = box.save_raw_identity_observation(orig, f"prior-orig-{index}.json")
            shutil.copytree(orig, copy_dir, symlinks=True)

            roots = {"orig": orig, "exact_copy": copy_dir}
            copy_validate = box.inspected_cli(copy_dir, "validate", project_roots=roots)
            copy_identity = (
                box.inspected_cli(
                    copy_dir,
                    "inspect",
                    "--identity",
                    "--prior",
                    str(prior_orig_path),
                    project_roots=roots,
                )
                if box.supports_identity and prior_orig_path is not None
                else None
            )
            resume = box.cli(
                copy_dir,
                "resume",
                "--node",
                TASK_ID,
                "--actor",
                "copy-worker",
                "--handoff",
                handoff_id,
                expect_exit=0,
            )
            orig_after = box.inspected_cli(orig, "lifecycle", project_roots=roots)
            records.append(
                {
                    "trial": index,
                    "handoff_id": handoff_id,
                    "copy_valid_before_resume": (copy_validate["json"] or {}).get("valid"),
                    "copy_resume_exit_code": resume["exit_code"],
                    "copy_resume_status": (resume["json"] or {}).get("status"),
                    "accepted_original_handoff": (resume["json"] or {}).get("status") == "resumed",
                    "original_still_paused": bool((orig_after["json"] or {}).get("paused")),
                    "readonly_diff_changed": copy_validate["before_after_diff"]["changed"]
                    or orig_after["before_after_diff"]["changed"]
                    or (bool(copy_identity) and copy_identity["before_after_diff"]["changed"]),
                    "identity_decision_before_resume": (
                        {
                            "relation": copy_identity["json"].get("relation"),
                            "reasons": copy_identity["json"].get("reasons"),
                            "successor": copy_identity["json"].get("successor"),
                        }
                        if copy_identity and copy_identity.get("json")
                        else None
                    ),
                }
            )
    return {
        "trials_run": len(records),
        "exact_copy_accepted_handoff_count": sum(1 for r in records if r["accepted_original_handoff"]),
        "original_remained_paused_count": sum(1 for r in records if r["original_still_paused"]),
        "readonly_mutation_count": sum(1 for r in records if r["readonly_diff_changed"]),
        "conclusion": "handoff_acceptance_alone_cannot_establish_identity",
        "trials": records,
    }


def _inventory_entry(
    *,
    fixture_id: str,
    classification: str,
    expected_attention: bool,
    expected_diagnosis: str,
    summary: str,
    isolated_sandbox: str,
    checks: dict[str, Any],
    task_snapshot: dict[str, Any],
    filesystem_snapshot: dict[str, Any] | None = None,
    identity_observation: dict[str, Any] | None = None,
    identity_decision: dict[str, Any] | None = None,
    notes: list[str] | None = None,
) -> dict[str, Any]:
    if classification not in EXPECTED_CLASSIFICATIONS:
        raise ValueError(f"Unsupported classification: {classification}")
    any_readonly_mutation = any(
        check.get("before_after_diff", {}).get("changed", False)
        for check in checks.values()
        if isinstance(check, dict) and "before_after_diff" in check
    )
    any_private_state_mutation = any(
        check.get("private_state_changed", False)
        for check in checks.values()
        if isinstance(check, dict) and "private_state_changed" in check
    )
    fs_record = None
    if filesystem_snapshot is not None:
        fs_record = {
            "directory_listing": filesystem_snapshot["directory_listing"],
            "content_hashes": filesystem_snapshot["content_hashes"],
            "git_registered_roots": filesystem_snapshot["git_registered_roots"],
        }
    return {
        "fixture_id": fixture_id,
        "expected_classification": classification,
        "expected_attention": expected_attention,
        "expected_diagnosis": expected_diagnosis,
        "summary": summary,
        "isolated_sandbox": isolated_sandbox,
        "readonly_mutation_detected": any_readonly_mutation,
        "private_state_mutation_detected": any_private_state_mutation,
        "task_snapshot": task_snapshot,
        "filesystem_snapshot": fs_record,
        "checks": checks,
        "identity_observation": identity_observation,
        "identity_decision": identity_decision,
        "notes": notes or [],
    }


def _run_inventory_matrix(plugin_root: Path, plugin_token: str) -> dict[str, Any]:
    entries: list[dict[str, Any]] = []

    # 1 & 2. Linked worktree moved A -> C (live) + main worktree B (outside_scope).
    with FixtureSandbox("matrix-linked-move", plugin_root, plugin_token) as box:
        repo_b = box.work / "B"
        wt_a = box.work / "A"
        wt_c = box.work / "C"
        box.init_git_repo(repo_b, branch="main")
        box.add_worktree(repo_b, wt_a, "wt-a")
        box.create_plan(wt_a)
        box.take_and_pause_handoff(wt_a)
        prior_a, _ = box.save_raw_identity_observation(wt_a, "prior-a.json")
        box.git(repo_b, "worktree", "move", str(wt_a), str(wt_c))
        repos = {"main": repo_b}
        roots = {"A": wt_a, "B": repo_b, "C": wt_c}
        c_val = box.inspected_cli(wt_c, "validate", git_repos=repos, project_roots=roots)
        c_life = box.inspected_cli(wt_c, "lifecycle", git_repos=repos, project_roots=roots)
        c_id = (
            box.inspected_cli(wt_c, "inspect", "--identity", git_repos=repos, project_roots=roots)
            if box.supports_identity
            else None
        )
        c_dec = (
            box.inspected_cli(wt_c, "inspect", "--identity", "--prior", str(prior_a), git_repos=repos, project_roots=roots)
            if box.supports_identity and prior_a is not None
            else None
        )
        b_life = box.inspected_cli(repo_b, "lifecycle", git_repos=repos, project_roots=roots)
        b_id = (
            box.inspected_cli(repo_b, "inspect", "--identity", git_repos=repos, project_roots=roots)
            if box.supports_identity
            else None
        )
        snap = box.snapshot_state(git_repos=repos, project_roots=roots)
        entries.append(
            _inventory_entry(
                fixture_id="linked-worktree-moved-c",
                classification="live",
                expected_attention=True,
                expected_diagnosis="active_paused_handoff_relocated",
                summary="Linked worktree A moved to C with paused RESEARCH-101 in handoff mode on PLAN-001.",
                isolated_sandbox="matrix-linked-move",
                checks={
                    "validate": c_val,
                    "lifecycle": c_life,
                    **({"identity": c_id, "identity_decision": c_dec} if c_id and c_dec else {}),
                },
                task_snapshot=snap["task_states"]["C"],
                filesystem_snapshot=snap,
                identity_observation=c_id["json"] if c_id else None,
                identity_decision=c_dec["json"] if c_dec else None,
            )
        )
        entries.append(
            _inventory_entry(
                fixture_id="main-worktree-b",
                classification="outside_scope",
                expected_attention=False,
                expected_diagnosis="no_project_root",
                summary="Main Git worktree B with no .pyramid metadata; must not add an active intent.",
                isolated_sandbox="matrix-linked-move",
                checks={"lifecycle": b_life, **({"identity": b_id} if b_id else {})},
                task_snapshot=snap["task_states"]["B"],
                filesystem_snapshot=snap,
                identity_observation=b_id["json"] if b_id else None,
            )
        )

    # 3. Independent repo reusing A's path, branch and commit SHA with a fresh PLAN-001.
    with FixtureSandbox("matrix-reused-path", plugin_root, plugin_token) as box:
        repo_b = box.work / "B"
        wt_a = box.work / "A"
        wt_c = box.work / "C"
        box.init_git_repo(repo_b, branch="main", seed_text="reused path seed\n", fixed_date=FIXED_COMMIT_DATE)
        box.add_worktree(repo_b, wt_a, "wt-a")
        box.create_plan(wt_a)
        box.take_and_pause_handoff(wt_a)
        prior_a, _ = box.save_raw_identity_observation(wt_a, "prior-a.json")
        box.git(repo_b, "worktree", "move", str(wt_a), str(wt_c))
        box.init_git_repo(wt_a, branch="wt-a", seed_text="reused path seed\n", fixed_date=FIXED_COMMIT_DATE)
        box.create_plan(wt_a)
        box.take_and_pause_handoff(wt_a, actor="replacement-worker")
        repos = {"main": repo_b, "reused_A": wt_a}
        roots = {"A": wt_a, "B": repo_b, "C": wt_c}
        a_val = box.inspected_cli(wt_a, "validate", git_repos=repos, project_roots=roots)
        a_life = box.inspected_cli(wt_a, "lifecycle", git_repos=repos, project_roots=roots)
        a_id = (
            box.inspected_cli(wt_a, "inspect", "--identity", git_repos=repos, project_roots=roots)
            if box.supports_identity
            else None
        )
        a_dec = (
            box.inspected_cli(
                wt_a, "inspect", "--identity", "--prior", str(prior_a), "--candidate", str(wt_c),
                git_repos=repos, project_roots=roots,
            )
            if box.supports_identity and prior_a is not None
            else None
        )
        snap = box.snapshot_state(git_repos=repos, project_roots=roots)
        entries.append(
            _inventory_entry(
                fixture_id="reused-path-independent-repo",
                classification="live",
                expected_attention=True,
                expected_diagnosis="separate_instance_reused_path",
                summary="Independent Git repo at old path A with same branch/commit SHA and fresh PLAN-001; separate from C.",
                isolated_sandbox="matrix-reused-path",
                checks={
                    "validate": a_val,
                    "lifecycle": a_life,
                    **({"identity": a_id, "identity_decision": a_dec} if a_id and a_dec else {}),
                },
                task_snapshot=snap["task_states"]["A"],
                filesystem_snapshot=snap,
                identity_observation=a_id["json"] if a_id else None,
                identity_decision=a_dec["json"] if a_dec else None,
            )
        )

    # 4 & 5. Non-Git original (live) + Non-Git exact copy after original removed (uncertain).
    with FixtureSandbox("matrix-non-git-original", plugin_root, plugin_token) as box:
        orig = box.work / "non-git-orig"
        orig.mkdir()
        box.create_plan(orig)
        box.take_and_pause_handoff(orig)
        roots = {"orig": orig}
        val = box.inspected_cli(orig, "validate", project_roots=roots)
        life = box.inspected_cli(orig, "lifecycle", project_roots=roots)
        obs = box.inspected_cli(orig, "inspect", "--identity", project_roots=roots) if box.supports_identity else None
        snap = box.snapshot_state(project_roots=roots)
        entries.append(
            _inventory_entry(
                fixture_id="non-git-original",
                classification="live",
                expected_attention=True,
                expected_diagnosis="active_paused_handoff_non_git",
                summary="Non-Git project with paused RESEARCH-101 in handoff mode.",
                isolated_sandbox="matrix-non-git-original",
                checks={"validate": val, "lifecycle": life, **({"identity": obs} if obs else {})},
                task_snapshot=snap["task_states"]["orig"],
                filesystem_snapshot=snap,
                identity_observation=obs["json"] if obs else None,
            )
        )

    with FixtureSandbox("matrix-non-git-copy-orphan-source", plugin_root, plugin_token) as box:
        orig = box.work / "non-git-orig"
        copy_dir = box.work / "non-git-exact-copy"
        orig.mkdir()
        box.create_plan(orig)
        box.take_and_pause_handoff(orig)
        prior_orig, _ = box.save_raw_identity_observation(orig, "prior-non-git.json")
        shutil.copytree(orig, copy_dir, symlinks=True)
        shutil.rmtree(orig)
        roots = {"orig": orig, "copy": copy_dir}
        val = box.inspected_cli(copy_dir, "validate", project_roots=roots)
        life = box.inspected_cli(copy_dir, "lifecycle", project_roots=roots)
        obs = box.inspected_cli(copy_dir, "inspect", "--identity", project_roots=roots) if box.supports_identity else None
        dec = (
            box.inspected_cli(copy_dir, "inspect", "--identity", "--prior", str(prior_orig), project_roots=roots)
            if box.supports_identity and prior_orig is not None
            else None
        )
        snap = box.snapshot_state(project_roots=roots)
        entries.append(
            _inventory_entry(
                fixture_id="non-git-exact-copy-after-original-removed",
                classification="uncertain",
                expected_attention=True,
                expected_diagnosis="ambiguous_copy_requires_review",
                summary="Byte-for-byte non-Git copy whose original root was removed; handoff validates but provenance is uncertain.",
                isolated_sandbox="matrix-non-git-copy-orphan-source",
                checks={
                    "validate": val,
                    "lifecycle": life,
                    **({"identity": obs, "identity_decision": dec} if obs and dec else {}),
                },
                task_snapshot=snap["task_states"]["copy"],
                filesystem_snapshot=snap,
                identity_observation=obs["json"] if obs else None,
                identity_decision=dec["json"] if dec else None,
            )
        )

    # 6. Second unrelated plan with the same plan_id (PLAN-001).
    with FixtureSandbox("matrix-same-plan-id", plugin_root, plugin_token) as box:
        first = box.work / "project-first"
        second = box.work / "project-unrelated-same-id"
        first.mkdir()
        second.mkdir()
        box.create_plan(first)
        box.take_and_pause_handoff(first)
        prior_first, _ = box.save_raw_identity_observation(first, "prior-first.json")

        unrelated_plan = json.loads((box.assets / "example-plan.json").read_text(encoding="utf-8"))
        unrelated_plan["title"] = "Unrelated Service With Same PLAN-001 Identifier"
        unrelated_plan["intent"]["statement"] = "Independent project reusing PLAN-001 must remain separate."
        unrelated_plan_file = box.write_input_json("unrelated-plan.json", unrelated_plan)
        box.create_plan(second, plan_path=unrelated_plan_file, actor="other-planner")
        box.cli(second, "take", "--node", TASK_ID, "--actor", "other-worker", expect_exit=0)

        roots = {"first": first, "second": second}
        val = box.inspected_cli(second, "validate", project_roots=roots)
        life = box.inspected_cli(second, "lifecycle", project_roots=roots)
        obs = box.inspected_cli(second, "inspect", "--identity", project_roots=roots) if box.supports_identity else None
        dec = (
            box.inspected_cli(second, "inspect", "--identity", "--prior", str(prior_first), project_roots=roots)
            if box.supports_identity and prior_first is not None
            else None
        )
        snap = box.snapshot_state(project_roots=roots)
        entries.append(
            _inventory_entry(
                fixture_id="unrelated-same-plan-id",
                classification="live",
                expected_attention=True,
                expected_diagnosis="separate_unrelated_same_plan_id",
                summary="Second unrelated project reusing PLAN-001 with active claim by other-worker; must never merge by plan_id.",
                isolated_sandbox="matrix-same-plan-id",
                checks={
                    "validate": val,
                    "lifecycle": life,
                    **({"identity": obs, "identity_decision": dec} if obs and dec else {}),
                },
                task_snapshot=snap["task_states"]["second"],
                filesystem_snapshot=snap,
                identity_observation=obs["json"] if obs else None,
                identity_decision=dec["json"] if dec else None,
            )
        )

    # 7 & 8. Forked copy (original and diverged branch must both remain live and separate).
    with FixtureSandbox("matrix-forked-copy", plugin_root, plugin_token) as box:
        fork_a = box.work / "fork-original"
        fork_b = box.work / "fork-diverged"
        fork_a.mkdir()
        box.create_plan(fork_a)
        _, handoff_id = box.take_and_pause_handoff(fork_a)
        shutil.copytree(fork_a, fork_b, symlinks=True)

        # Diverge both copies independently after the copy point.
        box.cli(fork_a, "resume", "--node", TASK_ID, "--actor", "worker-a", "--handoff", handoff_id, expect_exit=0)
        box.cli(
            fork_a, "update", "--node", TASK_ID, "--actor", "worker-a", "--status", "at-risk",
            "--reason", "Fork A kept work in progress", expect_exit=0,
        )
        prior_fork_a, _ = box.save_raw_identity_observation(fork_a, "prior-fork-a.json")

        box.cli(fork_b, "resume", "--node", TASK_ID, "--actor", "worker-b", "--handoff", handoff_id, expect_exit=0)
        box.cli(
            fork_b, "update", "--node", TASK_ID, "--actor", "worker-b", "--status", "implemented",
            "--result", str(box.result_json(TASK_ID, ["AC-101-01"])), expect_exit=0,
        )
        box.cli(
            fork_b, "audit", "--node", TASK_ID, "--actor", "auditor", "--result", "pass",
            "--evidence", str(box.audit_json(TASK_ID)), expect_exit=0,
        )
        box.cli(fork_b, "take", "--node", "CONTRACT-102", "--actor", "worker-b", expect_exit=0)

        roots = {"fork_original": fork_a, "fork_diverged": fork_b}
        a_val = box.inspected_cli(fork_a, "validate", project_roots=roots)
        a_life = box.inspected_cli(fork_a, "lifecycle", project_roots=roots)
        a_obs = box.inspected_cli(fork_a, "inspect", "--identity", project_roots=roots) if box.supports_identity else None
        b_val = box.inspected_cli(fork_b, "validate", project_roots=roots)
        b_life = box.inspected_cli(fork_b, "lifecycle", project_roots=roots)
        b_obs = box.inspected_cli(fork_b, "inspect", "--identity", project_roots=roots) if box.supports_identity else None
        b_dec = (
            box.inspected_cli(fork_b, "inspect", "--identity", "--prior", str(prior_fork_a), project_roots=roots)
            if box.supports_identity and prior_fork_a is not None
            else None
        )
        snap = box.snapshot_state(project_roots=roots)
        entries.append(
            _inventory_entry(
                fixture_id="forked-copy-original",
                classification="live",
                expected_attention=True,
                expected_diagnosis="divergent_copy_side_a",
                summary="Original side of a forked copy with RESEARCH-101 working/at-risk under worker-a.",
                isolated_sandbox="matrix-forked-copy",
                checks={"validate": a_val, "lifecycle": a_life, **({"identity": a_obs} if a_obs else {})},
                task_snapshot=snap["task_states"]["fork_original"],
                filesystem_snapshot=snap,
                identity_observation=a_obs["json"] if a_obs else None,
            )
        )
        entries.append(
            _inventory_entry(
                fixture_id="forked-copy-diverged",
                classification="live",
                expected_attention=True,
                expected_diagnosis="divergent_copy_side_b",
                summary="Diverged copy that passed RESEARCH-101 and claimed CONTRACT-102; must stay visible and separate from side A.",
                isolated_sandbox="matrix-forked-copy",
                checks={
                    "validate": b_val,
                    "lifecycle": b_life,
                    **({"identity": b_obs, "identity_decision": b_dec} if b_obs and b_dec else {}),
                },
                task_snapshot=snap["task_states"]["fork_diverged"],
                filesystem_snapshot=snap,
                identity_observation=b_obs["json"] if b_obs else None,
                identity_decision=b_dec["json"] if b_dec else None,
            )
        )

    # 9. Deliberately removed root (isolated; never calls history to keep #58 separate).
    with FixtureSandbox("matrix-removed-root", plugin_root, plugin_token) as box:
        removed = box.work / "removed-project"
        removed.mkdir()
        box.create_plan(removed)
        _, handoff_id = box.take_and_pause_handoff(removed)
        before_removal_snapshot = box.snapshot_state(project_roots={"removed": removed})["task_states"]["removed"]
        prior_removed, prior_removed_obs = box.save_raw_identity_observation(removed, "prior-removed.json")
        shutil.rmtree(removed)

        roots = {"removed": removed}
        life = box.inspected_cli(removed, "lifecycle", project_roots=roots)
        obs = box.inspected_cli(removed, "inspect", "--identity", project_roots=roots) if box.supports_identity else None
        dec = (
            box.inspected_cli(removed, "inspect", "--identity", "--prior", str(prior_removed), project_roots=roots)
            if box.supports_identity and prior_removed is not None
            else None
        )
        snap = box.snapshot_state(project_roots=roots)
        entries.append(
            _inventory_entry(
                fixture_id="removed-root",
                classification="uncertain",
                expected_attention=True,
                expected_diagnosis="possible_orphan_missing_root",
                summary="Previously active project with paused RESEARCH-101 removed externally; keep last-known summary visible.",
                isolated_sandbox="matrix-removed-root",
                checks={
                    "lifecycle": life,
                    **({"identity": obs, "identity_decision": dec} if obs and dec else {}),
                },
                task_snapshot={
                    "current_on_disk": snap["task_states"]["removed"],
                    "last_known_before_removal": before_removal_snapshot,
                    "last_known_handoff_id": handoff_id,
                },
                filesystem_snapshot=snap,
                identity_observation=obs["json"] if obs else prior_removed_obs,
                identity_decision=dec["json"] if dec else None,
                notes=["Missing-root history command intentionally omitted here; tracked separately in #58."],
            )
        )

    # 10. Unavailable root (chmod 0o000 parent directory, isolated and restored in cleanup).
    with FixtureSandbox("matrix-unavailable-root", plugin_root, plugin_token) as box:
        gate_dir = box.work / "denied-parent"
        denied_project = gate_dir / "project"
        denied_project.mkdir(parents=True)
        box.create_plan(denied_project)
        _, handoff_id = box.take_and_pause_handoff(denied_project)
        before_deny_snapshot = box.snapshot_state(project_roots={"denied": denied_project})["task_states"]["denied"]
        prior_denied, prior_denied_obs = box.save_raw_identity_observation(denied_project, "prior-denied.json")
        box.chmod_guarded(gate_dir, 0o000)
        try:
            os.listdir(gate_dir)
            permission_enforced = False
        except PermissionError:
            permission_enforced = True

        roots = {"denied": denied_project}
        # On 5.3.0 and 571ac701, lifecycle may fail with PermissionError before reaching query logic; record exact result.
        life = box.inspected_cli(denied_project, "lifecycle", expect_exit=None, project_roots=roots)
        obs = (
            box.inspected_cli(denied_project, "inspect", "--identity", expect_exit=0, project_roots=roots)
            if box.supports_identity
            else None
        )
        dec = (
            box.inspected_cli(
                denied_project, "inspect", "--identity", "--prior", str(prior_denied), expect_exit=0, project_roots=roots
            )
            if box.supports_identity and prior_denied is not None
            else None
        )
        snap = box.snapshot_state(project_roots=roots)
        unavailable_notes = [
            "Parent directory permissions are restored to original mode on sandbox exit.",
            "Permission error alone must never classify the root as absent or orphan.",
            f"chmod 000 read-block verified in current process: {permission_enforced}",
        ]
        if not permission_enforced:
            unavailable_notes.append(
                "LIMITATION: chmod 000 did not block reads in the current process (e.g. running as root); "
                "unavailable-root behavior is unverified in this environment."
            )
        entries.append(
            _inventory_entry(
                fixture_id="unavailable-root",
                classification="uncertain",
                expected_attention=True,
                expected_diagnosis="unreachable_permission_denied",
                summary="Unreadable parent directory (chmod 000); must report uncertainty, never loss or ownership release.",
                isolated_sandbox="matrix-unavailable-root",
                checks={
                    "lifecycle": life,
                    **({"identity": obs, "identity_decision": dec} if obs and dec else {}),
                },
                task_snapshot={
                    "permission_enforced": permission_enforced,
                    "current_on_disk": snap["task_states"]["denied"],
                    "last_known_before_denied": before_deny_snapshot,
                    "last_known_handoff_id": handoff_id,
                },
                filesystem_snapshot=snap,
                identity_observation=obs["json"] if obs else prior_denied_obs,
                identity_decision=dec["json"] if dec else None,
                notes=unavailable_notes,
            )
        )

    # 11 & 12. Incomplete archive (historical) and its inner .pyramid/archives/<id> snapshot (outside_scope).
    with FixtureSandbox("matrix-incomplete-archive", plugin_root, plugin_token) as box:
        archived_root = box.work / "incomplete-archive"
        archived_root.mkdir()
        box.create_plan(archived_root)
        box.complete_and_audit_node(archived_root, "RESEARCH-101", ["AC-101-01"])
        archive_res = box.cli(
            archived_root,
            "archive",
            "--actor",
            "owner",
            "--reason",
            "Discontinued before all tasks completed",
            expect_exit=0,
        )
        archive_id = archive_res["json"]["archive_id"]
        archive_snapshot_dir = archived_root / ".pyramid" / "archives" / archive_id

        roots = {"archived_root": archived_root, "archive_snapshot": archive_snapshot_dir}
        val = box.inspected_cli(archived_root, "validate", project_roots=roots)
        life = box.inspected_cli(archived_root, "lifecycle", project_roots=roots)
        hist = box.inspected_cli(archived_root, "history", "--intent", PLAN_ID, project_roots=roots)
        obs = box.inspected_cli(archived_root, "inspect", "--identity", project_roots=roots) if box.supports_identity else None
        snap_life = box.inspected_cli(archive_snapshot_dir, "lifecycle", project_roots=roots)
        snap_obs = (
            box.inspected_cli(archive_snapshot_dir, "inspect", "--identity", project_roots=roots)
            if box.supports_identity
            else None
        )
        snap = box.snapshot_state(project_roots=roots)
        entries.append(
            _inventory_entry(
                fixture_id="incomplete-archive",
                classification="historical",
                expected_attention=False,
                expected_diagnosis="archived_incomplete_history",
                summary="Incomplete plan archived after resolving active claims; historical only with zero live intents.",
                isolated_sandbox="matrix-incomplete-archive",
                checks={
                    "validate": val,
                    "lifecycle": life,
                    "history_intent": hist,
                    **({"identity": obs} if obs else {}),
                },
                task_snapshot=snap["task_states"]["archived_root"],
                filesystem_snapshot=snap,
                identity_observation=obs["json"] if obs else None,
            )
        )
        entries.append(
            _inventory_entry(
                fixture_id="incomplete-archive-snapshot",
                classification="outside_scope",
                expected_attention=False,
                expected_diagnosis="archive_snapshot_directory",
                summary="Nested .pyramid/archives/<archive_id> snapshot directory; must add zero spurious live intents.",
                isolated_sandbox="matrix-incomplete-archive",
                checks={"lifecycle": snap_life, **({"identity": snap_obs} if snap_obs else {})},
                task_snapshot=snap["task_states"]["archive_snapshot"],
                filesystem_snapshot=snap,
                identity_observation=snap_obs["json"] if snap_obs else None,
            )
        )

    # 13. Completed plan with repeated closure cycles (historical).
    with FixtureSandbox("matrix-repeated-closure", plugin_root, plugin_token) as box:
        completed_root = box.work / "completed-repeated-closure"
        completed_root.mkdir()
        box.create_plan(completed_root)
        close_1 = box.complete_all_nodes_and_close(completed_root)
        box.cli(
            completed_root,
            "reopen",
            "--node",
            "GATE-290",
            "--actor",
            "owner",
            "--reason",
            "Second closure cycle verification",
            expect_exit=0,
        )
        box.complete_and_audit_node(completed_root, "GATE-290", ["AC-290-01"], actor="audit-worker-2")
        box.cli(
            completed_root,
            "audit",
            "--node",
            "OUTCOME-010",
            "--actor",
            "auditor",
            "--result",
            "pass",
            "--evidence",
            str(box.audit_json("OUTCOME-010")),
            expect_exit=0,
        )
        box.cli(
            completed_root,
            "audit",
            "--node",
            "INTENT-001",
            "--actor",
            "owner",
            "--result",
            "pass",
            "--evidence",
            str(box.audit_json("INTENT-001")),
            expect_exit=0,
        )
        close_2 = box.cli(completed_root, "close", "--actor", "owner", expect_exit=0)

        roots = {"completed": completed_root}
        val = box.inspected_cli(completed_root, "validate", project_roots=roots)
        life = box.inspected_cli(completed_root, "lifecycle", project_roots=roots)
        hist = box.inspected_cli(completed_root, "history", project_roots=roots)
        obs = box.inspected_cli(completed_root, "inspect", "--identity", project_roots=roots) if box.supports_identity else None
        snap = box.snapshot_state(project_roots=roots)
        entries.append(
            _inventory_entry(
                fixture_id="completed-repeated-closure",
                classification="historical",
                expected_attention=False,
                expected_diagnosis="completed_with_repeated_closure_cycles",
                summary="Completed PLAN-001 closed twice after reopen; repeated chronicle cycles must add zero live intents.",
                isolated_sandbox="matrix-repeated-closure",
                checks={
                    "validate": val,
                    "lifecycle": life,
                    "history": hist,
                    **({"identity": obs} if obs else {}),
                },
                task_snapshot=snap["task_states"]["completed"],
                filesystem_snapshot=snap,
                identity_observation=obs["json"] if obs else None,
                notes=[
                    f"Closure cycle 1 chronicle: {close_1['json'].get('chronicle')}",
                    f"Closure cycle 2 chronicle: {close_2['json'].get('chronicle')}",
                ],
            )
        )

    counts = {cls: sum(1 for item in entries if item["expected_classification"] == cls) for cls in EXPECTED_CLASSIFICATIONS}
    unavail = next((item for item in entries if item["fixture_id"] == "unavailable-root"), None)
    permission_enforced = bool(unavail and unavail["task_snapshot"].get("permission_enforced"))
    limitations: list[str] = []
    if not permission_enforced:
        limitations.append("chmod 000 did not block reads in the current process; unavailable-root check is limited.")
    return {
        "total_entries": len(entries),
        "expected_counts": counts,
        "readonly_mutation_count": sum(1 for item in entries if item["readonly_mutation_detected"]),
        "private_state_mutation_count": sum(1 for item in entries if item["private_state_mutation_detected"]),
        "permission_enforced_for_unavailable_root": permission_enforced,
        "limitations": limitations,
        "entries": entries,
    }


def run_suite_for_plugin(
    plugin_root: Path,
    *,
    label: str,
    expected_ref: str | None = None,
    git_trials: int = 6,
    non_git_trials: int = 3,
    workers: int = 4,
) -> dict[str, Any]:
    plugin_token = f"<PLUGIN:{label}>"
    meta = _plugin_metadata(plugin_root, label, expected_ref=expected_ref)
    if workers > 1:
        with ThreadPoolExecutor(max_workers=min(workers, 5)) as pool:
            f_abc = pool.submit(_run_abc_core, plugin_root, plugin_token)
            f_git = pool.submit(_run_git_trials, plugin_root, plugin_token, git_trials, workers=max(1, workers // 2))
            f_reused = pool.submit(_run_git_reused_path_control, plugin_root, plugin_token)
            f_non_git = pool.submit(_run_non_git_trials, plugin_root, plugin_token, non_git_trials)
            f_matrix = pool.submit(_run_inventory_matrix, plugin_root, plugin_token)
            abc_core = f_abc.result()
            git_controls = f_git.result()
            reused_path_control = f_reused.result()
            non_git_controls = f_non_git.result()
            inventory_matrix = f_matrix.result()
    else:
        abc_core = _run_abc_core(plugin_root, plugin_token)
        git_controls = _run_git_trials(plugin_root, plugin_token, git_trials, workers=1)
        reused_path_control = _run_git_reused_path_control(plugin_root, plugin_token)
        non_git_controls = _run_non_git_trials(plugin_root, plugin_token, non_git_trials)
        inventory_matrix = _run_inventory_matrix(plugin_root, plugin_token)
    return {
        "target": meta,
        "abc_core": abc_core,
        "git_trials": git_controls,
        "git_reused_path_control": reused_path_control,
        "non_git_trials": non_git_controls,
        "inventory_matrix": inventory_matrix,
        "summary": {
            "abc_b_revealed_a": abc_core["b_without_supplying_a"]["revealed_a"],
            "abc_c_retained_same_handoff": abc_core["after_move_a_to_c"]["c_retained_same_handoff"],
            "abc_c_accepted_resume": abc_core["isolated_resume_validation_at_c"]["accepted"],
            "abc_a_still_absent": abc_core["after_move_a_to_c"]["a_still_absent"],
            "git_trials_b_revealed_a": f"{git_controls['b_revealed_a_count']}/{git_controls['trials_run']}",
            "git_trials_b_warned": f"{git_controls['b_warned_before_create_count']}/{git_controls['trials_run']}",
            "git_reused_path_rejected_old_handoff": reused_path_control["all_rejected_old_handoff"],
            "non_git_exact_copy_accepted_handoff": (
                f"{non_git_controls['exact_copy_accepted_handoff_count']}/{non_git_controls['trials_run']}"
            ),
            "inventory_expected_counts": inventory_matrix["expected_counts"],
            "inventory_readonly_mutations": inventory_matrix["readonly_mutation_count"],
            "inventory_private_state_mutations": inventory_matrix["private_state_mutation_count"],
            "permission_enforced_for_unavailable_root": inventory_matrix["permission_enforced_for_unavailable_root"],
            "limitations": inventory_matrix["limitations"],
        },
    }


def _expected_observation_freshness(entry: dict[str, Any]) -> str:
    fixture_id = entry["fixture_id"]
    classification = entry["expected_classification"]
    obs = entry.get("identity_observation") or {}
    if fixture_id in {"removed-root", "unavailable-root"} or obs.get("status") in {"absent", "unreachable"}:
        return "last_known"
    if obs.get("role") == "snapshot" or fixture_id == "incomplete-archive-snapshot":
        return "snapshot_only"
    if obs.get("status") == "no-project" or fixture_id == "main-worktree-b":
        return "not_a_project"
    if classification == "historical":
        return "historical_verified"
    if classification == "uncertain":
        return "reachable_unconfirmed"
    return "live_verified"


def build_journal_samples(matrix_report: dict[str, Any]) -> dict[str, Any]:
    """Extract redacted samples for #61 (journal) without checkpoint contents or secrets."""
    candidate = matrix_report["runs"].get("candidate") or next(iter(matrix_report["runs"].values()))
    samples: list[dict[str, Any]] = []
    for entry in candidate["inventory_matrix"]["entries"]:
        snap = entry["task_snapshot"]
        effective_snap = (
            snap.get("last_known_before_removal")
            or snap.get("last_known_before_denied")
            or snap
        )
        samples.append(
            {
                "fixture_id": entry["fixture_id"],
                "expected_classification": entry["expected_classification"],
                "expected_attention": entry["expected_attention"],
                "expected_diagnosis": entry["expected_diagnosis"],
                "observation_freshness_state": _expected_observation_freshness(entry),
                "journal_cache_freshness_policy": "last_known",
                "journal_cache_authority_policy": "reference_only",
                "plan_id": effective_snap.get("plan_id"),
                "title": effective_snap.get("title"),
                "graph_version": effective_snap.get("graph_version"),
                "lifecycle_status": effective_snap.get("lifecycle_status"),
                "archive_id": effective_snap.get("archive_id"),
                "restored_from": effective_snap.get("restored_from"),
                "ledger_record_count": effective_snap.get("ledger_record_count"),
                "chronicle_count": effective_snap.get("chronicle_count"),
                "chronicles": effective_snap.get("chronicles", []),
                "archives": effective_snap.get("archives", []),
                "unfinished_primary": effective_snap.get("unfinished_primary", []),
                "identity_observation": entry["identity_observation"],
                "identity_decision": entry["identity_decision"],
                "readonly_mutation_detected": entry["readonly_mutation_detected"],
                "excluded_payloads_policy": [
                    "checkpoint_text",
                    "evidence_payloads",
                    "credentials_and_secrets",
                    "executable_instructions",
                ],
            }
        )
    return {
        "schema": SCHEMA_JOURNAL_SAMPLES,
        "generated_at": matrix_report["generated_at"],
        "source_commit": matrix_report["environment"]["candidate_git_head"],
        "expected_counts": candidate["inventory_matrix"]["expected_counts"],
        "samples": samples,
    }


def collect_environment(candidate_plugin: Path, baseline_ref: str | None) -> dict[str, Any]:
    git_version = None
    candidate_head = None
    if GIT is not None:
        gv = subprocess.run([GIT, "--version"], capture_output=True, text=True, timeout=10)
        if gv.returncode == 0:
            git_version = gv.stdout.strip()
        head = subprocess.run([GIT, "-C", str(REPO_ROOT), "rev-parse", "HEAD"], capture_output=True, text=True, timeout=10)
        if head.returncode == 0:
            candidate_head = head.stdout.strip()
    jsonschema_version = None
    try:
        jsonschema_version = importlib_metadata.version("jsonschema")
    except importlib_metadata.PackageNotFoundError:
        jsonschema_version = None
    return {
        "platform": platform.platform(),
        "machine": platform.machine(),
        "python_version": platform.python_version(),
        "git_version": git_version,
        "jsonschema_version": jsonschema_version,
        "pinned_baseline_ref": baseline_ref,
        "candidate_git_head": candidate_head,
        "candidate_plugin_version": _plugin_metadata(candidate_plugin, "candidate").get("plugin_version"),
        "env_policy": {
            "PYRAMID_USAGE": "off",
            "PYTHONDONTWRITEBYTECODE": "1",
            "isolated_private_state_dir": True,
            "missing_root_history_excluded_for_issue_58": True,
        },
    }


def run_comparison(
    *,
    candidate_plugin: Path = DEFAULT_CANDIDATE_PLUGIN,
    baseline_plugin: Path | None = None,
    baseline_ref: str | None = PINNED_BASELINE_REF,
    skip_baseline: bool = False,
    git_trials: int = 6,
    non_git_trials: int = 3,
    workers: int = 4,
) -> dict[str, Any]:
    runs: dict[str, Any] = {}
    resolved_baseline_sha = baseline_ref
    baseline_status = "skipped_by_flag"
    baseline_limitation: str | None = None

    if not skip_baseline:
        if baseline_plugin is not None:
            runs["v5_3_0_baseline"] = run_suite_for_plugin(
                baseline_plugin.resolve(),
                label="v5.3.0",
                expected_ref=baseline_ref,
                git_trials=git_trials,
                non_git_trials=non_git_trials,
                workers=workers,
            )
            baseline_status = "completed_from_plugin_path"
        elif baseline_ref:
            with export_git_ref_plugin(REPO_ROOT, baseline_ref) as (exported_plugin, commit_sha):
                resolved_baseline_sha = commit_sha
                runs["v5_3_0_baseline"] = run_suite_for_plugin(
                    exported_plugin,
                    label="v5.3.0",
                    expected_ref=commit_sha,
                    git_trials=git_trials,
                    non_git_trials=non_git_trials,
                    workers=workers,
                )
                baseline_status = "completed_from_git_ref"
        else:
            baseline_status = "unavailable"
            baseline_limitation = "No baseline plugin path or git ref supplied; candidate is never substituted as baseline."
    else:
        baseline_limitation = "Baseline run skipped via --skip-baseline; candidate observations are not a v5.3.0 baseline."

    runs["candidate"] = run_suite_for_plugin(
        candidate_plugin.resolve(),
        label="candidate",
        expected_ref=collect_environment(candidate_plugin, resolved_baseline_sha).get("candidate_git_head"),
        git_trials=git_trials,
        non_git_trials=non_git_trials,
        workers=workers,
    )

    limitations = list(runs["candidate"]["inventory_matrix"]["limitations"])
    if baseline_limitation:
        limitations.append(baseline_limitation)

    return {
        "schema": SCHEMA_MATRIX,
        "generated_at": _utc_now(),
        "baseline_status": baseline_status,
        "limitations": limitations,
        "environment": collect_environment(candidate_plugin, resolved_baseline_sha),
        "separation_contract": {
            "baseline_reproduction_is_not_candidate_pass": True,
            "baseline_omission_asserted_only_on_v5_3_0": True,
            "candidate_observations_recorded_without_freezing_future_50_fixes": True,
            "discovery_and_inventory_writer_implemented_here": False,
            "issue_58_missing_root_history_kept_separate": True,
            "issue_61_inventory_writer_kept_separate": True,
        },
        "runs": runs,
    }


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Run the repeatable #60 CLI baseline fixtures and observation matrix."
    )
    parser.add_argument("--baseline-plugin", type=Path, help="Path to read-only v5.3.0 plugins/pyramid-task directory")
    parser.add_argument(
        "--baseline-ref",
        default=PINNED_BASELINE_REF,
        help="Git commit/tag to export when --baseline-plugin is omitted (default: pinned v5.3.0 db2844c)",
    )
    parser.add_argument(
        "--candidate-plugin",
        type=Path,
        default=DEFAULT_CANDIDATE_PLUGIN,
        help="Path to candidate plugins/pyramid-task directory",
    )
    parser.add_argument("--skip-baseline", action="store_true", help="Run only against --candidate-plugin")
    parser.add_argument("--git-trials", type=int, default=6, help="Number of independent Git A/B trials (default: 6)")
    parser.add_argument("--non-git-trials", type=int, default=3, help="Number of independent non-Git copy trials (default: 3)")
    parser.add_argument("--workers", type=int, default=4, help="Parallel sandbox workers (default: 4; 1 for serial)")
    parser.add_argument("--output", type=Path, help="Write redacted matrix JSON to this path")
    parser.add_argument("--journal-samples", type=Path, help="Write redacted #61 journal samples JSON to this path")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    if args.git_trials < 1 or args.non_git_trials < 1 or args.workers < 1:
        raise SystemExit("git-trials, non-git-trials, and workers must be positive integers")
    report = run_comparison(
        candidate_plugin=args.candidate_plugin,
        baseline_plugin=args.baseline_plugin,
        baseline_ref=args.baseline_ref,
        skip_baseline=args.skip_baseline,
        git_trials=args.git_trials,
        non_git_trials=args.non_git_trials,
        workers=args.workers,
    )
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    if args.journal_samples:
        samples = build_journal_samples(report)
        args.journal_samples.parent.mkdir(parents=True, exist_ok=True)
        args.journal_samples.write_text(json.dumps(samples, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    summary = {
        "schema": report["schema"],
        "environment": report["environment"],
        "summaries": {name: run["summary"] for name, run in report["runs"].items()},
    }
    print(json.dumps(summary, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
