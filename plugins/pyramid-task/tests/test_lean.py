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
    def test_terminal_asks_after_roles_and_default_is_on(self, probe):
        with patch.object(models, "available_models", return_value=[{"label": "M", "value": "m"}]):
            for answer, expected in (("y", True), ("", True), ("n", False)):
                terminal = Mock()
                terminal.readline.side_effect = ["\n", answer + "\n"]
                with patch.object(sys, "stdin", terminal), patch.object(sys, "stderr", io.StringIO()) as log:
                    policy = self.cli("select", "--output", self.root / ("answer-" + answer))
                self.assertEqual(expected, policy.get("lean", False))
                self.assertLess(log.getvalue().index("Advise"), log.getvalue().index("Enable Lean"))
                self.assertIn("extra model calls", log.getvalue())
            flags = [flag for role in ROLES for flag in ("--" + role, "m")]
            with patch.object(sys, "stdin", io.StringIO("")):
                default = self.cli("select", *flags, "--output", self.root / "default")
                self.assertTrue(default["lean"])
            for mode in ("on", "off"):
                policy = self.cli("select", *flags, "--lean", mode, "--output", self.root / mode)
                self.assertEqual(mode == "on", policy.get("lean", False))
        self.assertEqual(4, probe.call_count)
        self.assertTrue(policy_errors(dict(self.policy, lean="on")))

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
