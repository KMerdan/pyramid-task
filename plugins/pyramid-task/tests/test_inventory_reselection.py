"""Only the outer, committed model reselection advances the private inventory."""
from argparse import Namespace
from contextlib import ExitStack
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from unittest.mock import patch

import test_reselection_workflows as workflows
import pyramid_inventory_io as store
import pyramid_schedule as schedule
from pyramid_files import load_json


# Exercise the real CLI process with a fixed local catalog and no provider.
CLI = """
import sys
sys.path.insert(0, sys.argv.pop(1))
import pyramid, pyramid_cli_models
pyramid_cli_models.available_models = lambda host, root: [dict(label=v, value=v) for v in 'abcde']
if sys.argv.pop(1) == 'interrupt':
    import pyramid_reselect_transaction
    def fail(*args):
        raise OSError('registry unavailable')
    pyramid_reselect_transaction.finish_reselection = fail
raise SystemExit(pyramid.main())
"""


class InventoryReselection(workflows.WorkflowCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        home = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        stack.enter_context(patch.dict(
            os.environ, HOME=str(home), XDG_STATE_HOME=str(home / "state"),
            CODEX_HOME=str(home / "codex"), CLAUDE_CONFIG_DIR=str(home / "claude"),
            PYRAMID_USAGE="off", PYRAMID_USAGE_DIR=str(home / "usage"), PYTHONDONTWRITEBYTECODE="1"))
        super().setUp()
        self.shard, = (self.t.files / "inventory").glob("*.json")

    def process(self, *args, code=0, degraded=False, interrupt=False):
        result = subprocess.run(
            [sys.executable, "-B", "-c", CLI, str(workflows.routing.PLUGIN / "scripts"),
             "interrupt" if interrupt else "normal", *args, "--project", str(self.t.root), "--json"],
            cwd=self.t.files, capture_output=True, text=True, timeout=15)
        self.assertEqual(code, result.returncode, result.stderr)
        self.assertEqual(store.WARNING if degraded else "", result.stderr.strip())
        return json.loads(result.stdout)

    def assert_current(self, event):
        head = load_json(self.paths["head"])
        revision = load_json(self.shard)["observation"]["revision"]
        self.assertEqual("plan.models-reselected", event["type"])
        self.assertEqual(event["id"], head["event"]["id"])
        self.assertEqual(event["graph_version"], head["context"]["graph_version"])
        self.assertEqual(event["graph_version"], revision["graph_version"])
        self.assertEqual(event["id"], revision["event"]["id"])
        self.assertEqual(head["event"]["sha256"], revision["event"]["sha256"])

    def test_commit_is_immediate_and_a_late_refresh_cannot_revert_it(self):
        old = load_json(self.paths["head"])["event"]["id"]
        before = self.shard.read_bytes()
        preview = self.process(*self.args())
        stale = dict(preview, preview_sha256="0" * 64)
        self.assertFalse(self.process(*self.args(preview=stale), code=2)["ok"])
        self.assertEqual(before, self.shard.read_bytes())
        result = self.process(*self.args(preview=preview))
        self.assert_current(result["event"])
        published = self.shard.read_bytes()
        self.assertEqual("current", store.refresh(self.t.root, event_id=old))
        self.assertEqual(published, self.shard.read_bytes())

    def test_one_event_hook_without_outer_resource_maintenance(self):
        resources = workflows.ResourceCase()
        resources.root, resources.seq = self.t.root, 0
        resources.held()
        generation = resources.inspect()["generation"]
        with patch.object(schedule, "refresh") as maintenance, \
             patch.object(store, "after_commit", wraps=store.after_commit) as hook, \
             patch.object(store, "refresh", wraps=store.refresh) as publish, \
             patch("pyramid_plan_bundle.compile_project", side_effect=OSError("projection unavailable")):
            result = self.change()
        self.assertEqual("pending", result["projection_status"])
        hook.assert_called_once_with(self.t.root, result)
        publish.assert_called_once_with(self.t.root, event_id=result["event"]["id"])
        maintenance.assert_not_called()
        self.assertEqual(generation + 1, resources.inspect()["generation"])
        self.assert_current(result["event"])

    def test_status_text_or_unrelated_event_cannot_trigger_a_refresh(self):
        event = {"type": "plan.models-reselected", "id": "test"}
        for action, apply, code, candidate in (
            ("reselect", True, 0, None), ("reselect", True, 0, dict(event, id="")),
            ("reselect", True, 0, dict(event, id="  ")), ("reselect", True, 0, dict(event, id=1)),
            ("reselect", True, 0, dict(event, type="task.taken")), ("reselect", True, 2, event),
            ("reselect", False, 0, event), ("catalog", True, 0, event),
        ):
            args = Namespace(command="models", project=self.t.root, action=action, apply=apply)
            data = {"status": "applied", "event": candidate}
            with self.subTest(args=args, code=code, event=candidate), patch.object(store, "after_commit") as hook:
                schedule.dispatch_project(args, lambda _: (data, code), self.t.root)
                hook.assert_not_called()

    def test_unsafe_directory_preserves_commit_and_old_shard(self):
        before = self.shard.read_bytes()
        self.shard.parent.chmod(0o755)
        result = self.process(*self.args(preview=self.cli(*self.args())), degraded=True)
        self.assertEqual("applied", result["status"])
        self.assertEqual(load_json(self.paths["head"])["event"]["id"], result["event"]["id"])
        self.assertEqual(before, self.shard.read_bytes())
        self.assertTrue(self.process("validate")["valid"])

    def test_unconfirmed_marker_stops_before_observation(self):
        before = self.shard.read_bytes()
        marker = self.paths["reselection"]
        lstat = Path.lstat

        def inspect(path):
            if path != marker:
                return lstat(path)
            if error:
                raise PermissionError("cannot inspect marker")
            return self.shard.lstat()  # Presence alone suffices, even without readable contents.

        for error in (True, False):
            with self.subTest(error=error), patch.object(Path, "lstat", inspect), \
                 patch.object(store.source, "observe", side_effect=AssertionError("unsafe observation")):
                with self.assertRaises((OSError, store.PyramidError)):
                    store.refresh(self.t.root)
                self.assertEqual(before, self.shard.read_bytes())

    def test_pending_finish_preserves_marker_until_validate_then_reconciles(self):
        before = self.shard.read_bytes()
        result = self.process(*self.args(preview=self.cli(*self.args())), interrupt=True, degraded=True)
        self.assertEqual(("applied", "pending"), (result["status"], result["recovery_status"]))
        self.assertEqual(load_json(self.paths["head"])["event"]["id"], result["event"]["id"])
        self.assertTrue(self.paths["reselection"].is_file())
        self.assertEqual(before, self.shard.read_bytes())
        self.assertTrue(self.process("validate")["valid"])
        self.assertFalse(self.paths["reselection"].exists())
        self.assertEqual("updated", store.refresh(self.t.root, event_id=result["event"]["id"]))
        self.assert_current(result["event"])
