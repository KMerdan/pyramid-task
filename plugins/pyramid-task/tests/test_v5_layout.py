import unittest
import test_v5_storage as base
from pyramid_layout import layout, project_paths, load_project, PyramidError


class Layout(unittest.TestCase):
    setUp = base.StorageTests.setUp

    def test_migrate_interrupt_and_rollback(self):
        before = base.snapshot(self.root)
        preview = layout(self.root)
        self.assertEqual(base.snapshot(self.root), before)
        token = preview["source"]
        def stop(step):
            if step == "project.json":
                raise InterruptedError()
        with self.assertRaises(InterruptedError):
            layout(self.root, "apply", "owner", token, stop)
        with self.assertRaisesRegex(PyramidError, "interrupted"):
            load_project(self.root)
        layout(self.root, "apply", "owner", token)
        self.assertTrue(load_project(self.root)[0]["graph"].is_file())
        self.assertEqual(project_paths(self.root)["graph"].parent.name, "views")
        layout(self.root, "rollback", "owner", token)
        self.assertEqual(base.snapshot(self.root), before)

    def test_refuse_new_work_and_preserve_archive(self):
        token = layout(self.root)["source"]
        layout(self.root, "apply", "owner", token)
        base.core.take_task(self.root, "worker", nid="RESEARCH-101")
        with self.assertRaises(PyramidError):
            layout(self.root, "rollback", "owner", token)
        self.assertTrue(load_project(self.root)[0]["ready"].exists())

    def test_reject_held_claim(self):
        base.core.take_task(self.root, "worker", nid="RESEARCH-101")
        base.core.pause_task(self.root, "RESEARCH-101", "worker", "hold", self.fx.handoff_for(),
                             mode="hold", resume_minutes=60)
        with self.assertRaisesRegex(PyramidError, "claims"):
            layout(self.root)

    def test_archive_round_trip(self):
        layout(self.root, "apply", "owner", layout(self.root)["source"])
        plan = base.rt.load_json(self.fx.example)
        plan["plan_id"] = "PLAN-002"
        reset = base.core.reset_project(self.root, self.fx.write_json("next.json", plan), "owner", "next")
        self.assertEqual(project_paths(self.root)["graph"].parent.name, "views")
        base.core.restore_project(self.root, reset["previous_archive"], "owner", "restore")
        self.assertTrue(load_project(self.root)[0]["graph"].is_file())

    def test_crash_boundaries(self):
        for stop in ("prepared", "verified"):
            token = layout(self.root)["source"]
            def interrupt(step):
                if step == stop:
                    raise InterruptedError
            with self.assertRaises(InterruptedError):
                layout(self.root, "apply", "owner", token, interrupt)
            layout(self.root, "rollback", "owner", token)
            self.assertTrue(load_project(self.root)[0]["graph"].is_file())

    def test_receipt_corruption_prevents_staging(self):
        from pyramid_files import write_json
        paths = project_paths(self.root)
        write_json(paths["meta"] / "model-runs" / "unexpected.json", {"schema": "invalid"})
        before = base.snapshot(self.root)
        with self.assertRaisesRegex(PyramidError, "receipt"):
            layout(self.root)
        self.assertEqual(base.snapshot(self.root), before)
