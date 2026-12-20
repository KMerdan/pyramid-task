"""Regression tests for local review preparation and advisory diagnostics."""
import json
import unittest
from unittest.mock import patch

import jsonschema
import test_model_routing as routing
import pyramid_activity as activity
import pyramid_cli_models as models
from pyramid_errors import PyramidError
from pyramid_files import load_json, write_json
from pyramid_model_receipts import verified_run
from pyramid_review import CODEX_CHAR_LIMIT, check_size, focused_review
from pyramid_state import canonical_sha256


class ReviewTests(unittest.TestCase):
    cli = routing.RoutingTests.cli
    worker = routing.RoutingTests.worker
    create = routing.RoutingTests.create
    context = routing.RoutingTests.context

    def setUp(self):
        routing.RoutingTests.setUp(self)
        self.create()
        self.node = "RESEARCH-101"
        self.cli("take", "--node", self.node, "--actor", "worker")
        self.out = self.files / "stage.json"
        self.base = self.files / "previous"
        self.common = ["--host", "codex", "--node", self.node, "--input", self.input]

    def validate(self, obj, name):
        jsonschema.validate(obj, load_json(routing.PLUGIN / "schemas" / (name + ".schema.json")))

    def packet(self):
        lines = [f"case {i} — repeated integration data" for i in range(600)]
        lines[280] = "only in the old packet"
        self.base.write_text("\n".join(lines))
        lines[280] = "verify this new failure"
        self.input.write_text("\n".join(lines))
        return [*self.common, "--operation", "review", "--review-base", self.base, "--review-keep", "case 477"]

    def test_preflight_matches_advisory_worker_and_no_receipt_or_notes_escape(self):
        args = self.packet()
        before = self.paths["state"].read_bytes()
        with patch.object(models, "run_worker") as worker:
            preview = self.cli("models", "preflight", *args)
            worker.assert_not_called()
            self.validate(preview, "preflight")
            self.assertFalse(preview["dispatched"])
            self.assertEqual("changes-only", preview["scope"])
            self.assertNotIn("model_activity", self.cli("inspect", "--status", self.node))
            model = preview["model"]
            worker.return_value = (json.dumps({"findings": [], "continuation_notes": ["partial only"]}),
                                   {"session": "s", "turn": "t", "requested": model, "effective": model})
            result = self.cli("models", "run", *args, "--output", self.out)
            prompt = worker.call_args.args[1]
            self.assertIn("verify this new failure", prompt)
            self.assertIn("case 477", prompt)
            self.assertNotIn("only in the old packet", prompt)
            self.assertEqual((len(prompt), len(prompt.encode()), canonical_sha256(prompt)),
                             (preview["prompt_chars"], preview["prompt_bytes"], preview["prompt_sha256"]))
        artifact = load_json(self.out)
        self.validate(artifact, "change-review")
        self.assertNotIn("findings", artifact)
        self.assertEqual("review", result["model_run"]["binding"]["operation"])
        self.assertEqual(canonical_sha256(artifact), result["model_run"]["output_sha256"])
        plan = load_json(self.paths["plan"])
        node = next(item for item in plan["nodes"] if item["id"] == self.node)
        for candidate in (artifact, artifact["review"]):
            with self.assertRaisesRegex(PyramidError, "Missing verified"):
                verified_run(self.paths, plan, "audit", candidate, node, result["model_run"]["binding"]["guard"])
        self.assertEqual([], self.context("work", self.node)["worker_notes"])
        self.assertEqual(1, self.cli("inspect", "--status", self.node)["model_activity"]["focused"])
        self.assertEqual(before, self.paths["state"].read_bytes())

    def test_request_full_input_stops_without_retry_or_publication(self):
        args = self.packet()
        with patch.object(models, "run_worker", return_value=('{"status":"needs_full_input"}', {})) as worker:
            with self.assertRaisesRegex(PyramidError, "needs full input"):
                self.cli("models", "run", *args, "--output", self.out)
            worker.assert_called_once()
        self.assertFalse(self.out.exists())
        with self.assertRaisesRegex(PyramidError, "together"):
            self.cli("models", "preflight", *self.common, "--operation", "review", "--review-base", self.base)
        for op in ("audit", "work", "advise"):
            with self.assertRaisesRegex(PyramidError, "operation review"):
                self.cli("models", "preflight", *self.common, "--operation", op, "--review-base", self.base)

    def test_size_and_proof_constraints_before_worker(self):
        check_size("codex", "界" * CODEX_CHAR_LIMIT)
        check_size("claude", "x" * (CODEX_CHAR_LIMIT + 1))
        with patch.object(models, "run_worker") as worker:
            self.input.write_text("界" * CODEX_CHAR_LIMIT)
            with self.assertRaisesRegex(PyramidError, "Composed Codex input"):
                self.cli("models", "run", *self.common, "--operation", "review", "--output", self.out)
            for n in (30, 16):
                packet = {"useIfPass": [{"run": {"observations": [{"artifacts": [{}] * n}]}}]}
                self.input.write_text("Check the proposed evidence\n" + json.dumps(packet))
                args = [*self.common, "--operation", "audit"]
                if n > 16:
                    for command in (["preflight"], ["run", "--output", self.out]):
                        with self.assertRaisesRegex(PyramidError, "30 artifacts"):
                            self.cli("models", *command, *args)
                else:
                    self.assertEqual("full", self.cli("models", "preflight", *args)["scope"])
            worker.assert_not_called()

    def test_repeated_results_count_once_per_dispatch_and_group_parallel_reviews(self):
        findings = {"findings": [{"severity": "high"}]}
        before = self.paths["state"].read_bytes()
        for _ in range(3):
            self.worker(findings, "review", self.node)
        status = self.cli("inspect", "--status", self.node)
        self.validate(status, "node-status")
        self.assertEqual(1, status["model_activity"]["rounds"])
        self.worker({"draft": "batch fix"}, "work", self.node)
        self.worker({"findings": []}, "review", self.node)
        _, receipt = self.worker(findings, "review", self.node)
        status = self.cli("inspect", "--status", self.node, "--full")
        self.validate(status, "status")
        self.assertEqual({"work": 1, "review": 5, "audit": 0, "focused": 0, "with_findings": 4,
                          "rounds": 2, "triage": True}, status["model_activity"])
        self.assertEqual(before, self.paths["state"].read_bytes())
        b = receipt["binding"]
        path = activity.activity_path(self.paths, b["plan_id"], b["policy_sha256"], self.node)
        self.validate(load_json(path), "activity")
        changed = activity.advance(load_json(path), dict(b, guard="changed"), findings, False)
        self.assertEqual(1, changed["rounds"])
        write_json(path, {"corrupt": True})
        self.worker(findings, "review", self.node)
        self.assertNotIn("model_activity", self.cli("inspect", "--status", self.node))
        path.unlink()
        target = self.files / "outside"
        path.symlink_to(target)
        self.worker(findings, "review", self.node)
        self.assertFalse(target.exists())
        self.assertTrue(path.is_symlink())

    def test_small_or_identical_falls_back_and_disjoint_changes_survive(self):
        self.assertEqual(("b", None), focused_review("a", "b", ["b"]))
        base = "".join(f"{i:04d} shared source\n" for i in range(2000))
        self.assertEqual((base, None), focused_review(base, base, ["source"]))
        current = base.replace("0500", "edit").replace("1250 shared source\n", "").replace("1790", "insert\n1790")
        self.assertEqual((current, None), focused_review(base, current, ["deleted symbol"]))
        with self.assertRaisesRegex(PyramidError, "review-keep"):
            focused_review(base, current, [])
        excerpt, meta = focused_review(base, current, ["0800", "0900"])
        self.assertEqual("changes-only", meta["scope"])
        for text in ("edit", "0784", "0816", "0900", "1249", "1251", "insert", "1999"):
            self.assertIn(text, excerpt)
        self.assertNotIn("1250 shared", excerpt)
