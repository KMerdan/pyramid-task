"""A release is advisory. Stale, copied and partial data must fail closed."""
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import jsonschema

PLUGIN = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PLUGIN / "scripts"))
import pyramid_core as core
import pyramid_resources as resources
from pyramid_local import fingerprint

NATIVE = fingerprint(["example-engine", "container", "immutable-id"])
RESERVE = dict(kind="docker.container", scope="task", task="RESEARCH-101",
               reason="test", ownership="created-exclusive", recovery="disposable")
HOLD = {"identity": NATIVE}
RELEASE = {**HOLD, "reason": "handoff"}


class ResourceCase(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / "project"
        self.meta = self.root / ".pyramid"
        self.db = self.root / resources.REGISTRY
        self.out = self.root / resources.PUBLIC
        self.seq = 0
        core.create_project(self.root, PLUGIN / "assets/example-plan.json", "owner")

    def inspect(self):
        return resources.command(self.root, "inspect")

    def request(self, values=None, actor="host", rid="r1"):
        self.seq += 1
        data = dict(operation_id=f"op{self.seq}", expected=self.inspect()["expected"], actor=actor)
        if values is not None:
            data.update(resource_id=rid, values=values)
        return data

    def act(self, action, *args, **kwargs):
        return resources.command(self.root, action, self.request(*args, **kwargs), apply=True)

    def record(self):
        return self.inspect()["claims"]["resources"][0]

    def held(self):
        self.act("register", RESERVE)
        self.act("hold", HOLD)


class Resources(ResourceCase):
    def test_contract_and_v3_immutability(self):
        before = {p: p.read_bytes() for p in self.meta.rglob("*") if p.is_file()}
        self.assertEqual(self.inspect()["status"], "unenrolled")
        self.act("register", RESERVE)
        self.assertEqual(self.record()["claim"], "unknown")
        self.act("hold", HOLD)
        for name, path in (("resource-registry", self.db), ("resource-claims", self.out)):
            schema = core.load_json(PLUGIN / "schemas" / f"{name}.schema.json")
            jsonschema.validate(core.load_json(path), schema)
            with self.assertRaises(jsonschema.ValidationError):
                jsonschema.validate({**core.load_json(path), "deletable": True}, schema)
            self.assertNotIn(str(self.root), path.read_text())
        self.assertEqual(before, {p: p.read_bytes() for p in before})
        archive = Path(core.archive_project(self.root, "owner", "test")["archive"])
        for key in (resources.REGISTRY, resources.PUBLIC, resources.SEAL):
            self.assertFalse((archive / key).exists())

    def test_consumers_and_fresh_guards(self):
        self.held()
        old = self.request(RELEASE)
        self.act("hold", HOLD, "review")
        with self.assertRaisesRegex(core.PyramidError, "Stale"):
            resources.command(self.root, "release", old)
        self.act("release", RELEASE)
        self.assertEqual(self.record()["claim"], "held")
        with self.assertRaises(core.PyramidError):
            self.act("release", RELEASE)
        self.act("release", RELEASE, "review")
        self.assertEqual(self.record()["claim"], "released")
        old_claim = self.out.read_bytes()
        with self.assertRaises(core.PyramidError):
            self.act("hold", {"identity": "1" * 64})
        self.act("hold", HOLD)
        self.out.write_bytes(old_claim)
        self.assertIsNone(self.inspect()["claims"])

    def test_serialization_and_exact_retries(self):
        self.held()
        args = [self.request(HOLD, actor) for actor in ("x", "y")]

        def attempt(req):
            try:
                return resources.command(self.root, "hold", req)
            except core.PyramidError:
                return None

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(attempt, args))
        self.assertEqual(1, results.count(None))
        index = 1 - results.index(None)
        self.assertEqual(results[index], attempt(args[index]))
        self.assertIsNone(attempt({**args[index], "actor": "other"}))

    def test_copied_and_missing_registry(self):
        self.held()
        self.act("release", RELEASE)
        copy = self.root.parent / "copy"
        shutil.copytree(self.root, copy)
        self.assertIsNone(resources.command(copy, "inspect")["claims"])
        self.db.unlink()
        self.assertIsNone(self.inspect()["claims"])
        with self.assertRaises(core.PyramidError):
            resources.command(self.root, "reconcile", {}, apply=True)

    def test_out_of_band_head_and_registry_rollback(self):
        self.held()
        old = self.db.read_bytes()
        self.act("release", RELEASE)
        self.db.write_bytes(old)
        self.assertIsNone(self.inspect()["claims"])
        with self.assertRaisesRegex(core.PyramidError, "rollback"):
            self.act("reconcile")

    def test_unobserved_writer(self):
        self.held()
        self.act("release", RELEASE)
        core.take_task(self.root, "worker", nid="RESEARCH-101")
        self.assertIsNone(self.inspect()["claims"])
        self.act("reconcile")
        self.assertEqual("unknown", self.record()["claim"])

    def test_projection_rebuild_and_invalid_input(self):
        for bad in ({"path": "/private"}, {"task": "does-not-exist"}, {"reason": "run something"},
                    {"identity": NATIVE}, {"ownership": "invalid"}):
            with self.assertRaises(core.PyramidError):
                self.act("register", {**RESERVE, **bad})
        self.held()
        self.out.write_text("{")
        self.assertIsNone(self.inspect()["claims"])
        self.act("reconcile")
        self.assertEqual("held", self.record()["claim"])

    def test_interrupted_publication(self):
        for barrier in range(1, 5):
            with self.subTest(write=barrier):
                rid = f"r{barrier}"
                values = {"identity": fingerprint(rid)}
                self.act("register", RESERVE, rid=rid)
                self.act("hold", values, rid=rid)
                self.act("release", {**values, "reason": "done"}, rid=rid)
                request = self.request(values, "observer", rid)
                actual = resources.durable
                writes = []

                def fail(path, data):
                    writes.append(path)
                    if len(writes) == barrier:
                        raise OSError("full")
                    actual(path, data)

                with patch.object(resources, "durable", fail), self.assertRaises(OSError):
                    resources.command(self.root, "hold", request)
                if barrier > 1:
                    self.assertIsNone(self.inspect()["claims"])
                if barrier == 2:
                    self.act("reconcile")
                    self.assertEqual("unknown", self.record()["claim"])

                elif barrier > 2:
                    resources.command(self.root, "hold", request)
                    self.assertEqual("current", self.inspect()["status"])

    def test_git_refuses_unignored_or_tracked(self):
        def git(*args):
            subprocess.run(["git", "-C", self.root, *args], capture_output=True, check=True)
        git("init")
        with self.assertRaisesRegex(core.PyramidError, "Git-ignored"):
            self.inspect()
        (self.root / ".gitignore").write_text("/.pyramid/local-v1/\n/.pyramid/resource-claims.json\n")
        self.held()
        git("add", "-f", resources.PUBLIC)
        with self.assertRaisesRegex(core.PyramidError, "Git-ignored"):
            self.inspect()

    def test_real_cli_preview_and_write(self):
        request = self.root.parent / "req.json"
        request.write_text(json.dumps(self.request(RESERVE)))

        def cli(action, *args):
            return json.loads(subprocess.check_output([sys.executable, "-B", PLUGIN / "scripts/pyramid.py",
                              "resources", action, "--project", self.root, *args]))
        self.assertEqual(cli("reconcile")["registered"], [])
        self.assertFalse(self.db.exists())
        self.assertEqual(cli("register", "--request", request), cli("inspect"))
