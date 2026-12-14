"""No background side effects. Inventory never substitutes for live checks."""
import json
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import jsonschema

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import storage_46_fixtures as fx
PLUGIN = fx.ROOT / "plugins/pyramid-task"
fx.select(PLUGIN)
import pyramid
import pyramid_core as core
import pyramid_storage_plan as storage


def cli(root, *args):
    return pyramid.run(pyramid.build_parser().parse_args([*args, "--project", str(root)]))[0]


class StoragePlan(unittest.TestCase):
    def test_bounded_status_active_growth_and_previews(self):
        with fx.basic() as case:
            root = case.root
            first = cli(root, "storage", "status")
            jsonschema.validate(first, core.load_json(PLUGIN / "schemas/storage-status.schema.json"))
            previous = first["groups"]["events"]["logical"]
            fx.single_intent(case, 2)
            before = fx.digest(root)
            value = cli(root, "storage", "status", "--prior-event-bytes", str(previous))
            self.assertGreater(value["event_delta"], 0)
            self.assertIn("truncated", storage.status(root, 2)["warnings"])
            self.assertIsNone(cli(root, "storage", "maintain")["candidate"])
            self.assertEqual(before, fx.digest(root))

    def test_a_b_c_without_hint(self):
        with fx.basic() as case:
            fx.external_evidence(case.root)
            a, b = fx.successive(case)
            before = fx.digest(case.root)
            plan = cli(case.root, "storage", "plan")
            jsonschema.validate(plan, core.load_json(PLUGIN / "schemas/storage-plan.schema.json"))
            self.assertEqual(a, plan["candidate"])
            self.assertEqual([a, b], [r["archive_id"] for r in plan["archives"]])
            self.assertEqual(["recent-rollback"], plan["archives"][1]["blockers"])
            self.assertEqual(11, plan["archives"][0]["evidence"]["external"])
            self.assertEqual("dispatchable", cli(case.root, "storage", "maintain", "--idle")["deferred"])
            with storage.pin(case.root / ".pyramid/archives" / a):
                self.assertIn("pinned", storage.plan_storage(case.root)["archives"][0]["blockers"])
            with storage.pin(case.root):
                self.assertEqual("busy", storage.plan_storage(case.root)["deferred"])
            with patch.object(storage.shutil, "disk_usage", return_value=SimpleNamespace(free=1)):
                plan = storage.plan_storage(case.root)
                self.assertIn("low-space", plan["archives"][0]["blockers"])
                self.assertGreater(plan["archives"][0]["space"]["shortfall"], 0)
            self.assertEqual(before, fx.digest(case.root))
            fx.git_fixture(case.root, True)
            self.assertIn("git-tracked", storage.plan_storage(case.root)["archives"][0]["blockers"])

    def test_missing_proof_and_interrupted_archives(self):
        with fx.basic() as case:
            fx.successive(case)
            base = case.root / ".pyramid/archives"
            (base / "partial").mkdir()
            result = storage.plan_storage(case.root)
            self.assertIsNone(result["candidate"])
            self.assertIn("incomplete-or-invalid", result["archives"][0]["blockers"])
            self.assertIn("missing-evidence", result["archives"][1]["blockers"])
        with fx.basic() as case:
            fx.successive(case, count=1, completed=False)
            result = storage.plan_storage(case.root)
            self.assertIn("not-completed", result["archives"][0]["blockers"])

    def test_idle_pending_check_and_claim(self):
        with fx.basic() as case:
            core.take_task(case.root, "worker", nid=fx.NODE)
            self.assertEqual("active-or-paused", storage.plan_storage(case.root, idle=True)["deferred"])
            core.update_task(case.root, fx.NODE, "worker", "implemented",
                             result_path=case.result_for(fx.NODE, ["AC-101-01"]))
            self.assertEqual("pending-check", storage.plan_storage(case.root, idle=True)["deferred"])

    def test_single_hint_after_switch_and_inert_archive(self):
        with fx.basic() as case:
            root = case.root
            local = root / storage.LOCAL
            local.mkdir()
            marker = local / "review.json"
            cli(root, "archive", "--actor", "owner", "--reason", "test")
            self.assertFalse(marker.exists())
            plan = {**core.load_json(case.example), "plan_id": "PLAN-002"}
            path = str(case.write_json("next.json", plan))
            args = ["new-intent", "--actor", "owner", "--reason", "next", "--plan", path]
            preview = cli(root, *args, "--preview")
            self.assertFalse(marker.exists())
            import pyramid_resources
            with patch.object(pyramid_resources, "durable", wraps=pyramid_resources.durable) as hook:
                cli(root, *args, "--apply", "--approved-by", "owner", "--approval-reference", "test",
                    "--approved-new-intent-sha256", preview["new_intent_sha256"])
                self.assertEqual(1, hook.call_count)
            self.assertEqual(core.load_json(root / ".pyramid/head.json")["context"]["id"],
                             json.loads(marker.read_bytes())["context_id"])
