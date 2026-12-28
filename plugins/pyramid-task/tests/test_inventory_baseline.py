"""Real CLI baseline fixtures reproducing #60 / #50 hidden work and identity controls.

All tests execute real Pyramid CLI subprocesses in isolated temporary workspaces
with dedicated private state directories, PYRAMID_USAGE=off, and
PYTHONDONTWRITEBYTECODE=1. Missing-root history behavior (#58) is kept separate.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest


TESTS = Path(__file__).resolve().parent
PLUGIN = TESTS.parent
CLI = PLUGIN / "scripts" / "pyramid.py"
ASSETS = PLUGIN / "assets"
GIT = shutil.which("git")
PLAN_ID = "PLAN-001"
TASK_ID = "RESEARCH-101"
FIXED_COMMIT_DATE = "2026-12-20T12:00:00+00:00"


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _snapshot_tree(root: Path) -> tuple[dict[str, str], dict[str, str]]:
    listing: dict[str, str] = {}
    hashes: dict[str, str] = {}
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
                hashes[rel] = f"symlink:{os.readlink(path)}"
            elif stat.S_ISDIR(info.st_mode):
                listing[rel] = "dir"
                walk(path)
            elif stat.S_ISREG(info.st_mode):
                listing[rel] = "file"
                try:
                    hashes[rel] = _sha256_file(path)
                except PermissionError:
                    hashes[rel] = "<unreadable>"

    walk(root)
    return listing, hashes


def _read_task_states(root: Path) -> dict:
    try:
        exists = root.exists()
    except PermissionError:
        return {"root_status": "unreachable"}
    if not exists:
        return {"root_status": "absent"}
    try:
        os.listdir(root)
    except PermissionError:
        return {"root_status": "unreachable"}
    state_path = root / ".pyramid" / "state.json"
    if not state_path.is_file():
        return {"root_status": "no_project"}
    state = json.loads(state_path.read_text(encoding="utf-8"))
    return {
        "root_status": "project",
        "graph_version": state.get("graph_version"),
        "lifecycle": state.get("lifecycle", {}).get("status"),
        "nodes": {
            nid: (item.get("execution"), item.get("verification"), item.get("owner"), item.get("active_handoff_id"))
            for nid, item in sorted(state.get("nodes", {}).items())
        },
    }


class _IsolatedFixture:
    def __init__(self, case: unittest.TestCase, name: str) -> None:
        self.case = case
        self._temp = tempfile.TemporaryDirectory(prefix=f"pyramid-60-test-{name}-")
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

    def __enter__(self) -> _IsolatedFixture:
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        for path, mode in reversed(self._chmod_restore):
            try:
                if path.exists():
                    os.chmod(path, mode)
            except OSError:
                pass
        self._temp.cleanup()

    def chmod_guarded(self, path: Path, mode: int) -> None:
        self._chmod_restore.append((path, stat.S_IMODE(path.lstat().st_mode)))
        os.chmod(path, mode)

    def write_json(self, name: str, payload: dict) -> Path:
        target = self.inputs / name
        target.write_text(json.dumps(payload), encoding="utf-8")
        return target

    def git(self, cwd: Path, *args: str, extra_env: dict[str, str] | None = None) -> str:
        if GIT is None:
            self.case.skipTest("git is required for Git worktree fixtures")
        env = dict(self.env)
        if extra_env:
            env.update(extra_env)
        proc = subprocess.run(
            [
                GIT, "-C", str(cwd),
                "-c", "user.name=Fixture",
                "-c", "user.email=fixture@example.invalid",
                "-c", "commit.gpgsign=false",
                "-c", "maintenance.auto=false",
                "-c", "gc.auto=0",
                *args,
            ],
            env=env,
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.case.assertEqual(0, proc.returncode, proc.stdout + proc.stderr)
        return proc.stdout.strip()

    def init_repo(self, root: Path, *, branch: str = "main", seed: str = "seed\n", fixed_date: str | None = None) -> str:
        root.mkdir(parents=True, exist_ok=True)
        self.git(root, "init", "--quiet", "-b", branch)
        (root / "README.md").write_text(seed, encoding="utf-8")
        self.git(root, "add", "README.md")
        extra = {"GIT_AUTHOR_DATE": fixed_date, "GIT_COMMITTER_DATE": fixed_date} if fixed_date else None
        self.git(root, "commit", "--quiet", "-m", "Fixture commit", extra_env=extra)
        return self.git(root, "rev-parse", "HEAD")

    def add_worktree(self, main_repo: Path, dest: Path, branch: str) -> Path:
        self.git(main_repo, "worktree", "add", "--quiet", "-b", branch, str(dest))
        return dest

    def git_roots(self, repo: Path) -> str:
        return self.git(repo, "worktree", "list", "--porcelain")

    def cli(self, root: Path, *args: str, expect_exit: int | None = 0) -> tuple[int, dict | None, str]:
        proc = subprocess.run(
            [sys.executable, "-B", str(CLI), *args, "--project", str(root), "--json"],
            cwd=self.work,
            env=self.env,
            capture_output=True,
            text=True,
            timeout=45,
        )
        if expect_exit is not None:
            self.case.assertEqual(expect_exit, proc.returncode, proc.stdout + proc.stderr)
        parsed = json.loads(proc.stdout) if proc.stdout.strip().startswith("{") else None
        return proc.returncode, parsed, proc.stderr

    def readonly_cli(
        self,
        root: Path,
        *args: str,
        expect_exit: int | None = 0,
        git_repos: tuple[Path, ...] = (),
        project_roots: tuple[Path, ...] = (),
    ) -> tuple[int, dict | None, str]:
        before_tree = _snapshot_tree(self.work)
        before_state_home = _snapshot_tree(self.state_home)
        before_git = tuple(self.git_roots(repo) for repo in git_repos)
        before_tasks = tuple(_read_task_states(item) for item in project_roots)
        result = self.cli(root, *args, expect_exit=expect_exit)
        after_tree = _snapshot_tree(self.work)
        after_state_home = _snapshot_tree(self.state_home)
        after_git = tuple(self.git_roots(repo) for repo in git_repos)
        after_tasks = tuple(_read_task_states(item) for item in project_roots)
        self.case.assertEqual(before_tree, after_tree, f"Read-only CLI mutated fixture files: {args}")
        self.case.assertEqual(before_state_home, after_state_home, f"Read-only CLI mutated private state dir: {args}")
        self.case.assertEqual(before_git, after_git, f"Read-only CLI mutated Git registered roots: {args}")
        self.case.assertEqual(before_tasks, after_tasks, f"Read-only CLI mutated task states: {args}")
        return result

    def create(self, root: Path, *, plan_path: Path | None = None, actor: str = "planner") -> None:
        self.cli(root, "create", "--mode", "greenfield", "--actor", actor, "--plan", str(plan_path or (ASSETS / "example-plan.json")))

    def take_and_pause_handoff(self, root: Path, *, actor: str = "worker") -> str:
        self.cli(root, "take", "--node", TASK_ID, "--actor", actor)
        _, paused, _ = self.cli(
            root, "pause", "--node", TASK_ID, "--actor", actor,
            "--reason", "Baseline handoff pause", "--mode", "handoff",
            "--handoff", str(ASSETS / "example-handoff-draft.json"),
        )
        assert paused is not None
        return paused["handoff"]["id"]

    def save_identity(self, root: Path, name: str) -> Path:
        _, obs, _ = self.readonly_cli(root, "inspect", "--identity", project_roots=(root,))
        assert obs is not None
        return self.write_json(name, obs)

    def complete_and_audit(self, root: Path, nid: str, criteria: list[str], *, actor: str = "worker", take: bool = True) -> None:
        result_file = self.write_json(
            f"{nid}-result.json",
            {
                "schema": "agent-result-v1",
                "task": nid,
                "outcome": "implemented",
                "changed_files": [f"work/{nid}.txt"],
                "checks": [{"command": "python3 -m unittest", "result": "passed"}],
                "acceptance_evidence": [
                    {"criterion": c, "result": "passed", "reference": f"evidence/{c}.txt"} for c in criteria
                ],
                "discovered_risks": [],
                "suggested_graph_changes": [],
            },
        )
        audit_file = self.write_json(
            f"{nid}-audit.json",
            {
                "schema": "audit-result-v1",
                "target": nid,
                "result": "pass",
                "checks": [{"id": f"CHECK-{nid}", "result": "passed", "evidence": [f"evidence/{nid}.txt"]}],
                "affected_claims": [nid],
                "recommended_action": "advance",
            },
        )
        if take:
            self.cli(root, "take", "--node", nid, "--actor", actor)
        self.cli(root, "update", "--node", nid, "--actor", actor, "--status", "implemented", "--result", str(result_file))
        self.cli(root, "audit", "--node", nid, "--actor", "auditor", "--result", "pass", "--evidence", str(audit_file))

    def audit_non_executable(self, root: Path, nid: str, actor: str) -> None:
        audit_file = self.write_json(
            f"{nid}-audit.json",
            {
                "schema": "audit-result-v1",
                "target": nid,
                "result": "pass",
                "checks": [{"id": f"CHECK-{nid}", "result": "passed", "evidence": [f"evidence/{nid}.txt"]}],
                "affected_claims": [nid],
                "recommended_action": "advance",
            },
        )
        self.cli(root, "audit", "--node", nid, "--actor", actor, "--result", "pass", "--evidence", str(audit_file))


class InventoryBaselineTests(unittest.TestCase):
    def test_ac1_linked_worktree_move_baseline_omission_and_handoff_at_c(self) -> None:
        with _IsolatedFixture(self, "ac1-abc") as fx:
            repo_b = fx.work / "B"
            wt_a = fx.work / "A"
            wt_c = fx.work / "C"
            fx.init_repo(repo_b)
            fx.add_worktree(repo_b, wt_a, "wt-a")
            fx.create(wt_a)
            handoff_id = fx.take_and_pause_handoff(wt_a)

            _, a_val, _ = fx.readonly_cli(wt_a, "validate", git_repos=(repo_b,), project_roots=(wt_a, repo_b))
            self.assertTrue(a_val["valid"])
            prior_a = fx.save_identity(wt_a, "prior-a.json")

            # Main worktree B without supplying A: record candidate observation without
            # freezing old-version omission (which is asserted only on pinned v5.3.0).
            _, b_life, _ = fx.readonly_cli(repo_b, "lifecycle", git_repos=(repo_b,), project_roots=(wt_a, repo_b))
            self.assertIsNone(b_life["current"])
            _, b_preview, _ = fx.readonly_cli(
                repo_b, "new-intent",
                "--plan", str(ASSETS / "example-plan.json"),
                "--actor", "planner",
                "--reason", "Baseline preview from B",
                "--mode", "greenfield",
                "--preview",
                git_repos=(repo_b,),
                project_roots=(wt_a, repo_b),
            )
            self.assertEqual("preview", b_preview["status"])
            self.assertIn("create", b_preview["transition"])
            self.assertIsInstance(b_preview["warnings"], list)

            # Move A -> C; keep #58 separate by not calling history on A.
            fx.git(repo_b, "worktree", "move", str(wt_a), str(wt_c))
            _, a_after, _ = fx.readonly_cli(wt_a, "lifecycle", git_repos=(repo_b,), project_roots=(wt_a, repo_b, wt_c))
            self.assertIsNone(a_after["current"])
            self.assertFalse(wt_a.exists())

            _, c_val, _ = fx.readonly_cli(wt_c, "validate", git_repos=(repo_b,), project_roots=(wt_a, repo_b, wt_c))
            self.assertTrue(c_val["valid"])
            _, c_life, _ = fx.readonly_cli(wt_c, "lifecycle", git_repos=(repo_b,), project_roots=(wt_a, repo_b, wt_c))
            self.assertEqual(PLAN_ID, c_life["plan_id"])
            self.assertEqual(handoff_id, c_life["paused"][0]["handoff_id"])
            _, c_dec, _ = fx.readonly_cli(
                wt_c, "inspect", "--identity", "--prior", str(prior_a),
                git_repos=(repo_b,), project_roots=(wt_a, repo_b, wt_c),
            )
            self.assertEqual("continuous", c_dec["relation"])
            self.assertEqual("absent", c_dec["last_known"]["status"])

        # Isolate destructive handoff resume validation at C in its own sandbox.
        with _IsolatedFixture(self, "ac1-resume-c") as fx:
            repo_b = fx.work / "B"
            wt_a = fx.work / "A"
            wt_c = fx.work / "C"
            fx.init_repo(repo_b)
            fx.add_worktree(repo_b, wt_a, "wt-a")
            fx.create(wt_a)
            handoff_id = fx.take_and_pause_handoff(wt_a)
            fx.git(repo_b, "worktree", "move", str(wt_a), str(wt_c))
            _, resumed, _ = fx.cli(wt_c, "resume", "--node", TASK_ID, "--actor", "next-worker", "--handoff", handoff_id)
            self.assertEqual("resumed", resumed["status"])

    def test_ac2_six_git_trials_reused_path_and_three_non_git_copy_trials(self) -> None:
        # Six independent Git trials: record B lifecycle & preview without freezing old-version omission.
        for trial in range(1, 7):
            with _IsolatedFixture(self, f"ac2-git-{trial}") as fx:
                repo_b = fx.work / "B"
                wt_a = fx.work / "A"
                fx.init_repo(repo_b, seed=f"trial {trial}\n")
                fx.add_worktree(repo_b, wt_a, f"wt-{trial}")
                fx.create(wt_a)
                fx.take_and_pause_handoff(wt_a)
                _, b_life, _ = fx.readonly_cli(repo_b, "lifecycle", git_repos=(repo_b,), project_roots=(wt_a, repo_b))
                _, b_preview, _ = fx.readonly_cli(
                    repo_b, "new-intent",
                    "--plan", str(ASSETS / "example-plan.json"),
                    "--actor", "planner",
                    "--reason", f"Trial {trial}",
                    "--mode", "greenfield",
                    "--preview",
                    git_repos=(repo_b,),
                    project_roots=(wt_a, repo_b),
                )
                self.assertIsNone(b_life["current"], f"Trial {trial} B itself has no local project")
                self.assertEqual("preview", b_preview["status"])
                self.assertIsInstance(b_preview["warnings"], list)

        # Reused path with new independent repo (copied metadata -> stale-handoff drift).
        with _IsolatedFixture(self, "ac2-reused-stale") as fx:
            repo_b = fx.work / "B"
            wt_a = fx.work / "A"
            wt_c = fx.work / "C"
            fx.init_repo(repo_b, seed="shared\n", fixed_date=FIXED_COMMIT_DATE)
            fx.add_worktree(repo_b, wt_a, "wt-a")
            fx.create(wt_a)
            handoff_id = fx.take_and_pause_handoff(wt_a)
            prior_a = fx.save_identity(wt_a, "prior-a.json")
            fx.git(repo_b, "worktree", "move", str(wt_a), str(wt_c))

            fx.init_repo(wt_a, branch="wt-a", seed="shared\n", fixed_date="2026-12-21T00:00:00+00:00")
            shutil.copytree(wt_c / ".pyramid", wt_a / ".pyramid", symlinks=True)
            _, res, _ = fx.cli(wt_a, "resume", "--node", TASK_ID, "--actor", "next-worker", "--handoff", handoff_id)
            self.assertEqual("stale-handoff", res["status"])
            _, dec, _ = fx.readonly_cli(
                wt_a, "inspect", "--identity", "--prior", str(prior_a), "--candidate", str(wt_c),
                git_repos=(repo_b, wt_a), project_roots=(wt_a, repo_b, wt_c),
            )
            self.assertEqual("separate", dec["relation"])

        # Reused path with exact same name, branch, and commit SHA (fresh independent project -> exit 2).
        with _IsolatedFixture(self, "ac2-reused-sha") as fx:
            repo_b = fx.work / "B"
            wt_a = fx.work / "A"
            wt_c = fx.work / "C"
            orig_head = fx.init_repo(repo_b, seed="exact\n", fixed_date=FIXED_COMMIT_DATE)
            fx.add_worktree(repo_b, wt_a, "wt-a")
            fx.create(wt_a)
            old_handoff_id = fx.take_and_pause_handoff(wt_a)
            prior_a = fx.save_identity(wt_a, "prior-a.json")
            fx.git(repo_b, "worktree", "move", str(wt_a), str(wt_c))

            reused_head = fx.init_repo(wt_a, branch="wt-a", seed="exact\n", fixed_date=FIXED_COMMIT_DATE)
            self.assertEqual(orig_head, reused_head)
            fx.create(wt_a)
            fx.take_and_pause_handoff(wt_a, actor="replacement-worker")
            code, err, _ = fx.cli(
                wt_a, "resume", "--node", TASK_ID, "--actor", "next-worker", "--handoff", old_handoff_id,
                expect_exit=2,
            )
            self.assertEqual(2, code)
            self.assertFalse(err["ok"])
            _, dec, _ = fx.readonly_cli(
                wt_a, "inspect", "--identity", "--prior", str(prior_a), "--candidate", str(wt_c),
                git_repos=(repo_b, wt_a), project_roots=(wt_a, repo_b, wt_c),
            )
            self.assertEqual("separate", dec["relation"])

        # Three non-Git trials: exact copy accepts the original handoff.
        for trial in range(1, 4):
            with _IsolatedFixture(self, f"ac2-nongit-{trial}") as fx:
                orig = fx.work / "orig"
                copy_dir = fx.work / "exact-copy"
                orig.mkdir()
                fx.create(orig)
                handoff_id = fx.take_and_pause_handoff(orig)
                prior_orig = fx.save_identity(orig, "prior-orig.json")
                shutil.copytree(orig, copy_dir, symlinks=True)

                _, dec, _ = fx.readonly_cli(
                    copy_dir, "inspect", "--identity", "--prior", str(prior_orig),
                    project_roots=(orig, copy_dir),
                )
                self.assertEqual("separate", dec["relation"])
                self.assertIn("original-verified", dec["reasons"])

                _, resumed, _ = fx.cli(copy_dir, "resume", "--node", TASK_ID, "--actor", "copy-worker", "--handoff", handoff_id)
                self.assertEqual("resumed", resumed["status"])
                _, orig_life, _ = fx.readonly_cli(orig, "lifecycle", project_roots=(orig, copy_dir))
                self.assertEqual(handoff_id, orig_life["paused"][0]["handoff_id"])

    def test_ac3_ac4_known_inventory_classifications_and_readonly_preservation(self) -> None:
        # 1. Second unrelated plan with the same PLAN-001 ID (live, separate).
        with _IsolatedFixture(self, "ac3-same-id") as fx:
            first = fx.work / "first"
            second = fx.work / "second"
            first.mkdir()
            second.mkdir()
            fx.create(first)
            fx.take_and_pause_handoff(first)
            prior_first = fx.save_identity(first, "prior-first.json")

            other_plan = json.loads((ASSETS / "example-plan.json").read_text(encoding="utf-8"))
            other_plan["title"] = "Unrelated PLAN-001"
            fx.create(second, plan_path=fx.write_json("other.json", other_plan), actor="other-planner")
            fx.cli(second, "take", "--node", TASK_ID, "--actor", "other-worker")
            _, dec, _ = fx.readonly_cli(second, "inspect", "--identity", "--prior", str(prior_first), project_roots=(first, second))
            self.assertEqual("separate", dec["relation"])
            self.assertIn("history-unrelated", dec["reasons"])

        # 2. Forked copy (both sides live and separate with history-forked).
        with _IsolatedFixture(self, "ac3-forked") as fx:
            side_a = fx.work / "fork-a"
            side_b = fx.work / "fork-b"
            side_a.mkdir()
            fx.create(side_a)
            handoff_id = fx.take_and_pause_handoff(side_a)
            shutil.copytree(side_a, side_b, symlinks=True)

            fx.cli(side_a, "resume", "--node", TASK_ID, "--actor", "worker-a", "--handoff", handoff_id)
            fx.cli(side_a, "update", "--node", TASK_ID, "--actor", "worker-a", "--status", "at-risk", "--reason", "fork A")
            prior_a = fx.save_identity(side_a, "prior-fork-a.json")

            fx.cli(side_b, "resume", "--node", TASK_ID, "--actor", "worker-b", "--handoff", handoff_id)
            fx.complete_and_audit(side_b, TASK_ID, ["AC-101-01"], actor="worker-b", take=False)
            fx.cli(side_b, "take", "--node", "CONTRACT-102", "--actor", "worker-b")
            _, dec, _ = fx.readonly_cli(side_b, "inspect", "--identity", "--prior", str(prior_a), project_roots=(side_a, side_b))
            self.assertEqual("separate", dec["relation"])
            self.assertIn("history-forked", dec["reasons"])

        # 3. Deliberately removed root (uncertain / possible orphan; #58 history kept separate).
        with _IsolatedFixture(self, "ac3-removed") as fx:
            removed = fx.work / "removed"
            removed.mkdir()
            fx.create(removed)
            fx.take_and_pause_handoff(removed)
            prior_removed = fx.save_identity(removed, "prior-removed.json")
            shutil.rmtree(removed)

            _, life, _ = fx.readonly_cli(removed, "lifecycle", project_roots=(removed,))
            self.assertIsNone(life["current"])
            _, dec, _ = fx.readonly_cli(removed, "inspect", "--identity", "--prior", str(prior_removed), project_roots=(removed,))
            self.assertEqual("uncertain", dec["relation"])
            self.assertEqual("absent", dec["last_known"]["status"])
            self.assertFalse(removed.exists())

        # 4. Incomplete archive (historical) and nested archive snapshot (outside_scope).
        with _IsolatedFixture(self, "ac3-incomplete-archive") as fx:
            proj = fx.work / "incomplete"
            proj.mkdir()
            fx.create(proj)
            fx.complete_and_audit(proj, TASK_ID, ["AC-101-01"])
            _, archived, _ = fx.cli(proj, "archive", "--actor", "owner", "--reason", "Incomplete stop")
            snapshot_dir = proj / ".pyramid" / "archives" / archived["archive_id"]

            _, life, _ = fx.readonly_cli(proj, "lifecycle", project_roots=(proj, snapshot_dir))
            self.assertEqual("archived", life["lifecycle"]["status"])
            self.assertEqual("active", life["lifecycle"]["archived_from_status"])
            _, hist, _ = fx.readonly_cli(proj, "history", "--intent", PLAN_ID, project_roots=(proj, snapshot_dir))
            self.assertEqual(1, len(hist["chronicles"]))
            self.assertEqual("archived-incomplete", hist["chronicles"][0]["outcome"])
            _, snap_obs, _ = fx.readonly_cli(snapshot_dir, "inspect", "--identity", project_roots=(proj, snapshot_dir))
            self.assertEqual("snapshot", snap_obs["role"])
            self.assertIn("snapshot", snap_obs["reasons"])

        # 5. Completed plan with repeated closure cycles (historical, 2 chronicles).
        with _IsolatedFixture(self, "ac3-repeated-closure") as fx:
            proj = fx.work / "completed"
            proj.mkdir()
            fx.create(proj)
            fx.complete_and_audit(proj, "RESEARCH-101", ["AC-101-01"])
            fx.complete_and_audit(proj, "CONTRACT-102", ["AC-102-01"])
            fx.complete_and_audit(proj, "TASK-201", ["AC-201-01", "AC-201-02"])
            fx.complete_and_audit(proj, "GATE-290", ["AC-290-01"], actor="audit-worker")
            fx.audit_non_executable(proj, "OUTCOME-010", "auditor")
            fx.audit_non_executable(proj, "INTENT-001", "owner")
            fx.cli(proj, "close", "--actor", "owner")

            fx.cli(proj, "reopen", "--node", "GATE-290", "--actor", "owner", "--reason", "Second closure cycle")
            fx.complete_and_audit(proj, "GATE-290", ["AC-290-01"], actor="audit-worker-2")
            fx.audit_non_executable(proj, "OUTCOME-010", "auditor")
            fx.audit_non_executable(proj, "INTENT-001", "owner")
            fx.cli(proj, "close", "--actor", "owner")

            _, life, _ = fx.readonly_cli(proj, "lifecycle", project_roots=(proj,))
            self.assertEqual("completed", life["lifecycle"]["status"])
            _, hist, _ = fx.readonly_cli(proj, "history", project_roots=(proj,))
            self.assertEqual(2, len(hist["chronicles"]))
            self.assertEqual(["completed", "completed"], [item["outcome"] for item in hist["chronicles"]])

    def test_ac3_ac4_unavailable_root_permission_denied(self) -> None:
        with _IsolatedFixture(self, "ac3-unavailable") as fx:
            gate = fx.work / "denied-parent"
            proj = gate / "project"
            proj.mkdir(parents=True)
            fx.create(proj)
            fx.take_and_pause_handoff(proj)
            prior_denied = fx.save_identity(proj, "prior-denied.json")
            fx.chmod_guarded(gate, 0o000)
            try:
                os.listdir(gate)
                permission_enforced = False
            except PermissionError:
                permission_enforced = True
            if not permission_enforced:
                self.skipTest("chmod 000 did not block reads in the current process (e.g. root)")
            code, _, _ = fx.readonly_cli(proj, "lifecycle", expect_exit=None, project_roots=(proj,))
            self.assertNotEqual(0, code)
            _, obs, _ = fx.readonly_cli(proj, "inspect", "--identity", project_roots=(proj,))
            self.assertEqual("unreachable", obs["status"])
            self.assertIn("unreadable", obs["reasons"])
            _, dec, _ = fx.readonly_cli(proj, "inspect", "--identity", "--prior", str(prior_denied), project_roots=(proj,))
            self.assertEqual("uncertain", dec["relation"])
            self.assertEqual("unreachable", dec["last_known"]["status"])


if __name__ == "__main__":
    unittest.main()
