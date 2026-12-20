"""Local checks for budget planning, error triage and long-running pinned commands."""
import json
import shutil
import subprocess
import sys
import unittest
from unittest.mock import patch

import test_model_routing as routing
import test_review_efficiency as review
from pyramid_errors import PyramidError
from pyramid_files import load_json, write_json
from pyramid_stage_runner import interrupted


class DispatchResilienceTests(unittest.TestCase):
    setUp = review.ReviewTests.setUp
    cli = routing.RoutingTests.cli
    create = routing.RoutingTests.create
    worker = routing.RoutingTests.worker
    context = routing.RoutingTests.context
    validate = review.ReviewTests.validate

    def test_preview_exact_minimum_never_expands_real_request(self):
        self.worker({"continuation_notes": ["现场记录" * 60]}, "review", self.node)
        args = ["--host", "codex", "--node", self.node, "--operation", "review"]
        for mode in ("full", "minimal", "task"):
            flags = [*args, "--context-profile", mode]
            with patch.object(routing.models, "run_worker") as host:
                budget = self.cli("models", "budget", *flags, "--context-bytes", 0)
                self.validate(budget, "context-budget")
                size = budget["minimum"]
                self.assertEqual(size, budget["preview_bytes"])
                self.assertNotIn("现场记录", json.dumps(budget, ensure_ascii=False))
                short = [*flags, "--input", self.input, "--context-bytes", size - 11]
                preview = self.cli("models", "preflight", *short)
                self.validate(preview, "preflight")
                self.assertEqual(11, preview["budget"]["shortfall"])
                self.assertFalse(preview["budget"]["fits"])
                exact = self.cli("models", "preflight", *flags, "--input", self.input, "--context-bytes", size)
                self.assertTrue(exact["budget"]["fits"])
                self.assertEqual(preview["prompt_sha256"], exact["prompt_sha256"])
                with self.assertRaisesRegex(PyramidError, "requires at least"):
                    self.cli("models", "run", *short, "--output", self.out)
                host.assert_not_called()

    def test_diagnostics_do_not_echo_or_authorize(self):
        cases = [
            ('{"error":{"codexErrorInfo":"cyberPolicy"}}', "policy"),
            ("approval review did not finish before its deadline", "approval-timeout"),
            ("unacceptable risk. private source material to external service", "disclosure"),
            ("unacceptable risk. missing evidence file", "proof"),
            ("unacceptable risk. destructive stop", "side-effect"),
            ("unacceptable risk. retry once", "denied"),
            ("usageLimitExceeded", "quota"), ("serverOverloaded", "capacity"),
            ("httpConnectionFailed", "connection"), ("Stage context changed during dispatch", "context"),
            ("Stage context requires at least 123", "budget"), ("pinned runtime missing", "runtime"),
            ("unrecognized failure", "unknown")]
        with patch.object(routing.models, "run_worker") as host:
            for error, category in cases:
                self.input.write_text(error if error.startswith("{") else error + " sensitive-marker")
                result = self.cli("models", "diagnose", "--host", "codex", "--input", self.input)
                self.validate(result, "interruption")
                self.assertEqual(category, result["category"])
                self.assertNotIn("sensitive-marker", str(result))
                self.assertFalse(result["automatic_retry"] or result["authorizes_action"])
                stage = {"node": self.node, **interrupted(PyramidError(error))}
                self.validate([stage], "stage-checks")
                if category in ("policy", "approval-timeout", "disclosure", "proof", "side-effect", "denied"):
                    self.assertEqual("waiting", stage["status"])
            host.assert_not_called()

    def test_pinned_runtime_survives_cache_loss_and_rejects_version_drift(self):
        cache = self.files / "cache"
        shutil.copytree(routing.PLUGIN, cache, ignore=shutil.ignore_patterns("tests", "__pycache__"))
        dest = self.files / "runtime"
        args = ["models", "pin", "--host", "codex", "--directory", str(dest), "--project", str(self.root)]
        result = subprocess.run([sys.executable, "-B", cache / "scripts/pyramid.py", *args],
                                capture_output=True, text=True, check=True)
        entry = json.loads(result.stdout)
        self.validate(entry, "runtime-pin")
        self.validate(load_json(dest / "runtime.json"), "runtime-pin")
        cache.rename(self.files / "old-cache")
        def inspect(project):
            return subprocess.run([sys.executable, "-B", entry["entry"], "inspect", "--project", str(project),
                                   "--status", self.node, "--json"], capture_output=True, text=True)
        self.assertEqual(self.cli("inspect", "--status", self.node), json.loads(inspect(self.root).stdout))
        self.assertNotEqual(0, inspect(self.files).returncode)
        for target in [dest, self.root / "bad"]:
            with self.assertRaises(PyramidError):
                self.cli("models", "pin", "--host", "codex", "--directory", target)
        manifest = load_json(self.paths["project"])
        write_json(self.paths["project"], dict(manifest, format_version=99))
        self.assertIn("format", inspect(self.root).stdout)
        write_json(self.paths["project"], manifest)
        (dest / "plugin/schemas/audit-result.schema.json").write_text("{}")
        self.assertIn("files changed", inspect(self.root).stdout)

    def test_interrupted_check_waits_through_unrelated_sweeps(self):
        task = next(n for n in self.plan["nodes"] if n["id"] == self.node)
        result = {"schema": "agent-result-v1", "task": self.node, "outcome": "implemented",
                  "changed_files": [], "checks": [], "discovered_risks": [], "suggested_graph_changes": [],
                  "acceptance_evidence": [{"criterion": c["id"], "result": "passed", "reference": "fixture"}
                                          for c in task["acceptance_criteria"]]}
        out, _ = self.worker(result, "work", self.node)
        pending = ["models", "pending-checks", "--host", "codex"]
        with patch.object(routing.runner, "run_worker", side_effect=PyramidError("approval review did not finish")) as host:
            done = self.cli("update", "--node", self.node, "--actor", "worker", "--status", "implemented", "--result", out)
            self.assertEqual("waiting", done["stage_checks"][0]["status"])
            for _ in range(2):
                held = self.cli(*pending)["stage_checks"]
                self.assertEqual("approval-timeout", held[0]["interruption"]["category"])
            self.worker({"continuation_notes": ["later note"]}, "review", self.node)
            self.assertEqual("waiting", self.cli(*pending)["stage_checks"][0]["status"])
            host.assert_called_once()
        hold, = (self.paths["meta"] / "model-runs/checks").glob("*.hold.json")
        self.validate(load_json(hold), "interruption")
        timeout = load_json(hold)
        for reason in ("cyberPolicy", "unacceptable risk. private source", "unacceptable risk. missing evidence file"):
            write_json(hold, interrupted(PyramidError(reason))["interruption"])
            with patch.object(routing.runner, "run_worker") as host:
                self.assertEqual("waiting", self.cli(*pending, "--node", self.node)["stage_checks"][0]["status"])
                host.assert_not_called()
        write_json(hold, timeout)
        evidence = {"schema": "audit-result-v1", "target": self.node, "result": "pass",
                    "checks": [{"id": "check", "result": "passed", "evidence": ["fixture"]}],
                    "affected_claims": [self.node], "recommended_action": "advance"}
        answer = json.dumps(evidence), dict(requested="c", effective="c", turn="t", session="s")
        with patch.object(routing.runner, "run_worker", return_value=answer) as host:
            self.assertEqual("ready", self.cli(*pending, "--node", self.node)["stage_checks"][0]["status"])
            self.assertFalse(hold.exists())
            self.assertEqual("ready", self.cli(*pending)["stage_checks"][0]["status"])
            host.assert_called_once()
        self.assertEqual("pending", load_json(self.paths["state"])["nodes"][self.node]["verification"])
