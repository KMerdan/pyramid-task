"""Deterministic interleavings around the real publication lock."""
import json
import unittest
from unittest.mock import patch

import test_model_routing as routing
import test_review_efficiency as review
from pyramid_errors import PyramidError
from pyramid_files import load_json, write_json
from pyramid_model_receipts import notes_path, receipt_path, verified_run
from pyramid_stage_context import encode_context


class ParallelReviewTests(unittest.TestCase):
    setUp = review.ReviewTests.setUp
    cli = routing.RoutingTests.cli
    create = routing.RoutingTests.create
    worker = routing.RoutingTests.worker
    context = routing.RoutingTests.context
    validate = review.ReviewTests.validate

    def pair(self, first, other, op="review"):
        peers = []

        def finish():
            peers.append(self.worker(other, "review", self.node))

        return self.worker(first, op, self.node, changed=finish), peers[0]

    def collect(self, *outputs):
        return self.cli("models", "collect", "--node", self.node, "--host", "codex",
                        *(a for path in outputs for a in ("--artifact", path)))

    def test_conflicting_reviews_are_recoverable_and_sequential_clear_still_works(self):
        before = self.paths["state"].read_bytes()
        a = {"findings": ["safe"], "continuation_notes": ["left"]}
        b = {"findings": ["unsafe"], "continuation_notes": ["right"]}
        (left, receipt), (right, _) = self.pair(a, b)
        path = notes_path(self.paths, receipt["binding"])
        self.validate(load_json(path), "note-set")
        self.assertEqual({"left", "right"}, {s["notes"][0] for s in self.context("work", self.node)["worker_notes"]})
        result = self.collect(left, right)
        self.validate(result, "helper-results")
        self.assertTrue(result["same_context"] and result["advisory_only"])
        self.assertEqual([a, b], [row["result"] for row in result["results"]])
        self.assertEqual(before, self.paths["state"].read_bytes())
        self.worker({"continuation_notes": []}, "review", self.node)
        self.assertEqual([], self.context("work", self.node)["worker_notes"])
        self.assertEqual(result, self.collect(left, right))
        with self.assertRaises(PyramidError):
            self.collect(left, left)
        write_json(left, b)
        with self.assertRaises(PyramidError):
            self.collect(left)
        self.cli("update", "--node", self.node, "--actor", "worker", "--status", "release")
        with self.assertRaises(PyramidError):
            self.collect(right)

    def test_three_workers_same_result_provenance_and_budget_boundary(self):
        base = self.context("review", self.node)
        out = [self.files / f"peer{i}.json" for i in range(3)]
        budget = len(encode_context(base).encode())
        prompts = []

        def run(i):
            def execute(binding, prompt, cwd):
                prompts.append(prompt)
                if i < 2:
                    run(i + 1)
                model = binding["model"]
                return json.dumps({"continuation_notes": ["x" * 400 if i else "y" * 400]}), dict(
                    session=f"s{i}", turn="t", requested=model, effective=model)
            with patch.object(routing.models, "run_worker", side_effect=execute):
                return self.cli("models", "run", *self.common, "--operation", "review",
                                "--output", out[i], "--context-bytes", budget)

        result = run(0)
        self.validate(result["reconciliation"], "reconciliation")
        self.assertEqual(1, len(set(prompts)))
        joined = self.collect(*out)
        self.assertEqual(["s0", "s1", "s2"], [r["model_run"]["observation"]["session"] for r in joined["results"]])
        self.assertEqual(2, len(self.context("work", self.node)["worker_notes"]))
        record = joined["results"][0]["model_run"]
        path = receipt_path(self.paths, record["binding"], record["output_sha256"])
        write_json(path, dict(record, continuation_notes=["changed"]))
        with self.assertRaises(PyramidError):
            self.context("review", self.node)

    def test_empty_parallel_response_cannot_erase_new_notes(self):
        self.pair({"continuation_notes": []}, {"continuation_notes": ["retain"]})
        self.assertEqual(["retain"], self.context("work", self.node)["worker_notes"][0]["notes"])

    def test_work_with_unseen_review_is_recovered_but_never_accepted(self):
        raw = {"schema": "agent-result-v1", "outcome": "implemented", "task": self.node}
        (path, record), _ = self.pair(raw, {"continuation_notes": ["check again"]}, "work")
        draft = load_json(path)
        self.validate(draft, "draft")
        self.assertEqual("parallel-work", draft["profile"])
        self.assertEqual(raw, draft["proposal"])
        plan = load_json(self.paths["plan"])
        node = next(n for n in plan["nodes"] if n["id"] == self.node)
        for artifact in [draft, raw]:
            with self.assertRaises(PyramidError):
                verified_run(self.paths, plan, "work", artifact, node, record["binding"]["guard"])

    def test_release_and_formal_audit_are_strict(self):
        def changed():
            self.worker({"continuation_notes": ["a risk"]}, "review", self.node)
            self.cli("update", "--node", self.node, "--actor", "worker", "--status", "release")
        with self.assertRaisesRegex(PyramidError, "Stage context changed"):
            self.worker({"findings": []}, "review", self.node, changed=changed)
        before = self.context("audit", self.node)
        binding, _ = routing.models.active_binding(self.root, "audit", self.node, 49152)
        self.worker({"continuation_notes": ["new risk"]}, "review", self.node)
        from pyramid_stage_dispatch import check_snapshot
        with self.assertRaisesRegex(PyramidError, "Stage context changed"):
            check_snapshot(self.root, binding, before, 49152)

    def test_different_inputs_under_identical_guard_remain_distinguishable(self):
        a, _ = self.worker({"findings": []}, "review", self.node)
        self.input.write_text("Review the other proposed change.")
        b, _ = self.worker({"findings": []}, "review", self.node)
        from pyramid_model_receipts import helper_path
        self.validate(load_json(helper_path(self.paths, b)), "helper-output")
        joined = self.collect(a, b)
        self.assertTrue(joined["same_context"])
        self.assertFalse(joined["same_prompt"])

    def test_unrelated_drift_does_not_rebind_an_inherited_note(self):
        self.root = self.files / "unclaimed"
        self.root.mkdir()
        self.paths = routing.project_paths(self.root)
        self.create()
        node = self.node
        self.worker({"continuation_notes": ["before"]}, "advise", node)
        self.cli("take", "--node", node, "--actor", "other")
        self.worker({"continuation_notes": ["after"]}, "advise", node,
                    changed=lambda: self.worker({"continuation_notes": ["during"]}, "review", node))
        self.assertEqual({"after", "during"}, {s["notes"][0] for s in self.context("work", node)["worker_notes"]})
