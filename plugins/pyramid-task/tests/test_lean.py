import io
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import jsonschema

PLUGIN = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PLUGIN / "scripts"))
import pyramid
import pyramid_cli_models as models
import pyramid_lean as lean
import pyramid_lean_setup as setup
from pyramid_errors import PyramidError
from pyramid_files import load_json, project_paths, write_json
from pyramid_model_policy import ROLES, policy_errors
from pyramid_model_receipts import receipt_path, verified_run


def contract(atom):
    return ["condition", [[atom]]]


class LeanTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.plan = load_json(PLUGIN / "assets/example-plan.json")
        self.policy = {"host": "codex", "roles": dict.fromkeys(ROLES, "m"), "lean": True}
        self.groups = {"requirements": {"REQ": contract("a")}, "intent": {"I/A": contract("a")}}

    def cli(self, *args):
        return pyramid.run(pyramid.build_parser().parse_args(
            ["models", *map(str, args), "--host", "codex", "--project", str(self.root)]))[0]

    @patch.object(setup, "executable", return_value="lean")
    @patch.object(models, "available_models", return_value=[{"label": "M", "value": "m"}])
    def test_selection_requires_brief_or_explicit_choice(self, menu, probe):
        flags = [flag for role in ROLES for flag in ("--" + role, "m")]
        with self.assertRaisesRegex(PyramidError, "BRIEF"):
            self.cli("select", *flags, "--output", self.root / "default")
        for mode in ("on", "off"):
            policy = self.cli("select", *flags, "--lean", mode, "--output", self.root / mode)
            self.assertEqual(mode == "on", policy.get("lean", False))
        probe.assert_called_once()
        self.assertTrue(policy_errors(dict(self.policy, lean="on")))

    @patch.object(setup, "executable", return_value="lean")
    @patch.object(models, "available_models", return_value=[{"label": "M", "value": "m"}])
    def test_assess_then_confirm(self, menu, probe):
        import pyramid_strategy as strategy
        brief, review = self.root / "brief", self.root / "review"
        brief.write_text("REQ-001 decision, REQ-002 design")
        flags = [flag for role in ROLES for flag in ("--" + role, "m")]
        advice = dict(areas=[dict(id=k, mode=m, scope=k, reason="why", alternative="test")
                             for k, m in [("REQ-001", "both"), ("REQ-002", "off")]],
                      pros=["coverage"], cons=["effort"])
        obs = dict(session="s", turn="t", effective="m", requested="m")
        with patch.object(models, "run_worker", return_value=(json.dumps(advice), obs)) as worker:
            record = self.cli("select", *flags, "--input", brief, "--output", review)
        self.assertEqual(worker.call_args.args[0]["role"], "plan")
        jsonschema.validate(record, load_json(PLUGIN / "schemas/verification-assessment.schema.json"))
        self.assertIn("effort", strategy.render(record))
        self.assertTrue(policy_errors(record))
        def confirm(choice, *args):
            return self.cli("confirm", "--assessment", review, "--input", brief,
                            "--choice", choice, "--output", self.root / choice, *args)
        self.assertNotIn("lean", confirm("off"))
        with self.assertRaises(PyramidError):
            confirm("custom", "--scope", "REQ-001=both")
        probe.assert_not_called()
        selected = confirm("recommended")
        self.assertEqual(selected["lean_acceptance"], "auto")
        self.assertFalse(policy_errors(selected))
        self.assertTrue(policy_errors(dict(selected, lean_acceptance=True)))
        self.assertNotIn("lean_acceptance", confirm("planning"))
        self.assertEqual(confirm("all")["strategy"]["areas"]["REQ-002"]["mode"], "both")
        self.assertNotIn("lean", confirm("custom", "--scope", "REQ-001=off", "--scope", "REQ-002=off"))
        self.plan["model_policy"] = selected
        with self.assertRaisesRegex(PyramidError, "separate differently|criterion"):
            strategy.validate_scope(self.plan)
        self.assertEqual(set(lean.contract_text(self.plan)["requirements"]), {"REQ-001"})
        for bad in (dict(advice, cons=[]), dict(advice, areas=advice["areas"][:1])):
            with self.assertRaises(PyramidError):
                strategy.validate_advice(bad, brief.read_text())
        with self.assertRaisesRegex(PyramidError, "stale"):
            strategy.confirm(record, "codex", self.root / "other", brief.read_text(), "off", [])
        with self.assertRaisesRegex(PyramidError, "wrong model"):
            strategy.confirm(record, "claude", self.root, brief.read_text(), "off", [])
        with self.assertRaisesRegex(PyramidError, "stale"):
            strategy.confirm(dict(record, choices=[]), "codex", self.root, brief.read_text(), "off", [])
        brief.write_text("changed")
        with self.assertRaisesRegex(PyramidError, "stale"):
            strategy.confirm(record, "codex", self.root, "changed", "off", [])

    def test_unknown_is_not_a_proof(self):
        with patch.object(setup, "_candidates", return_value=[]), patch.object(setup, "_manager", return_value=None):
            with self.assertRaisesRegex(PyramidError, "Lean 4 not found"):
                lean.executable()
        with patch.object(lean, "executable", return_value="lean"), patch.object(
                lean.subprocess, "run", return_value=Mock(returncode=0, stdout="")):
            with self.assertRaisesRegex(PyramidError, "unknown"):
                lean.verify(self.groups)
        for atom in ("a\n#eval", "!a b", "true || false"):
            self.groups["intent"]["I/A"] = contract(atom)
            with self.assertRaisesRegex(PyramidError, "invalid Boolean"):
                lean.verify(self.groups)

    def formulas(self, plan):
        return {k.split("/")[-1]: "!access auth" for group in lean.contract_text(plan).values() for k in group}

    @patch.object(lean, "run_lean")
    def test_local_repair_is_bounded_and_locks_parent(self, run):
        formulas = self.formulas(self.plan)
        key = next(iter(lean.contract_text(self.plan)["outcomes"])).split("/")[-1]
        formulas[key] = "b"
        repair = Mock(return_value=({key: "!access auth"}, {}))
        report = lean.check_plan(self.plan, formulas, repair)
        self.assertEqual("outcomes", report["repair"]["stage"])
        self.assertEqual(4, run.call_count)
        repair.assert_called_once()
        for invalid in ({"REQ-001": "b"}, {}, {key: "wrong"}):
            repair = Mock(return_value=(invalid, {}))
            with self.assertRaises(PyramidError):
                lean.check_plan(self.plan, formulas, repair)
            repair.assert_called_once()

    @patch.object(lean, "run_lean")
    def test_omitted_and_extra_claims_block_publication(self, run):
        formulas = self.formulas(self.plan)
        with self.assertRaisesRegex(PyramidError, "coverage"):
            lean.check_plan(self.plan, dict(formulas, extra="x"), Mock())
        formulas.popitem()
        with self.assertRaisesRegex(PyramidError, "Missing"):
            lean.check_plan(self.plan, formulas, lambda _: ({}, {}))

    @patch.object(lean, "run_lean")
    def test_early_stop_and_redundancy(self, run):
        self.groups["intent"]["I/B"] = contract("a")
        results = lean.verify(self.groups)
        self.assertEqual(2, len([r for r in results if not r["passed"]]))
        self.groups["intent"]["I/B"] = contract("!a")
        with self.assertRaisesRegex(PyramidError, "consistency"):
            lean.verify(self.groups)

    @unittest.skipUnless(shutil.which("lean"), "requires local Lean 4")
    def test_real_counterexample_and_consistency(self):
        self.groups["intent"]["I/A"] = contract("b")
        with self.assertRaisesRegex(PyramidError, 'coverage.*"a": false'):
            lean.verify(self.groups)
        self.groups["intent"]["I/A"] = contract("!a")
        with self.assertRaisesRegex(PyramidError, "consistency"):
            lean.verify(self.groups)

    @patch.object(lean, "run_lean")
    @patch.object(lean, "executable")
    def test_local_evidence_repair_preserves_other_fields(self, executable, run):
        item = self.plan["evidence"][0]
        original = list(item["supports"])
        item["supports"].append("REQ-001")
        with self.assertRaisesRegex(PyramidError, "Invalid replacement"):
            self.dispatch("plan", self.plan, self.plan, "--policy", self.root / "policy",
                          fix={item["id"]: ["REQ-001"]})
        self.assertFalse((self.root / "plan").exists())
        receipt = self.dispatch("plan", self.plan, self.plan, "--policy", self.root / "policy",
                                fix={item["id"]: original})
        self.assertEqual("evidence", receipt["lean"]["repair"]["stage"])
        item["supports"] = original
        self.assertEqual(dict(self.plan, model_policy=self.policy), load_json(self.root / "plan"))

    def dispatch(self, operation, artifact, plan, *flags, fix=None):
        write_json(self.root / "policy", self.policy)
        (self.root / "instructions").write_text("Plan this")
        replies = [{"candidate": artifact, "formulas": self.formulas(plan)}]
        if fix:
            replies.append(fix)
        observed = {"requested": "m", "effective": "m", "session": "session", "turn": "turn"}
        with patch.object(models, "run_worker", side_effect=[(json.dumps(v), observed) for v in replies]):
            result = self.cli("run", "--input", self.root / "instructions", "--output", self.root / operation,
                              "--operation", operation, *flags)
        record = result["model_run"]
        jsonschema.validate(record, load_json(PLUGIN / "schemas/model-run.schema.json"))
        self.assertEqual({"necessity", "sufficiency", "coverage", "consistency"},
                         {r["check"].split()[0] for r in record["lean"]["checks"]})
        return record

    @patch.object(lean, "run_lean")
    @patch.object(lean, "executable")
    def test_retained_policy_and_expansion(self, executable, run):
        self.dispatch("plan", self.plan, self.plan, "--policy", self.root / "policy")
        pyramid.create_project(self.root, self.root / "plan", "planner", mode="greenfield")
        self.dispatch("replan", self.plan, self.plan)
        proposal = load_json(PLUGIN / "assets/example-expansion.json")
        expanded = dict(self.plan, nodes=self.plan["nodes"] + proposal["nodes"])
        self.dispatch("expand", proposal, expanded, "--node", proposal["target"])
        self.assertEqual(9, run.call_count)
        ctx = self.cli("context", "--operation", "expand", "--node", proposal["target"])
        jsonschema.validate(ctx, load_json(PLUGIN / "schemas/stage-context.schema.json"))

    @unittest.skipUnless(shutil.which("lean"), "requires local Lean 4")
    def test_real_staged_plan_and_receipt(self):
        record = self.dispatch("plan", self.plan, self.plan, "--policy", self.root / "policy")
        candidate = load_json(self.root / "plan")
        jsonschema.validate(candidate, load_json(PLUGIN / "schemas/plan.schema.json"))
        paths = project_paths(self.root)
        verified_run(paths, candidate, "plan", candidate)
        del record["lean"]
        write_json(receipt_path(paths, record["binding"], record["output_sha256"]), record)
        with self.assertRaisesRegex(PyramidError, "Missing Lean"):
            verified_run(paths, candidate, "plan", candidate)
