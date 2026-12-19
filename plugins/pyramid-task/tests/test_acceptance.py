import hashlib
import json
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch

import jsonschema

PLUGIN = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PLUGIN / "scripts"))
from pyramid_acceptance import verify
from pyramid_errors import PyramidError
from pyramid_model_policy import policy_errors, ROLES
from pyramid_verification import contracts


RULE = "!x y; x !y"


class AcceptanceTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.contract = dict(inputs=["x"], gates={"AC-G": RULE},
                             evidence={"T/EV": RULE, "G/EV": RULE},
                             goals={"REQ": RULE, "T/AC-T": RULE, "O/AC-O": RULE, "I/AC-I": RULE})
        self.plan = dict(schema_version=2, plan_id="PLAN", lean_acceptance=self.contract,
                         intent=dict(success_evidence=[dict(id="REQ", description="copy")]), nodes=[],
                         edges=[{"from": a, "to": b, "type": kind} for a, b, kind in
                                [("T", "O", "contributes-to"), ("O", "I", "contributes-to"),
                                 ("O", "G", "validated-by"), ("G", "T", "integration-requires")]])
        self.state = {"nodes": {}}
        for key, kind in zip("ITOG", ("intent", "implementation", "outcome", "audit")):
            ac = "AC-" + key
            spec = dict(criteria=[ac])
            if key in "IO":
                spec.update(reuse="G/EV")
            else:
                spec.update(method="command", procedure="test", observations=["external","internal"])
            self.plan["nodes"].append(dict(id=key, kind=kind, selection="primary", source_requirements=["REQ"],
                acceptance_criteria=[dict(id=ac, description="copy")],
                required_evidence=[dict(id="EV", description="copy", type="boolean-table", verification=spec)]))
            owner = key if key in "GT" else "G"
            run = dict(id="RUN-" + owner, observations=[dict(kind="external", artifacts=[self.table(owner)])])
            run["observations"].append(dict(kind="internal", artifacts=[self.internal(owner)]))
            self.state["nodes"][key] = dict(verification="passed", last_audit=dict(proofs=[dict(requirement="EV", run=run)]))

    def internal(self, owner, /, **updates):
        report = dict(schema="lean-internal-v1", owner=owner + "/EV", exit_code=0,
                      external_sha256=hashlib.sha256((self.root / owner).read_bytes()).hexdigest(),
                      checked=2, mismatches=0, checks={"unit": "passed"})
        report.update(updates)
        path = self.root / (owner + ".json")
        path.write_text(json.dumps(report))
        return dict(path=path.name, sha256=hashlib.sha256(path.read_bytes()).hexdigest())

    def table(self, owner, value=True):
        doc = dict(schema="lean-observation-v1", owner=owner + "/EV", inputs=["x"],
                   rows={"0": {"y": False}, "1": {"y": value}})
        jsonschema.validate(doc, json.loads((PLUGIN / "schemas/lean-observation.schema.json").read_text()))
        data = json.dumps(doc).encode()
        (self.root / owner).write_bytes(data)
        return dict(path=owner, sha256=hashlib.sha256(data).hexdigest())

    def deliver(self, target="I"):
        return verify(self.plan, self.root, self.state, target, self.state["nodes"][target]["last_audit"])

    def test_policy_and_contract_binding(self):
        policy = dict(host="codex", roles=dict.fromkeys(ROLES, "m"), lean_acceptance=True)
        self.assertTrue(policy_errors(policy))
        self.assertFalse(policy_errors(dict(policy, lean=True)))
        before = contracts(self.plan, "I")
        self.contract["gates"]["AC-G"] = "y"
        self.assertNotEqual(before, contracts(self.plan, "I"))

    @patch("pyramid_lean.run_lean")
    def test_weak_gate_and_restricted_input(self, lean):
        self.contract["gates"]["AC-G"] = "!x y"
        with self.assertRaisesRegex(PyramidError, "sufficiency gates O"):
            verify(self.plan)
        self.contract["evidence"]["G/EV"] = "x; y"
        with self.assertRaisesRegex(PyramidError, "restricted input"):
            verify(self.plan)

    @patch("pyramid_lean.run_lean")
    def test_unrelated_passing_proof_cannot_compensate(self, lean):
        self.contract["evidence"]["G/EV"] = "x !y"
        with self.assertRaisesRegex(PyramidError, "coverage evidence G/AC-G"):
            verify(self.plan)

    @patch("pyramid_lean.run_lean")
    def test_stale_and_divergent_dependency(self, lean):
        self.state["nodes"]["G"]["verification"] = "failed"
        with self.assertRaisesRegex(PyramidError, "unverified"):
            self.deliver()
        self.state["nodes"]["G"]["verification"] = "passed"
        self.state["nodes"]["O"]["last_audit"]["proofs"][0]["run"]["id"] = "RUN-X"
        with self.assertRaisesRegex(PyramidError, "divergent"):
            self.deliver()
        lean.assert_not_called()

    @patch("pyramid_lean.run_lean")
    def test_tampering_incomplete_table_and_duplicate_fields(self, lean):
        run = self.state["nodes"]["T"]["last_audit"]["proofs"][0]["run"]
        artifact = run["observations"][0]["artifacts"][0]
        path = self.root / "T"
        data = json.loads(path.read_text())
        del data["rows"]["1"]
        path.write_text(json.dumps(data))
        with self.assertRaisesRegex(PyramidError, "changed artifact"):
            self.deliver("T")
        artifact["sha256"] = hashlib.sha256(path.read_bytes()).hexdigest()
        with self.assertRaisesRegex(PyramidError, "incomplete inputs"):
            self.deliver("T")
        path.write_text('{"rows": {}, "rows": {}}')
        artifact["sha256"] = hashlib.sha256(path.read_bytes()).hexdigest()
        with self.assertRaisesRegex(PyramidError, "duplicate observation"):
            self.deliver("T")
        lean.assert_not_called()

    @unittest.skipUnless(shutil.which("lean"), "requires local Lean 4")
    def test_real_lean_chain_and_wrong_observation(self):
        self.assertTrue(verify(self.plan))
        self.assertTrue(self.deliver())
        run = self.state["nodes"]["G"]["last_audit"]["proofs"][0]["run"]
        run["observations"][0]["artifacts"] = [self.table("G", False)]
        run["observations"][1]["artifacts"] = [self.internal("G")]
        with self.assertRaisesRegex(PyramidError, "sufficiency RUN-G"):
            self.deliver()

    @patch("pyramid_lean.executable")
    @patch("pyramid_lean.run_lean")
    def test_dispatch_requires_receipt_and_rejects_weak_gate_before_publication(self, lean, executable):
        import pyramid
        import pyramid_cli_models as models
        from pyramid_files import project_paths, write_json, load_json
        from pyramid_model_receipts import verified_run, receipt_path
        from pyramid_lean import contract_text

        plan = load_json(PLUGIN / "assets/example-harness-plan.json")
        producers = {}
        for node in plan["nodes"]:
            for evidence in node["required_evidence"]:
                spec = evidence["verification"]
                if "reuse" not in spec:
                    producers[node["id"] + "/" + evidence["id"]] = RULE
                    if "external" not in spec["observations"]:
                        spec["observations"].append("external")
                        del spec["not_applicable"]["external"]
        formulas = {k.split("/")[-1]: RULE for g in contract_text(plan).values() for k in g}
        policy = dict(host="codex", roles=dict.fromkeys(ROLES, "m"), lean=True, lean_acceptance=True)
        write_json(self.root / "policy", policy)
        (self.root / "brief").write_text("Plan this")
        output = self.root / "output"
        args = pyramid.build_parser().parse_args(["models", "run", "--project", str(self.root), "--host",
            "codex", "--policy", str(self.root / "policy"), "--operation", "plan", "--input",
            str(self.root / "brief"), "--output", str(output)])
        observed = dict(requested="m", effective="m", session="session", turn="turn")

        def dispatch(gate):
            artifact = dict(candidate=plan, formulas=formulas,
                            acceptance=dict(inputs=["x"], gates={"AC-290-01": gate}, evidence=producers))
            with patch.object(models, "run_worker", return_value=(json.dumps(artifact), observed)):
                return pyramid.run(args)[0]["model_run"]

        with self.assertRaisesRegex(PyramidError, "sufficiency gates"):
            dispatch("!x y")
        self.assertFalse(output.exists())
        record = dispatch(RULE)
        candidate = load_json(output)
        jsonschema.validate(candidate, load_json(PLUGIN / "schemas/plan.schema.json"))
        jsonschema.validate(record, load_json(PLUGIN / "schemas/model-run.schema.json"))
        paths = project_paths(self.root)
        self.assertTrue(verified_run(paths, candidate, "plan", candidate))
        del record["lean"]["acceptance"]
        write_json(receipt_path(paths, record["binding"], record["output_sha256"]), record)
        with self.assertRaisesRegex(PyramidError, "acceptance checks"):
            verified_run(paths, candidate, "plan", candidate)

    def test_internal_failure_and_binding(self):
        obs = self.state["nodes"]["T"]["last_audit"]["proofs"][0]["run"]["observations"]
        for changes in [dict(exit_code=1), dict(mismatches=1), dict(checked=1), dict(checked=True),
                        dict(owner="G/EV"), dict(external_sha256="0"*64), dict(checks={"unit":"failed"}),
                        dict(checks={}), dict(exit_code=False), dict(unittest="FAILED")]:
            with self.subTest(changes=changes), self.assertRaisesRegex(PyramidError, "internal"):
                obs[1]["artifacts"] = [self.internal("T", **changes)]
                self.deliver("T")
        obs[1]["artifacts"] = []
        with self.assertRaisesRegex(PyramidError, "internal"):
            self.deliver("T")

    @patch("pyramid_lean.run_lean")
    def test_mixed_outcomes_never_report_formal_intent(self, lean):
        import copy
        from pyramid_acceptance import applicability
        self.plan["model_policy"] = dict(lean=True, lean_acceptance="auto")
        self.assertEqual(applicability(self.plan)["standard"], {})
        for original in ("O", "G"):
            n = copy.deepcopy(next(n for n in self.plan["nodes"] if n["id"] == original))
            n["id"] += "X"
            n["acceptance_criteria"][0]["id"] += "X"
            e = n["required_evidence"][0]
            e["verification"]["criteria"][0] += "X"
            if original == "O":
                e["verification"]["reuse"] = "GX/EV"
            else:
                e["type"] = "design-review"
                e["verification"]["method"] = "review"
            self.plan["nodes"].append(n)
        self.plan["edges"].extend([{"from":"OX","to":"I","type":"contributes-to"},
                                   {"from":"OX","to":"GX","type":"validated-by"}])
        self.contract["goals"]["OX/AC-OX"] = "z"
        scope = applicability(self.plan)
        self.assertEqual(scope["formal"], ["G","O","T"])
        self.assertEqual(set(scope["standard"]), {"I","OX","GX"})
        self.assertTrue(verify(self.plan))
        self.assertFalse(any("requirements" in r["check"] for r in verify(self.plan)))
        self.assertEqual(self.deliver("I"), [])
        for node in self.plan["nodes"]:
            node["source_requirements"] = (["REQ-001", "REQ-002"] if node["id"] == "I" else
                                           ["REQ-002"] if node["id"].endswith("X") else ["REQ-001"])
        self.plan["model_policy"]["strategy"] = {"areas": {
            "REQ-001": {"mode": "both"}, "REQ-002": {"mode": "off"}}}
        self.assertEqual(applicability(self.plan)["formal"], ["G", "O", "T"])
        self.plan["model_policy"]["strategy"]["areas"]["REQ-002"]["mode"] = "both"
        with self.assertRaisesRegex(PyramidError, "eligible proof chain"):
            applicability(self.plan)
        del self.plan["model_policy"]["strategy"]
        self.contract["gates"]["AC-G"] = "!x y"
        with self.assertRaisesRegex(PyramidError, "sufficiency gates"):
            verify(self.plan)

    @patch("pyramid_lean.run_lean")
    def test_no_enumerable_outcomes(self, lean):
        self.plan["model_policy"] = dict(lean=True, lean_acceptance="auto")
        self.plan["nodes"][1]["required_evidence"][0]["verification"]["method"] = "review"
        self.contract.update(inputs=[], gates={}, evidence={})
        self.assertEqual(verify(self.plan), [])
        lean.assert_not_called()

    def test_block_limit_preflight(self):
        from pyramid_lean import Checker
        with self.assertRaisesRegex(PyramidError, "block budget"):
            Checker({"requirements":{"R":["many", [["x"]]*769]}})

    @unittest.skipUnless(shutil.which("lean"), "requires local Lean 4")
    def test_thirteenth_clause_is_preserved(self):
        self.contract["evidence"]["G/EV"] = ";".join(["!x y"] * 12 + ["x !y"])
        self.assertTrue(verify(self.plan))
        self.contract["evidence"]["G/EV"] = ";".join(["!x y"] * 12 + ["!x !y"])
        with self.assertRaisesRegex(PyramidError, "restricted input"):
            verify(self.plan)

    def test_modes_and_report_schema(self):
        import pyramid
        from pyramid_verification import render_guide
        args = ["models", "select", "--project", str(self.root), "--host", "codex", "--output", "policy"]
        for flags, expected in [([], None), (["--lean-acceptance"], "strict"),
                                (["--lean-acceptance","auto"], "auto")]:
            self.assertEqual(pyramid.build_parser().parse_args(args + flags).lean_acceptance, expected)
        for n in self.plan["nodes"]:
            n["title"] = "Example"
            for ev in n["required_evidence"]:
                v = ev["verification"]
                if "reuse" not in v:
                    v.update(inputs=["a.py"], environment="test", not_applicable={"visual":"none"})
        self.plan["model_policy"] = dict(lean=True, lean_acceptance="auto")
        self.assertIn("lean-internal-v1", render_guide(self.plan))
        self.plan["nodes"][1]["required_evidence"][0]["type"] = "review"
        self.assertIn("Standard acceptance applies", render_guide(self.plan))
        jsonschema.validate(json.loads((self.root / "G.json").read_text()),
                            json.loads((PLUGIN / "schemas/lean-internal.schema.json").read_text()))
