"""Deterministic Docker host tests plus an isolated, explicitly selected engine."""
from dataclasses import replace
import os
import sys
import unittest
from unittest.mock import patch
import uuid

from test_resources import PLUGIN, ResourceCase, core
sys.path.insert(0, str(PLUGIN / "hosts"))
import docker_host as docker


class Engine:
    def __init__(self):
        self.name = "engine-a"
        self.online = True
        self.result = "removed"
        self.removals = []
        self.changes = {}

    def engine(self):
        if not self.online:
            raise core.PyramidError("Offline")
        return self.name

    def inspect(self, kind, native_id):
        return {**dict(kind=kind, native_id=native_id, label="r1", running=False,
                       references=[], tags=["app:test"] if kind == "image" else [],
                       digests=[]), **self.changes}

    def remove(self, binding):
        self.removals.append(binding)

    def outcome(self, binding, rid):
        return self.result


class DockerCases(ResourceCase):
    def setup_binding(self, kind, ownership="created-exclusive", scope="task"):
        self.engine = Engine()
        image = kind == "image"
        self.binding = docker.Binding("engine-a", kind, ("sha256:" if image else "") + "a"*64,
                                      "app:test" if image else None, rebuild="b"*64 if image else None)
        reserved = docker.reserve(self.root, "host", "r1", kind, self.inspect()["expected"],
                                  scope=scope, ownership=ownership, execution="exec1",
                                  task="RESEARCH-101", recovery="rebuild" if image else "disposable",
                                  rebuild=self.binding.rebuild)
        docker.hold(self.root, "host", "r1", reserved["expected"], self.engine, self.binding)

    def release(self, actor="host"):
        self.act("release", {"identity": self.binding.identity, "reason": "done"}, actor)

    def end(self, **kwargs):
        flags = dict(exclusive=True, authorized=True, proof="c"*64, rebuild_verified=True)
        return docker.retire(self.root, "host", "r1", self.inspect()["expected"], self.engine,
                             self.binding, **{**flags, **kwargs})

    def test_shared_db_and_borrowed_image(self):
        self.setup_binding("container", "created-shared", "intent")
        docker.hold(self.root, "second", "r1", self.inspect()["expected"], self.engine, self.binding)
        self.release()
        self.assertEqual("held", self.record()["claim"])
        self.release("second")
        with self.assertRaises(core.PyramidError):
            self.end()
        self.assertFalse(self.engine.removals)

    def test_borrowed_base_never_removed(self):
        self.setup_binding("image", "borrowed")
        self.release()
        with self.assertRaises(core.PyramidError):
            self.end()
        self.assertFalse(self.engine.removals)

    def test_stopped_consumers_retagging_and_changed_identity(self):
        self.setup_binding("image")
        self.release()
        for changes in ({"tags": ["renamed:tag"]}, {"tags": ["app:test", "also:other"]},
                        {"digests": ["repo@sha256:other"]}, {"native_id": "another"},
                        {"label": "unmanaged"}, {"references": ["stopped"]}):
            self.engine.changes = changes
            with self.assertRaises(core.PyramidError):
                self.end()
        self.engine.changes = {}
        with self.assertRaises(core.PyramidError):
            self.end(rebuild_verified=False)
        self.assertFalse(self.engine.removals)
        self.assertEqual(1, self.end()["summary"]["verified_cleaned"])
        self.assertEqual([self.binding], self.engine.removals)
        with self.assertRaises(core.PyramidError):
            self.end()

    def test_lost_context_offline_and_running(self):
        self.setup_binding("container", scope="execution")
        self.release()
        self.engine.online = False
        with self.assertRaises(core.PyramidError):
            self.end()
        self.assertEqual("failed", self.record()["operation"])
        self.engine.online = True
        self.engine.name = "wrong"
        with self.assertRaises(core.PyramidError):
            self.end()
        self.engine.name = "engine-a"
        self.engine.changes = {"running": True}
        with self.assertRaises(core.PyramidError):
            self.end()
        self.assertFalse(self.engine.removals)
        self.engine.changes.clear()
        self.assertEqual(1, self.end()["summary"]["verified_cleaned"])

    def test_outcomes_never_imply_absence(self):
        self.setup_binding("image")
        self.release()
        for status in ("untagged", "still-referenced", "unknown"):
            self.engine.result = status
            with self.assertRaisesRegex(core.PyramidError, status):
                self.end()
            self.assertEqual(0, self.inspect()["summary"]["verified_cleaned"])

    def test_network_exclusion_and_volume(self):
        self.setup_binding("network", scope="execution")
        self.release()
        with self.assertRaises(core.PyramidError):
            self.end(exclusive=False)
        self.engine.changes = {"references": ["attached"]}
        with self.assertRaises(core.PyramidError):
            self.end()
        self.assertFalse(self.engine.removals)
        with self.assertRaises(core.PyramidError):
            docker.reserve(self.root, "host", "db", "volume", self.inspect()["expected"],
                           scope="project", ownership="created-exclusive", recovery="disposable")
        with self.assertRaises(core.PyramidError):
            docker.live(self.engine, replace(self.binding, kind="volume"))

    def test_cli_limits_to_pinned_context_and_named_reference(self):
        cli = docker.DockerCLI("test", "engine")
        image = docker.Binding("engine", "image", "sha256:" + "0"*64, "ours:test")
        with patch.object(cli, "_call", side_effect=["engine", "ok"]) as call:
            cli.remove(image)
            call.assert_called_with("image", "rm", "ours:test")
        with patch.object(cli, "_call", side_effect=["engine", "", image.native_id]):
            self.assertEqual("untagged", cli.outcome(image, "r1"))
        with patch.object(cli, "_call", return_value="unexpected") as call:
            with self.assertRaises(core.PyramidError):
                cli.remove(image)
            self.assertEqual(call.call_count, 1)

    @unittest.skipUnless(os.getenv("PYRAMID_TEST_DOCKER_CONTEXT") and
                         os.getenv("PYRAMID_TEST_DOCKER_ENGINE"), "No disposable engine selected")
    def test_isolated_real_network(self):
        cli = docker.DockerCLI(os.environ["PYRAMID_TEST_DOCKER_CONTEXT"],
                               os.environ["PYRAMID_TEST_DOCKER_ENGINE"])
        self.assertNotEqual("default", cli.context)
        rid = "pyramid-test-" + uuid.uuid4().hex
        approved = cli.engine()
        reservation = docker.reserve(self.root, "host", rid, "network", self.inspect()["expected"],
                                     scope="execution", execution=rid,
                                     ownership="created-exclusive", recovery="disposable")
        native = cli._call("network", "create", "--label", docker.LABEL + "=" + rid, rid)
        binding = docker.Binding(approved, "network", native)
        state = docker.hold(self.root, "host", rid, reservation["expected"], cli, binding)
        released = docker.request(self.root, "release", "host", rid, state["expected"],
                                  identity=binding.identity, reason="checked")
        ended = docker.retire(self.root, "host", rid, released["expected"], cli, binding,
                              authorized=True, exclusive=True, proof=docker.fingerprint(state))
        self.assertEqual(1, ended["summary"]["verified_cleaned"])
