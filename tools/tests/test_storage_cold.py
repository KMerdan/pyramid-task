"""Power loss, native pins, upgrade/downgrade and copy retirement gates."""
from base64 import b64decode
import json
import shutil
import subprocess
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import jsonschema

from test_storage_plan import cli, core, fx, PLUGIN, storage
import pyramid_cold as cold
import pyramid_storage_transaction as tx
from pyramid_packing import pack
from pyramid_pack_io import package
from pyramid_resources import command


class ColdTransitions(unittest.TestCase):
    def setUp(self):
        ctx = fx.basic()
        case = ctx.__enter__()
        self.addCleanup(ctx.__exit__, None, None, None)
        self.root = case.root.resolve()
        fx.external_evidence(self.root)
        self.a, self.b = fx.successive(case)
        self.source = self.root / ".pyramid/archives" / self.a
        self.snapshot = fx.capture(self.source)
        self.history = fx.digest(self.root / ".pyramid/history/records")
        pack(self.root, self.a)
        self.bundle = package(self.root, self.a)
        self.backup = shutil.copytree(self.bundle, self.root.parent / "backup")
        self.preview = cold.offload(self.root, self.a, self.backup)

    def remove_copy(self):
        return cli(self.root, "storage", "offload", "--archive", self.a, "--backup", str(self.backup),
                   "--apply", "--expected", self.preview["expected"], "--exclusive")

    def cut(self, action, phase):
        code = """
import sys, os
import pyramid_storage_transaction as tx
import pyramid_plan_lifecycle as lifecycle
import pyramid_cold as cold
root, name, backup, expected, phase, action = sys.argv[1:]
def exit_at(label):
    if label == phase:
        os._exit(88)
tx.boundary = exit_at
if action == 'restore':
    lifecycle.restore_project(root, name, 'owner', 'recovery')
elif action == 'materialize':
    cold.materialize(root, name)
else:
    cold.offload(root, name, backup, apply=True, expected=expected, exclusive=True)
"""
        result = subprocess.run([sys.executable, "-B", "-c", code, self.root, self.a, self.backup,
                                 self.preview["expected"], phase, action], cwd=PLUGIN / "scripts")
        self.assertEqual(result.returncode, 88, phase)
        jsonschema.validate(core.load_json(self.root / tx.MARKER),
                            core.load_json(PLUGIN / "schemas/storage-switch.schema.json"))
        with self.assertRaisesRegex(core.PyramidError, "recover"):
            cli(self.root, "validate")
        return cli(self.root, "storage", "recover")["expected"]

    def resume(self, token):
        with self.assertRaisesRegex(core.PyramidError, "Stale"):
            tx.recover(self.root, apply=True, expected="wrong")
        self.assertEqual("recovered", cli(self.root, "storage", "recover", "--apply",
                                          "--expected", token)["status"])
        self.assertEqual("consistent", tx.recover(self.root)["status"])

    def test_read_restore_and_downgrade(self):
        before = (self.source / "manifest.json").read_bytes()
        result = self.remove_copy()
        self.assertGreater(result["net_allocated"], 0)
        self.assertFalse(self.source.exists())
        query = cli(self.root, "storage", "read", "--archive", self.a, "--member", "manifest.json")
        self.assertEqual(before, b64decode(query["base64"]))
        self.assertFalse(self.source.exists())
        entry = cli(self.root, "lifecycle")["packaged_archives"][0]
        self.assertFalse(entry["directory_present"])
        self.assertEqual("PLAN-001", entry["plan_id"])
        self.assertEqual(1, len(core.inspect_lifecycle(self.root)["archives"]))
        restored = cli(self.root, "restore", "--archive", "PLAN-001", "--actor", "owner",
                       "--reason", "verify")
        fx.prove_restore(self.root, self.snapshot, self.history)
        rollback = self.source.parent / restored["previous_archive"]
        self.assertEqual("PLAN-003", fx.capture(rollback)["plan_id"])
        self.assertEqual("PLAN-002", fx.capture(self.source.parent / self.b)["plan_id"])
        self.assertFalse(self.source.exists())
        self.assertEqual("materialized", cli(self.root, "storage", "materialize",
                                             "--archive", self.a)["status"])
        self.assertEqual(self.snapshot, fx.capture(self.source))
        self.assertEqual("already-materialized", cold.materialize(self.root, self.a)["status"])

    def test_stale_approval_native_pins_and_backup(self):
        with self.assertRaises(core.PyramidError):
            cold.offload(self.root, self.a, self.bundle)
        with self.assertRaises(core.PyramidError):
            cold.offload(self.root, self.a, self.backup, apply=True, expected=self.preview["expected"])
        with storage.pin(self.source), self.assertRaises(core.PyramidError):
            self.remove_copy()
        core.take_task(self.root, "worker", nid=fx.NODE)
        with self.assertRaisesRegex(core.PyramidError, "Stale"):
            self.remove_copy()
        (self.backup / "members.zip").unlink()
        with self.assertRaises(core.PyramidError):
            self.remove_copy()
        self.assertEqual(self.snapshot, fx.capture(self.source))

    def test_missing_package_or_evidence_and_low_space(self):
        self.remove_copy()
        before = fx.capture(self.root)
        with patch.object(storage.shutil, "disk_usage", return_value=SimpleNamespace(free=1)):
            with self.assertRaises(core.PyramidError):
                core.restore_project(self.root, self.a, "worker", "test")
        (self.root / "evidence/RESEARCH-101.txt").write_text("changed")
        with self.assertRaisesRegex(core.PyramidError, "External proof"):
            core.restore_project(self.root, self.a, "worker", "test")
        (self.bundle / "members.zip").unlink()
        with self.assertRaises(core.PyramidError):
            cold.materialize(self.root, self.a)
        self.assertEqual(before, fx.capture(self.root))
        self.assertFalse((self.root / tx.MARKER).exists())

    def test_offload_power_loss_returns_to_directory(self):
        for phase in ("staging", "prepared", "saved"):
            self.resume(self.cut("offload", phase))
            self.assertEqual(self.snapshot, fx.capture(self.source))
        self.resume(self.cut("offload", "verified"))
        self.assertFalse(self.source.exists())
        self.resume(self.cut("materialize", "installed"))
        self.assertEqual(self.snapshot, fx.capture(self.source))

    def test_recovery_protects_newer_work(self):
        self.remove_copy()
        guard = self.cut("restore", "saved")
        plan = self.root / ".pyramid/plan.json"
        plan.write_text('{"thirdGeneration":true}')
        with self.assertRaisesRegex(core.PyramidError, "Concurrent"):
            tx.recover(self.root, apply=True, expected=guard)
        self.assertEqual({"thirdGeneration": True}, json.loads(plan.read_text()))
        self.assertTrue((self.root / tx.MARKER).exists())

    def test_restore_before_cutover_retains_original(self):
        self.remove_copy()
        original = fx.capture(self.root)
        self.resume(self.cut("restore", "staging"))
        self.assertEqual(original, fx.capture(self.root))

    def test_interrupted_downgrade_keeps_current_intent(self):
        original = fx.capture(self.root)
        self.remove_copy()
        for phase in ("staging", "prepared", "installed", "verified"):
            with self.subTest(phase=phase):
                if self.source.exists():
                    self.preview = cold.offload(self.root, self.a, self.backup)
                    self.remove_copy()
                self.resume(self.cut("materialize", phase))
                self.assertEqual(original, fx.capture(self.root))
                self.assertEqual(phase != "staging", self.source.exists())
                if self.source.exists():
                    self.assertEqual(self.snapshot, fx.capture(self.source))
                self.assertEqual("verified", cli(self.root, "storage", "verify",
                                                 "--archive", self.a)["status"])

    def test_no_permission_replay_and_no_auto_cleanup(self):
        self.remove_copy()
        for action, values in (
            ("register", dict(scope="project", kind="temporary", ownership="created-exclusive",
                              recovery="disposable", reason="test")),
            ("hold", dict(identity="a" * 64)),
            ("release", dict(identity="a" * 64, reason="done")),
        ):
            current = command(self.root, "inspect")
            command(self.root, action, dict(expected=current["expected"], actor="host",
                    operation_id=action, resource_id="environment", values=values))
        cli(self.root, "restore", "--archive", self.a, "--actor", "owner", "--reason", "test")
        self.assertEqual("unknown", command(self.root, "inspect")["claims"]["resources"][0]["claim"])
        self.assertFalse((self.root / tx.MARKER).exists())

    def run_interruption(self, phase):
        self.remove_copy()
        self.resume(self.cut("restore", phase))
        fx.prove_restore(self.root, self.snapshot, self.history)
        self.assertEqual("unenrolled", command(self.root, "inspect")["status"])

    def test_restore_prepared(self):
        self.run_interruption("prepared")

    def test_restore_old_saved(self):
        self.run_interruption("saved")

    def test_restore_partly_installed(self):
        self.run_interruption("installed")

    def test_restore_verified(self):
        self.run_interruption("verified")
