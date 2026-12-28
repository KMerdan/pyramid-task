"""Exercise the outer coordinator, including fault and retry boundaries."""
from argparse import Namespace
from unittest.mock import Mock, patch

from test_resources import ResourceCase, core, resources, NATIVE, HOLD, RELEASE, RESERVE
import pyramid
import pyramid_schedule as schedule

NODE = "RESEARCH-101"


class Scheduling(ResourceCase):
    def cli(self, command, *args):
        parsed = pyramid.build_parser().parse_args([command, "--project", str(self.root),
                                                     "--actor", "worker", *args])
        result, code = pyramid.run(parsed)
        self.assertEqual(0, code)
        return result

    def test_entire_dispatch_catalog(self):
        catalog = set(pyramid.build_parser().get_default("command_catalog"))
        self.assertEqual(catalog, schedule.NO_MAINTENANCE | schedule.MUTATIONS | {"resources", "storage"})
        self.held()
        for cmd in sorted(schedule.NO_MAINTENANCE | schedule.MUTATIONS):
            for apply in (True, False) if cmd in schedule.PREVIEWS else (False,):
                args = Namespace(command=cmd, apply=apply, project=str(self.root))
                with self.subTest(cmd=cmd, apply=apply), patch.object(schedule, "refresh") as hook:
                    schedule.dispatch(args, lambda _: ({}, 0))
                    mutation = cmd in schedule.MUTATIONS and (cmd not in schedule.PREVIEWS or apply)
                    self.assertEqual(int(mutation), hook.call_count)
                    hook.reset_mock()
                    schedule.dispatch(args, lambda _: ({}, 1))
                    hook.assert_not_called()
                    with self.assertRaises(core.PyramidError):
                        schedule.dispatch(args, Mock(side_effect=core.PyramidError("guard")))
                    hook.assert_not_called()
        for key in ("archive", "close", "create", "new-intent"):
            self.assertFalse(schedule.switched(key, {"reset": None}))
        self.assertTrue(schedule.switched("new-intent", {"reset": {"status": "reset"}}))

    def test_pause_resume_release_and_take_preserve_consumers(self):
        self.held()
        self.act("hold", HOLD, "check")
        self.cli("take", "--node", NODE)
        handoff = self.root.parent / "handoff.json"
        from test_resources import PLUGIN
        handoff.write_bytes((PLUGIN / "assets/example-handoff-draft.json").read_bytes())
        self.cli("pause", "--node", NODE, "--handoff", str(handoff), "--reason", "stop",
                 "--mode", "handoff")
        self.assertEqual(["check", "host"], self.record()["consumers"])
        self.cli("resume", "--node", NODE)
        self.cli("update", "--node", NODE, "--status", "release")
        self.assertEqual("held", self.record()["claim"])
        self.act("release", RELEASE)
        self.act("release", RELEASE, "check")
        self.cli("take", "--next")
        self.assertEqual("unknown", self.record()["claim"])

    def test_post_commit_failure_does_not_repeat_task(self):
        self.held()
        with patch.object(resources, "publish", side_effect=OSError("full")):
            output = self.cli("take", "--node", NODE)
        self.assertEqual("protected", output["resource_status"])
        self.assertIsNone(self.inspect()["claims"])
        self.assertEqual("worker", core.load_project(self.root)[2]["nodes"][NODE]["owner"])
        self.act("reconcile")
        self.assertEqual("unknown", self.record()["claim"])

    def test_reset_and_restore_only_refresh_once(self):
        self.held()
        self.act("release", RELEASE)
        plan = core.load_json(self.meta / "plan.json")
        plan["plan_id"] = "PLAN-002"
        import json
        path = self.root.parent / "next.json"
        path.write_text(json.dumps(plan))
        before = self.inspect()["generation"]
        archive = self.cli("reset", "--plan", str(path), "--reason", "next")["previous_archive"]
        self.assertEqual(before + 1, self.inspect()["generation"])
        self.cli("restore", "--archive", archive, "--reason", "rollback")
        self.assertEqual(before + 2, self.inspect()["generation"])
        self.assertEqual("unknown", self.record()["claim"])


class Recovery(ResourceCase):
    def observe(self, result, native=NATIVE, actor="host"):
        request = self.request(actor=actor)
        request["observation"] = dict(resource_id="r1", result=result, identity=native,
                                      receipt="0" * 64)
        return resources.command(self.root, "reconcile", request, apply=True)

    def end(self, callback, **overrides):
        options = dict(actor="host", rid="r1", identity=NATIVE, expected=self.inspect()["expected"],
                       authorization=True, handoff=True, check_and_remove=callback)
        return resources.host_teardown(self.root, **{**options, **overrides})

    def test_missing_creation_and_offline_recovery(self):
        self.act("register", RESERVE)
        self.observe("not-created", None)
        self.act("register", RESERVE)
        self.observe("present")
        self.observe("offline")
        self.assertEqual("unknown", self.record()["claim"])
        with self.assertRaises(core.PyramidError):
            self.observe("present", "a" * 64)
        self.observe("present")
        self.assertEqual(["host"], self.record()["consumers"])
        with self.assertRaises(core.PyramidError):
            self.observe("removed")

    def test_exclusion_waits_for_last_release_and_guards(self):
        self.held()
        callback = Mock()
        with self.assertRaises(core.PyramidError):
            self.end(callback)
        self.act("release", RELEASE)
        before = self.inspect()["expected"]
        for option in ({"authorization": False}, {"handoff": False}, {"identity": "2"*64}):
            with self.assertRaises(core.PyramidError):
                self.end(callback, **option)
        self.act("hold", HOLD, "new")
        with self.assertRaisesRegex(core.PyramidError, "Stale"):
            self.end(callback, expected=before)
        callback.assert_not_called()

    def test_verified_receipt_and_interrupted_ack(self):
        self.held()
        self.act("release", RELEASE)
        with self.assertRaises(OSError):
            self.end(Mock(side_effect=OSError("offline")))
        self.assertEqual("failed", self.record()["operation"])
        with self.assertRaises(KeyboardInterrupt):
            self.end(Mock(side_effect=KeyboardInterrupt()))
        self.assertEqual("pending", self.record()["operation"])
        with self.assertRaises(core.PyramidError):
            self.end(Mock())
        self.assertEqual(1, self.observe("removed")["summary"]["verified_cleaned"])

    def test_bounded_completed_registrations(self):
        for _ in range(12):
            self.held()
            self.act("release", RELEASE)
            out = self.end(lambda item: dict(identity=NATIVE, absent=True, evidence="e"*64))
        self.assertEqual(out["claims"]["resources"], [])
        self.assertEqual(out["summary"]["verified_cleaned"], 12)
        self.assertLess(self.db.stat().st_size + self.out.stat().st_size, 65536)


class CoverageScheduling(ResourceCase):
    def test_only_recorded_collections_refresh_registered_resources(self):
        self.held()
        for apply, code, expected in [(False, 0, 0), (True, 0, 1), (True, 1, 1), (True, 2, 0)]:
            args = Namespace(command="coverage", apply=apply, project=str(self.root))
            with self.subTest(collect=apply, code=code), patch.object(schedule, "refresh") as hook:
                schedule.dispatch(args, lambda _: (dict(schema="pyramid-coverage-status-v1"), code))
                self.assertEqual(expected, hook.call_count)
