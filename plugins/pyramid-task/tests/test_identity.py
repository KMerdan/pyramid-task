"""Identity decisions over real CLI projects and shared deterministic fixtures."""
from __future__ import annotations

import copy
import hashlib
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import time
import unittest
from unittest.mock import patch

from jsonschema import Draft202012Validator


TESTS = Path(__file__).resolve().parent
PLUGIN = TESTS.parent
CLI = PLUGIN / "scripts/pyramid.py"
ASSETS = PLUGIN / "assets"
TASK = "RESEARCH-101"
LAYERS = ("repository", "checkout", "project", "intent")
GIT = shutil.which("git")
FIXTURES = json.loads((TESTS / "fixtures/identity/cases.json").read_text(encoding="utf-8"))
CASES = {case["id"]: case for case in FIXTURES["cli_cases"]}
SCHEMAS = {
    name: Draft202012Validator(json.loads((PLUGIN / f"schemas/identity-{name}.schema.json").read_text(encoding="utf-8")))
    for name in ("observation", "decision")
}
sys.path.insert(0, str(PLUGIN / "scripts"))
from pyramid_files import project_lock, project_paths
from pyramid_identity import decide, seal


def load(path):
    return json.loads(path.read_bytes())


def snapshot(root):
    entries = {}
    for parent, dirs, files in os.walk(root, followlinks=False):
        for name in dirs + files:
            path = Path(parent) / name
            info = path.lstat()
            content = None
            if stat.S_ISLNK(info.st_mode):
                content = os.readlink(path)
            elif stat.S_ISREG(info.st_mode):
                try:
                    content = hashlib.sha256(path.read_bytes()).hexdigest()
                except PermissionError:
                    content = "unreadable"
            entries[path.relative_to(root)] = (info.st_ino, info.st_mode, info.st_mtime_ns, content)
    return entries


class IdentityCLI(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="pyramid-identity-")
        self.addCleanup(temporary.cleanup)
        self.box = Path(temporary.name).resolve()
        home = self.box / "home"
        home.mkdir()
        (home / ".gitconfig").write_text("[maintenance]\n\tauto = false\n[gc]\n\tauto = 0\n", encoding="utf-8")
        path = os.pathsep.join(filter(None, (str(Path(GIT).parent) if GIT else None, os.defpath)))
        self.env = {
            "PATH": path, "HOME": str(home), "GIT_CONFIG_NOSYSTEM": "1", "GIT_TERMINAL_PROMPT": "0",
            "PYRAMID_USAGE": "off", "PYTHONDONTWRITEBYTECODE": "1",
        }

    def cli(self, root, *args, exit_code=0, script=CLI):
        result = subprocess.run(
            [sys.executable, "-B", script, *args, "--project", root, "--json"],
            cwd=self.box, env=self.env, capture_output=True, text=True, timeout=30,
        )
        self.assertEqual(exit_code, result.returncode, result.stdout + result.stderr)
        response = json.loads(result.stdout)
        if exit_code:
            self.assertFalse(response["ok"])
        return response

    def git(self, root, *args):
        if GIT is None:
            self.skipTest("requires Git for the real worktree fixture")
        command = [GIT, "-C", root, "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
                   "-c", "commit.gpgsign=false", "-c", "maintenance.auto=false", "-c", "gc.auto=0", *args]
        result = subprocess.run(command, cwd=self.box, env=self.env, capture_output=True, text=True, timeout=30)
        self.assertEqual(0, result.returncode, result.stdout + result.stderr)
        return result.stdout.strip()

    def write(self, filename, payload):
        path = self.box / filename
        path.write_text(json.dumps(payload), encoding="utf-8")
        return path

    def create(self, root, plan=None, script=CLI):
        self.cli(root, "create", "--mode", "greenfield", "--actor", "planner",
                 "--plan", plan or ASSETS / "example-plan.json", script=script)
        return root

    def take(self, root, actor="worker", script=CLI):
        return self.cli(root, "take", "--node", TASK, "--actor", actor, script=script)

    def pause(self, root):
        self.take(root)
        return self.cli(root, "pause", "--node", TASK, "--actor", "worker", "--reason", "pause fixture",
                        "--handoff", ASSETS / "example-handoff-draft.json")

    def read_only(self, root, *args, exit_code=0):
        before = snapshot(self.box)
        result = self.cli(root, "inspect", *args, exit_code=exit_code)
        after = snapshot(self.box)
        changed = sorted(path for path in before.keys() | after.keys() if before.get(path) != after.get(path))
        self.assertEqual([], changed, "identity query changed fixture files")
        return result

    def observe(self, root):
        value = self.read_only(root, "--identity")
        SCHEMAS["observation"].validate(value)
        return value

    def save(self, root, name="prior.json"):
        return self.write(name, self.observe(root))

    def compare(self, prior, target, *others):
        candidates = [flag for other in others for flag in ("--candidate", other)]
        value = self.read_only(target, "--identity", "--prior", prior, *candidates)
        SCHEMAS["decision"].validate(value)
        return value

    def expected_observation(self, case, value):
        expected = CASES[case]["expect"]["observation"]
        for key, wanted in expected.items():
            actual = value
            for part in key.split("."):
                actual = actual[part]
            if key == "reasons":
                self.assertTrue(set(wanted) <= set(actual), (case, key, actual))
            else:
                self.assertEqual(wanted, actual, (case, key))

    def expected_decision(self, case, value, key="expect"):
        expected = CASES[case]["expect"]["with_prior"] if key == "with_prior" else CASES[case][key]
        summarize = lambda path: Path(path).name if path is not None else None
        view = {
            **value,
            "levels": [value["levels"][level] and value["levels"][level]["relation"] for level in LAYERS],
            "tasks": {task["node_id"]: task["relation"] for task in value["tasks"]},
            "last_known": value["last_known"]["status"] if value["last_known"] else None,
            "successor": summarize(value["successor"]),
            "review": [summarize(path) for path in value["review"]],
        }
        for field, wanted in expected.items():
            if field in {"observation", "with_prior"}:
                continue
            if field == "reasons":
                self.assertTrue(set(wanted) <= set(view[field]), (case, view[field]))
            else:
                self.assertEqual(wanted, view[field], (case, field))

    def new_repo(self, root):
        root.mkdir()
        self.git(root, "init", "--quiet")
        self.git(root, "commit", "--quiet", "--allow-empty", "-m", "Fixture commit")
        return root

    def new_worktree(self, main, root, branch):
        self.git(main, "worktree", "add", "--quiet", "-b", branch, root)
        return root

    def linked(self):
        main = self.new_repo(self.box / "main")
        root = self.new_worktree(main, self.box / "A", "fixture-a")
        self.create(root)
        self.pause(root)
        return main, root, self.save(root)

    def moved(self):
        main, old, prior = self.linked()
        current = self.box / "C"
        self.git(main, "worktree", "move", old, current)
        return main, old, current, prior

    def tracked(self, name="main"):
        root = self.new_repo(self.box / name)
        self.create(root)
        self.take(root)
        (root / ".gitignore").write_text(".pyramid/lock\n", encoding="utf-8")
        self.git(root, "add", "-A")
        self.git(root, "commit", "--quiet", "-m", "Track an existing V3 project")
        return root, self.save(root)

    def cloned(self):
        root, prior = self.tracked()
        clone = self.box / "clone"
        self.git(self.box, "clone", "--quiet", "--no-local", root, clone)
        self.assertEqual(self.git(root, "rev-parse", "HEAD"), self.git(clone, "rev-parse", "HEAD"))
        return root, clone, prior

    def plain(self, name="p"):
        root = self.create(self.box / name)
        self.pause(root)
        return root, self.save(root)

    def copied(self):
        source, prior = self.plain("n")
        target = Path(shutil.copytree(source, self.box / "m", symlinks=True))
        files = (".pyramid/head.json", ".pyramid/plan.json", ".pyramid/state.json")
        for filename in files:
            self.assertEqual((source / filename).read_bytes(), (target / filename).read_bytes())
        return source, target, prior

    def test_linked_move(self):
        _, _, root, prior = self.moved()
        before, after = load(prior), self.observe(root)
        self.expected_decision("linked-move", self.compare(prior, root))
        self.assertEqual(before["identities"], after["identities"])
        self.assertEqual(before["revision"], after["revision"])
        self.assertNotEqual(before["guard"], after["guard"])
        self.read_only(root, "--identity", "--expected-identity", before["guard"], exit_code=2)
        verified = self.read_only(root, "--identity", "--expected-identity", after["guard"])
        self.assertEqual(after["guard"], verified["guard"])

    def test_old_path_reused(self):
        main = self.new_repo(self.box / "main")
        old = self.new_worktree(main, self.box / "A", "fixture-a")
        plan = load(ASSETS / "example-plan.json")
        policy = "Only this fixture may write to the original location."
        # Same plan and task identifiers, with an explicit project-local constraint.
        plan["intent"]["non_goals"].append(policy)
        self.create(old, self.write("original-plan.json", plan))
        self.take(old, actor="original-owner")
        prior = self.save(old)
        moved = self.box / "C"
        self.git(main, "worktree", "move", old, moved)
        self.new_worktree(main, old, "fixture-b")
        self.create(old)
        self.take(old, actor="replacement-owner")
        decision = self.compare(prior, old, moved)
        self.expected_decision("old-path-reused", decision)
        self.assertEqual("reference_only", decision["authority"])
        self.assertIsNone(decision["tasks"][0]["claim"])
        self.assertEqual(load(prior)["identities"], self.observe(moved)["identities"])
        self.assertEqual(load(prior)["revision"], self.observe(moved)["revision"])
        self.assertIn(policy, load(moved / ".pyramid/plan.json")["intent"]["non_goals"])
        self.assertNotIn(policy, load(old / ".pyramid/plan.json")["intent"]["non_goals"])
        self.assertEqual("original-owner", load(moved / ".pyramid/state.json")["nodes"][TASK]["owner"])
        self.assertEqual("replacement-owner", load(old / ".pyramid/state.json")["nodes"][TASK]["owner"])
        self.read_only(old, "--identity", "--expected-identity", load(prior)["guard"], exit_code=2)

    def test_old_path_empty_checkout(self):
        main, old, _, prior = self.moved()
        self.new_worktree(main, old, "fixture-b")
        self.expected_decision("old-path-empty-checkout", self.compare(prior, old))
        self.assertEqual("no-project", self.observe(old)["status"])

    def test_aba_b_present(self):
        root, prior = self.plain("P")
        root.rename(self.box / "first")
        self.create(root)
        self.pause(root)
        self.expected_decision("aba-b-present", self.compare(prior, root))

    def test_aba_a_returns(self):
        root, prior = self.plain("P")
        first = self.box / "first"
        root.rename(first)
        self.create(root)
        second = self.save(root, "second.json")
        replacement = self.box / "replacement"
        root.rename(replacement)
        first.rename(root)
        self.expected_decision("aba-a-returns", self.compare(prior, root))
        control = self.compare(second, root)
        self.assertEqual(("separate", "replaced"), (control["relation"], control["last_known"]["status"]))

    def test_clone_tracked(self):
        _, clone, prior = self.cloned()
        self.expected_decision("clone-tracked", self.compare(prior, clone))
        current, previous = self.observe(clone), load(prior)
        for field in ("context_id", "event", "ledger"):
            self.assertEqual(previous["revision"][field], current["revision"][field])
        self.assertNotEqual(previous["identities"]["repository"]["id"], current["identities"]["repository"]["id"])

    def test_clone_original_gone(self):
        root, clone, prior = self.cloned()
        shutil.rmtree(root)
        self.expected_decision("clone-original-gone", self.compare(prior, clone))

    def test_runtime_restore(self):
        root = self.create(self.box / "project")
        first = self.save(root, "first.json")
        plan = load(ASSETS / "example-plan.json")
        plan["plan_id"] = "PLAN-SECOND"
        archived = self.cli(root, "reset", "--plan", self.write("second-plan.json", plan),
                            "--actor", "planner", "--reason", "another intent")["previous_archive"]
        second = self.save(root, "second.json")
        rotated = self.compare(first, root)
        self.assertEqual(["intent", "revision"], rotated["invalidated"])
        self.cli(root, "restore", "--archive", archived, "--actor", "planner", "--reason", "restore intent")
        self.expected_decision("runtime-restore", self.compare(second, root), "expect_p2")
        self.expected_decision("runtime-restore", self.compare(first, root), "expect_p1")
        self.assertEqual(load(first)["identities"]["project"]["id"], self.observe(root)["identities"]["project"]["id"])

    def test_backup_restore(self):
        for target in ("restored-elsewhere", "original"):
            with self.subTest(target=target):
                base = self.box / target
                base.mkdir()
                original = self.create(base / "original")
                self.pause(original)
                prior = self.save(original, f"{target}.json")
                backup = Path(shutil.copytree(original, base / "backup", symlinks=True))
                shutil.rmtree(original)
                restored = backup.rename(base / target)
                self.expected_decision("backup-restore", self.compare(prior, restored))

    def test_rollback_in_place(self):
        root = self.create(self.box / "project")
        metadata = root / ".pyramid"
        backup = Path(shutil.copytree(metadata, self.box / "earlier"))
        self.take(root)
        prior = self.save(root)
        # Restore canonical files from an actual older snapshot, retaining directory identity.
        for name in ("head.json", "state.json"):
            shutil.copyfile(backup / name, metadata / name)
        (metadata / "events").rename(self.box / "newer-events")
        shutil.copytree(backup / "events", metadata / "events")
        self.expected_decision("rollback-in-place", self.compare(prior, root))

    def test_redirected_metadata(self):
        root, prior = self.plain("P")
        moved = (root / ".pyramid").rename(self.box / "metadata")
        (root / ".pyramid").symlink_to(moved, target_is_directory=True)
        self.expected_decision("redirected-metadata", self.compare(prior, root))
        self.expected_observation("redirected-metadata", self.observe(root))
        nested = self.create(self.box / "nested")
        nested_prior = self.save(nested, "nested-prior.json")
        events = nested / ".pyramid/events"
        outside = events.rename(self.box / "nested-events")
        events.symlink_to(outside, target_is_directory=True)
        self.expected_decision("redirected-metadata", self.compare(nested_prior, nested))
        self.expected_observation("redirected-metadata", self.observe(nested))

    def test_redirected_alias(self):
        original, prior = self.plain("P")
        alias = self.box / "X"
        alias.mkdir()
        (alias / ".pyramid").symlink_to(original / ".pyramid", target_is_directory=True)
        self.expected_decision("redirected-alias", self.compare(prior, alias))
        spelling = self.box / "alias"
        spelling.symlink_to(original, target_is_directory=True)
        self.assertEqual("continuous", self.compare(prior, spelling)["relation"])

    def test_byte_copy(self):
        _, copy_root, prior = self.copied()
        decision = self.compare(prior, copy_root)
        self.expected_decision("byte-copy", decision)
        self.assertTrue(all(task["claim"] is None for task in decision["tasks"]))

    def test_byte_copy_original_gone(self):
        source, target, prior = self.copied()
        shutil.rmtree(source)
        self.expected_decision("byte-copy-original-gone", self.compare(prior, target))
        another = Path(shutil.copytree(target, self.box / "candidate"))
        result = self.compare(prior, target, another)
        self.assertEqual("uncertain", result["relation"])
        self.assertIsNone(result["successor"])
        self.assertEqual({str(target), str(another)}, set(result["review"]))

    def test_divergent_copies(self):
        original = self.create(self.box / "n")
        duplicate = Path(shutil.copytree(original, self.box / "m"))
        self.take(original, actor="first-owner")
        prior = self.save(original)
        self.take(duplicate, actor="second-owner")
        both = self.compare(prior, duplicate)
        self.assertEqual(("separate", str(original)), (both["relation"], both["successor"]))
        shutil.rmtree(original)
        self.expected_decision("divergent-copies", self.compare(prior, duplicate))

    def test_linked_copy(self):
        _, original, prior = self.linked()
        duplicate = Path(shutil.copytree(original, self.box / "duplicate"))
        self.expected_decision("linked-copy", self.compare(prior, duplicate))
        self.assertFalse(self.observe(duplicate)["identities"]["checkout"]["registered"])

    def test_raw_move(self):
        _, original, prior = self.linked()
        moved = original.rename(self.box / "unregistered")
        self.expected_decision("raw-move", self.compare(prior, moved))
        self.git(moved, "worktree", "repair")
        self.assertEqual("continuous", self.compare(prior, moved)["relation"])

    def test_main_moved(self):
        main, root, prior = self.linked()
        main.rename(self.box / "moved-main")
        self.expected_decision("main-moved", self.compare(prior, root))

    def test_snapshot(self):
        root = self.create(self.box / "project")
        prior = self.save(root)
        archived = self.cli(root, "archive", "--actor", "planner", "--reason", "fixture archive")["archive_id"]
        archive = root / ".pyramid/archives" / archived
        self.expected_decision("snapshot", self.compare(prior, archive))
        observed = self.observe(archive)
        self.expected_observation("snapshot", observed)
        self.assertIsNone(observed["guard"])
        staging = root / ".pyramid/local-v1/staging/fixture/copy"
        staging.parent.mkdir(parents=True)
        shutil.copytree(archive, staging)
        staged = self.observe(staging)
        self.assertEqual("snapshot", staged["role"])
        self.assertIsNone(staged["guard"])

    def test_legacy_no_ledger(self):
        root = self.create(self.box / "old-project")
        shutil.rmtree(root / ".pyramid/history")
        self.expected_observation("legacy-no-ledger", self.observe(root))
        prior = self.save(root)
        self.take(root)
        self.expected_decision("legacy-no-ledger", self.compare(prior, root))

    def test_missing_root(self):
        absent = self.box / "missing"
        self.expected_observation("missing-root", self.observe(absent))
        root, prior = self.plain()
        shutil.rmtree(root)
        self.expected_decision("missing-root", self.compare(prior, root), "with_prior")
        self.assertFalse(absent.exists())
        self.assertFalse(root.exists())

    @unittest.skipIf(not hasattr(os, "geteuid") or os.geteuid() == 0, "requires a user subject to POSIX file permissions")
    def test_denied_root(self):
        container = self.box / "restricted"
        container.mkdir()
        root = self.create(container / "target")
        prior = self.save(root)
        for path in (container, root / ".pyramid"):
            with self.subTest(path=path.name):
                saved_mode = stat.S_IMODE(path.stat().st_mode)
                path.chmod(0)
                try:
                    self.expected_decision("denied-root", self.compare(prior, root))
                    self.expected_observation("denied-root", self.observe(root))
                finally:
                    path.chmod(saved_mode)

    def test_uncommitted_event(self):
        root = self.create(self.box / "project")
        metadata = root / ".pyramid"
        head = (metadata / "head.json").read_bytes()
        events = metadata / "events"
        recorded = next(events.glob("*.json"))
        shutil.copyfile(recorded, events / "EVENT-20990101T000000000000Z-AAAAAAAA.json")
        self.assertEqual(head, (metadata / "head.json").read_bytes())
        self.expected_observation("uncommitted-event", self.observe(root))

    def test_stale_guard(self):
        root = self.create(self.box / "project")
        before = self.observe(root)
        (root / "source.txt").write_text("Fixture source changed", encoding="utf-8")
        lock = root / ".pyramid/lock"
        lock.unlink()
        lock.touch()
        with project_lock(project_paths(root)):
            checked = self.read_only(root, "--identity", "--expected-identity", before["guard"])
        self.assertEqual(before["guard"], checked["guard"])
        self.take(root)
        self.read_only(root, "--identity", "--expected-identity", before["guard"],
                       exit_code=CASES["stale-guard"]["expect"]["exit"])
        current = self.observe(root)
        self.assertEqual("task.taken", current["revision"]["event"]["type"])
        self.assertNotEqual(before["guard"], current["guard"])

    def test_inventory_lost(self):
        root, prior = self.plain()
        before = load(prior)
        expected_error = CASES["inventory-lost"]["expect"]["compare_exit"]
        corrupt = dict(before, observed_at="2000-01-01T00:00:00Z")
        for contents in (None, "{", json.dumps(corrupt)):
            with self.subTest(contents=contents if contents in (None, "{") else "edited digest input"):
                prior.unlink(missing_ok=True)
                if contents is not None:
                    prior.write_text(contents, encoding="utf-8")
                self.read_only(root, "--identity", "--prior", prior, exit_code=expected_error)
                actual = self.observe(root)
                for field in before.keys() - {"observed_at", "digest"}:
                    self.assertEqual(before[field], actual[field], field)
                checked = self.read_only(root, "--identity", "--expected-identity", before["guard"])
                self.assertEqual(before["guard"], checked["guard"])

    def test_second_worktree_tracked_metadata(self):
        old, prior = self.tracked("A")
        sibling = self.new_worktree(old, self.box / "C", "fixture-b")
        self.expected_decision("second-worktree-tracked-metadata", self.compare(prior, sibling))

    def test_git_init_in_place(self):
        root, prior = self.plain()
        self.git(root, "init", "--quiet")
        self.expected_decision("git-init-in-place", self.compare(prior, root))

    def test_identity_flags_require_an_unambiguous_operation(self):
        root, prior = self.plain()
        guard = load(prior)["guard"]
        for flags in (("--prior", prior), ("--identity", "--candidate", root),
                      ("--identity", "--prior", prior, "--expected-identity", guard)):
            with self.subTest(flags=flags):
                self.read_only(root, *flags, exit_code=2)

    def test_no_project_does_not_inherit_an_ancestor_policy_or_guard(self):
        root, prior = self.plain()
        child = root / "child"
        child.mkdir()
        (child / ".pyramid").mkdir()
        (child / ".pyramid/lock").touch()
        child_state = self.observe(child)
        self.assertEqual("no-project", child_state["status"])
        self.assertIsNone(child_state["identities"]["project"])
        self.assertIsNone(child_state["guard"])
        judgment = self.compare(prior, child)
        self.assertEqual("separate", judgment["relation"])
        self.assertEqual(str(root), judgment["successor"])
        self.read_only(child, "--identity", "--expected-identity", load(prior)["guard"], exit_code=2)

    def test_v3_created_by_older_release_preserves_committed_context(self):
        repository = PLUGIN.parents[1]
        if GIT is None:
            self.skipTest("requires a local Git release tag")
        release = subprocess.run(
            [GIT, "-C", repository, "archive", "v3.0.0", "plugins/pyramid-task"],
            env=self.env, capture_output=True, timeout=30,
        )
        if release.returncode:
            self.skipTest("v3.0.0 is unavailable in this checkout")
        archive = self.box / "v3.tar"
        archive.write_bytes(release.stdout)
        old = self.box / "release"
        old.mkdir()
        with tarfile.open(archive) as tar:
            tar.extractall(old, filter="data")
        script = old / "plugins/pyramid-task/scripts/pyramid.py"
        root = self.create(self.box / "older-v3", script=script)
        saved = self.observe(root)
        self.assertEqual("verified", saved["status"])
        prior = self.write("pre-take.json", saved)
        self.take(root, script=script)
        decision = self.compare(prior, root)
        self.assertEqual("continuous", decision["relation"])
        self.assertIn("revision", decision["invalidated"])
        self.assertEqual(3, load(root / ".pyramid/project.json")["format_version"])


PLACE = "/volume/project"
OTHER_PLACE = "/other/project"
OBSERVED_AT = "2026-01-01T00:00:00Z"


def synthetic_place(path=PLACE, *, device="1", inode=10, replaced_anchors=False, other_history=False):
    native = f"{device}:{inode}"
    plan = "PLAN-FIXTURE"
    event = {"id": "EVENT-OTHER" if other_history else "EVENT-CLAIM", "sha256": "c" * 64,
             "type": "task.taken", "at": OBSERVED_AT}
    ledger = {"origin": ("e" if other_history else "a") * 64, "chain_sha256": "b" * 64, "entries": 1}
    anchors = [
        {"file": name, "native": f"{device}:{inode + offset}",
         "changed_ns": str(100 + offset + (10 if replaced_anchors else 0))}
        for name, offset in (("lock", 2), ("ledger", 3))
    ]
    observed = seal({
        "observed_at": OBSERVED_AT, "path": path, "root": native, "role": "live", "status": "verified", "reasons": [],
        "identities": {
            "repository": None, "checkout": {"kind": "directory", "native": native, "admin": None, "registered": True},
            "project": {"metadata": f"{device}:{inode + 1}", "anchors": anchors},
            "intent": {"plan_id": plan, "genesis": {
                "id": "EVENT-OTHER-GENESIS" if other_history else "EVENT-GENESIS", "sha256": "d" * 64,
            }},
            "tasks": [{"node_id": TASK, "claim": "f" * 64}],
        },
        "revision": {
            "context_id": "CTX-" + "A" * 32, "plan_revision": 1, "graph_version": 2, "lifecycle": "active",
            "event": event, "ledger": ledger, "head_sha256": "a" * 64,
        },
    })
    evidence = {
        "device": device, "chains": [ledger["chain_sha256"]],
        "events": [{"plan_id": plan, "graph_version": 2, "id": event["id"], "sha256": event["sha256"]}],
    }
    return observed, evidence


def unavailable_place(device, *, exists=False):
    native = f"{device}:77" if exists else None
    checkout = {"kind": "directory", "native": native, "admin": None, "registered": True} if exists else None
    observed = seal({
        "observed_at": OBSERVED_AT, "path": PLACE, "role": "live", "root": native,
        "status": "no-project" if exists else "absent", "reasons": ["project-missing" if exists else "root-missing"],
        "identities": {"repository": None, "checkout": checkout, "project": None, "intent": None, "tasks": []},
        "revision": None,
    })
    return observed, {"device": device, "chains": [], "events": []}


class IdentityPure(unittest.TestCase):
    def test_cli_expectations_have_a_real_cli_test(self):
        tests = {name.removeprefix("test_").replace("_", "-")
                 for name in unittest.TestLoader().getTestCaseNames(IdentityCLI)}
        self.assertEqual(set(), CASES.keys() - tests)

    def test_published_schemas_reject_trailing_line_breaks_on_fixed_fields(self):
        for validator in SCHEMAS.values():
            validator.check_schema(validator.schema)
        observation, _ = synthetic_place()
        validator = SCHEMAS["observation"]
        validator.validate(observation)
        for field in ("root", "digest", "guard"):
            with self.subTest(field=field):
                self.assertFalse(validator.is_valid({**observation, field: observation[field] + "\n"}))
        malformed = copy.deepcopy(observation)
        malformed["revision"]["context_id"] += "\n"
        self.assertFalse(validator.is_valid(malformed))

    def test_pure_decisions_match_the_shared_cases_without_side_effects(self):
        prior, _ = synthetic_place()
        reused = synthetic_place(other_history=True)
        copied = synthetic_place(replaced_anchors=True)
        renumbered = synthetic_place(device="2")
        missing = unavailable_place("1")
        offline = unavailable_place("7")
        empty = unavailable_place("7", exists=True)
        scenarios = {
            "inode-reused-by-other-project": (reused, (), reused),
            "inode-reused-by-copy": (copied, (), copied),
            "device-renumbered-in-place": (renumbered, (), renumbered),
            "device-changed-elsewhere": (synthetic_place(OTHER_PLACE, device="2"), (), missing),
            "volume-offline": (synthetic_place(OTHER_PLACE, inode=40, replaced_anchors=True), (), offline),
            "mountpoint-empty": (empty, (), empty),
            "two-verified": (renumbered, (synthetic_place(OTHER_PLACE),), renumbered),
        }
        self.assertEqual(set(scenarios), {case["id"] for case in FIXTURES["pure_cases"]})
        for case in FIXTURES["pure_cases"]:
            name, expected = case["id"], case["assertions"]
            with self.subTest(case=name):
                args = (prior, *scenarios[name])
                before = copy.deepcopy(args)
                with (
                    patch.object(Path, "open", side_effect=AssertionError("file read in pure decision")),
                    patch.object(os, "stat", side_effect=AssertionError("filesystem in pure decision")),
                    patch.object(subprocess, "run", side_effect=AssertionError("process in pure decision")),
                    patch.object(time, "time", side_effect=AssertionError("clock in pure decision")),
                ):
                    result = decide(*args, decided_at=OBSERVED_AT)
                self.assertEqual(before, args)
                SCHEMAS["decision"].validate(result)
                for field, wanted in expected.items():
                    actual = result["last_known"]["status"] if field == "last_known" else result[field]
                    if field == "reasons":
                        self.assertTrue(set(wanted) <= set(actual), actual)
                    else:
                        self.assertEqual(wanted, actual, field)
