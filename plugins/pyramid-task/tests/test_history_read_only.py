"""History must not change the destination of a later Git worktree move."""
from __future__ import annotations

from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


PLUGIN = Path(__file__).resolve().parents[1]
CLI = PLUGIN / "scripts/pyramid.py"
ASSETS = PLUGIN / "assets"
TASK = "RESEARCH-101"
QUERIES = ((), ("--doctor",), ("--intent", "PLAN-001"))


def tree(root):
    """Include empty directories, Git administration, and untracked lock files."""
    return {path.relative_to(root).as_posix(): (
        None if path.is_dir() else hashlib.sha256(path.read_bytes()).hexdigest()
    ) for path in root.rglob("*")}


class HistoryReads(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.box = Path(temporary.name).resolve()
        home = self.box / "home"
        home.mkdir()
        self.env = dict(PATH=os.environ["PATH"], HOME=str(home),
                        GIT_CONFIG_NOSYSTEM="1", GIT_TERMINAL_PROMPT="0",
                        PYRAMID_USAGE="off", PYTHONDONTWRITEBYTECODE="1")

    def run_command(self, *args):
        return subprocess.run(args, cwd=self.box, env=self.env, text=True,
                              capture_output=True, timeout=30)

    def git(self, main, *args):
        if not shutil.which("git"):
            self.skipTest("Git is required for linked worktrees")
        result = self.run_command("git", "-C", main, "-c", "user.name=Fixture",
                                  "-c", "user.email=fixture@example.invalid",
                                  "-c", "maintenance.auto=false", "-c", "gc.auto=0", *args)
        self.assertEqual(0, result.returncode, result.stderr)
        return result.stdout

    def registered(self, main):
        listing = self.git(main, "worktree", "list", "--porcelain", "-z")
        return sorted(Path(line.removeprefix("worktree ")).relative_to(main.parent).as_posix()
                      for line in listing.split("\0") if line.startswith("worktree "))

    def cli(self, root, *args):
        result = self.run_command(sys.executable, CLI, *args, "--project", root, "--json")
        self.assertEqual(0, result.returncode, result.stdout + result.stderr)
        return json.loads(result.stdout)

    def create(self, root):
        self.cli(root, "create", "--mode", "greenfield", "--actor", "planner",
                 "--plan", ASSETS / "example-plan.json")

    def linked(self, fixture):
        main, old, moved = fixture / "B", fixture / "A", fixture / "C"
        main.mkdir(parents=True)
        self.git(main, "init", "--quiet")
        self.git(main, "commit", "--quiet", "--allow-empty", "-m", "Fixture")
        self.git(main, "worktree", "add", "--quiet", "--detach", old)
        self.create(old)
        self.cli(old, "take", "--node", TASK, "--actor", "worker")
        self.cli(old, "pause", "--node", TASK, "--actor", "worker", "--reason", "fixture",
                 "--mode", "handoff", "--handoff", ASSETS / "example-handoff-draft.json")
        return main, old, moved

    def paused(self, root):
        validation = self.cli(root, "validate")
        self.assertTrue(validation["valid"])
        self.assertEqual("PLAN-001", validation["plan_id"])
        meta = root / ".pyramid"
        task = json.loads((meta / "state.json").read_bytes())["nodes"][TASK]
        self.assertEqual(("paused", "handoff"), (task["execution"], task["pause_mode"]))
        handoff = task["active_handoff_id"]
        return (meta / "plan.json").read_bytes(), handoff, (meta / f"handoffs/{handoff}.json").read_bytes()

    def query(self, root, *args):
        return self.run_command(sys.executable, CLI, "history", "--project", root, "--json", *args)

    def assert_diagnostic(self, result):
        self.assertEqual(2, result.returncode, result.stdout + result.stderr)
        self.assertEqual("", result.stderr)
        data = json.loads(result.stdout)
        self.assertEqual({"ok", "error"}, set(data))
        self.assertFalse(data["ok"])
        self.assertIn("--project", data["error"])

    def test_history_does_not_start_model_change_recovery(self):
        root = self.box / "interrupted"
        self.create(root)
        marker = root / ".pyramid/model-runs/reselection.pending.json"
        marker.parent.mkdir(exist_ok=True)
        marker.write_text("{}")
        (root / ".pyramid/lock").unlink(missing_ok=True)
        before = tree(root)
        for flags in QUERIES:
            with self.subTest(flags=flags):
                result = self.query(root, *flags)
                self.assert_diagnostic(result)
                self.assertIn("Pending model change", json.loads(result.stdout)["error"])
                self.assertEqual(before, tree(root))

    def test_return_move_matches_no_query_control(self):
        for index, flags in enumerate((None, *QUERIES)):
            with self.subTest(query=flags):
                fixture = self.box / str(index)
                main, old, moved = self.linked(fixture)
                original = self.paused(old)
                self.git(main, "worktree", "move", old, moved)
                self.assertFalse(old.exists())
                self.assertEqual(["B", "C"], self.registered(main))
                before = tree(fixture)
                result = self.query(old, *flags) if flags is not None else None
                after = tree(fixture)
                self.git(main, "worktree", "move", moved, old)
                self.assertEqual(["A", "B"], self.registered(main))
                self.assertFalse(moved.exists())
                self.assertFalse((old / "C").exists())
                self.assertEqual(original, self.paused(old))
                self.assertEqual(before, after)
                if result is not None:
                    self.assert_diagnostic(result)

    def test_missing_metadata(self):
        cases = (*QUERIES, ("--path", "source"), ("--commit", "abc"), ("--replay", "PLAN-001"))
        for index, flags in enumerate(cases):
            with self.subTest(query=flags):
                root = self.box / str(index)
                (root / "empty").mkdir(parents=True)
                (root / "source").write_text("untouched")
                before = tree(root)
                result = self.query(root, *flags)
                self.assertEqual(before, tree(root))
                self.assert_diagnostic(result)

    @unittest.skipUnless(os.name == "posix", "requires directory permissions")
    def test_access_denied(self):
        root = self.box / "private"
        self.create(root)
        for location in (root, root / ".pyramid/history", root / ".pyramid/history/records"):
            mode = location.stat().st_mode
            for flags in QUERIES:
                with self.subTest(query=flags, folder=location.name):
                    before = tree(self.box)
                    location.chmod(0)
                    try:
                        if os.access(location, os.X_OK):
                            self.skipTest("this user bypasses directory permissions")
                        result = self.query(root, *flags)
                    finally:
                        location.chmod(mode)
                    self.assertEqual(before, tree(self.box))
                    self.assert_diagnostic(result)
                    self.assertIn("permission", json.loads(result.stdout)["error"].lower())

    def test_copy_without_lock_is_still_queryable(self):
        original, copy = self.box / "original", self.box / "copy"
        self.create(original)
        shutil.copytree(original, copy, ignore=shutil.ignore_patterns("lock"))
        for flags in QUERIES:
            with self.subTest(query=flags):
                before = tree(self.box)
                self.assertEqual(self.cli(original, "history", *flags), self.cli(copy, "history", *flags))
                self.assertEqual(before, tree(self.box))

    @contextmanager
    def paused_cli(self, root, barrier, *args):
        """Pause an actual CLI process at a Python audit event, without replacing I/O."""
        import select
        script = """
import runpy, sys
from pathlib import Path
barrier, cli = sys.argv[1:3]
sys.argv = sys.argv[2:]
sys.path.insert(0, str(Path(cli).parent))
def watch(event, args):
    global barrier
    if ((barrier == "reader" and event == "fcntl.flock") or
        (barrier == "ledger" and event == "open" and str(args[0]).endswith("/history/head.json")) or
        (barrier == "writer" and event == "os.rename" and str(args[1]).endswith("/history/head.json"))):
        barrier = None
        print("ready", flush=True)
        assert sys.stdin.readline() == "continue\\n"
sys.addaudithook(watch)
runpy.run_path(cli, run_name="__main__")
"""
        with subprocess.Popen([sys.executable, "-c", script, barrier, CLI, *args, "--project", root, "--json"],
                              cwd=self.box, env=self.env, text=True, stdin=subprocess.PIPE,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE) as process:
            try:
                self.assertTrue(select.select([process.stdout], [], [], 20)[0])
                self.assertEqual("ready\n", process.stdout.readline())
                yield process
            finally:
                if process.poll() is None:
                    process.kill()

    def finish(self, process):
        stdout, stderr = process.communicate(timeout=30)
        return subprocess.CompletedProcess(process.args, process.returncode, stdout, stderr)

    @unittest.skipUnless(os.name == "posix", "requires flock")
    def test_moved_while_reader_waits(self):
        for index, flags in enumerate(QUERIES):
            with self.subTest(query=flags):
                fixture = self.box / str(index)
                main, old, moved = self.linked(fixture)
                original = self.paused(old)
                before = tree(fixture)
                with self.paused_cli(old, "reader", "history", *flags) as reader:
                    self.assertEqual(before, tree(fixture))
                    self.git(main, "worktree", "move", old, moved)
                    self.assertEqual(["B", "C"], self.registered(main))
                    after_move = tree(fixture)
                    reader.stdin.write("continue\n")
                    result = self.finish(reader)
                self.assertEqual(after_move, tree(fixture))
                self.assertFalse(old.exists())
                self.git(main, "worktree", "move", moved, old)
                self.assertEqual(["A", "B"], self.registered(main))
                self.assertEqual(original, self.paused(old))
                self.assert_diagnostic(result)

    @unittest.skipUnless(os.name == "posix", "requires pipe polling")
    def test_first_writer_on_lockless_copy_invalidates_unlocked_read(self):
        original, copy = self.box / "original", self.box / "copy"
        self.create(original)
        shutil.copytree(original, copy, ignore=shutil.ignore_patterns("lock"))
        with self.paused_cli(copy, "ledger", "history", "--doctor") as reader:
            self.assertFalse((copy / ".pyramid/lock").exists())
            self.cli(copy, "archive", "--actor", "planner", "--reason", "fixture")
            committed = tree(copy)
            reader.stdin.write("continue\n")
            result = self.finish(reader)
        self.assertEqual(committed, tree(copy))
        self.assert_diagnostic(result)
        self.assertEqual(1, self.cli(copy, "history", "--doctor")["chronicle_count"])

    @unittest.skipUnless(os.name == "posix", "requires flock")
    def test_readers_wait_for_archive_commit(self):
        for index, flags in enumerate(QUERIES):
            with self.subTest(query=flags):
                root = self.box / str(index)
                self.create(root)
                with self.paused_cli(root, "writer", "archive", "--actor", "planner", "--reason", "fixture") as writer:
                    self.assertTrue((root / ".pyramid/history/transaction.json").is_file())
                    before = tree(root)
                    with self.paused_cli(root, "reader", "history", *flags) as reader:
                        reader.stdin.write("continue\n")
                        reader.stdin.flush()
                        with self.assertRaises(subprocess.TimeoutExpired):
                            reader.wait(timeout=0.1)
                        self.assertEqual(before, tree(root))
                        writer.stdin.write("continue\n")
                        archive = self.finish(writer)
                        observed = self.finish(reader)
                self.assertEqual(0, archive.returncode, archive.stdout + archive.stderr)
                self.assertEqual(0, observed.returncode, observed.stdout + observed.stderr)
                data = json.loads(observed.stdout)
                self.assertEqual(1, data["chronicle_count" if flags == ("--doctor",) else "count"])
                self.assertEqual(self.cli(root, "history", *flags), data)
