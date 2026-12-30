"""Adversarial probe plans, Execute submissions and matched controls."""
import copy
from unittest.mock import patch

from spec_lint_support import AdmissionFixture, CASES, PLAN, WORK, NID, TARGET, trial
import test_execution_probes as fixtures
import pyramid_core as core
import pyramid_lean as lean
from pyramid_model_policy import ROLES


class ProbePlanTests(AdmissionFixture):
    @patch.object(lean, "run_lean")
    def test_specification_admission_pairs(self, run):
        # The standalone replay runs Lean. CI can still test binding without the toolchain.
        expected = {
            **dict.fromkeys(PLAN[:3], "tautological"),
            **dict.fromkeys(PLAN[3:], "vacuous"),
            **dict.fromkeys(WORK, "Execute cannot"),
            "deliverables": "Protected intent", "dependency": "Protected intent",
            "active-replan": "Execute cannot", "unrelated-atom": "Lean atom y", "routed-work": "Execute cannot",
        }
        self.assertEqual(set(CASES), expected.keys())
        for case, reason in expected.items():
            with self.subTest(case=case):
                self.assertIn(reason, trial(case, True))
                self.assertEqual("accepted", trial(case, False))
        self.assertEqual(6, run.call_count)

    def test_active_replan_cannot_relabel_the_same_actor(self):
        self.claim()
        self.node["acceptance_criteria"][0]["description"] = "Check only the happy path."
        with self.assertRaisesRegex(core.PyramidError, "Execute cannot"):
            core.replan_project(self.root, self.case.write("update.json", self.plan), " Worker ",
                                "Revise the plan", True, allow_intent_change=True)
        self.assertEqual(core.load_project(self.root)[2]["nodes"][NID]["owner"], "worker")

    def test_older_probe_plan_can_be_repaired_before_dispatch(self):
        self.spec["procedure"] = "pytest ; exit 0"
        with patch("pyramid_probe_spec.spec_lint", return_value=[]):
            self.create()
        head = self.root / ".pyramid/head.json"
        original = head.read_bytes()
        with self.assertRaisesRegex(core.PyramidError, "vacuous"):
            core.take_task(self.root, "worker", nid=NID)
        self.assertEqual(original, head.read_bytes())
        self.spec["procedure"] = "Exercise the supported and unsupported operations"
        core.replan_project(self.root, self.case.write("fixed.json", self.plan), "planner",
                            "Owner approved reviewed command", True, allow_intent_change=True)
        core.take_task(self.root, "worker", nid=NID)

    @patch.object(lean, "run_lean")
    def test_lean_producer_cannot_borrow_an_unrelated_target(self, run):
        from pyramid_acceptance import verify
        rule = "!x y; x !y"
        self.plan["model_policy"] = dict(host="codex", roles=dict.fromkeys(ROLES, "m"),
                                         lean=True, lean_acceptance=True)
        goals = {k: rule for group in lean.contract_text(self.plan).values() for k in group}
        evidence = {}
        for node in self.plan["nodes"]:
            for ev in node["required_evidence"]:
                spec = ev["verification"]
                if "reuse" in spec:
                    continue
                evidence[node["id"] + "/" + ev["id"]] = rule
                spec.update(method="command", inputs=self.spec["inputs"], probe=copy.deepcopy(self.spec["probe"]),
                            observations=["external", "internal"], not_applicable={"visual": "No UI"},
                            lean_bindings={x: {"criterion": spec["criteria"][0], "target": TARGET} for x in ("x", "y")})
        self.plan["lean_acceptance"] = dict(inputs=["x"], goals=goals, gates={"AC-290-01": rule}, evidence=evidence)
        self.assertEqual([], core.validate_plan(self.plan))
        self.assertTrue(verify(self.plan))
        self.case.node("CONTRACT-102")["required_evidence"][0]["verification"].pop("lean_bindings")
        self.assertIn("binding on this evidence producer", " ".join(core.validate_plan(self.plan)))

    def test_impossible_premises_do_not_report_a_successful_implication(self):
        checker = lean.Checker({"requirements": {"A": ["yes", [["x"]]], "B": ["no", [["!x"]]]}})
        checker.check("sufficiency contradictory", ["A", "B"], ["A"])
        self.assertIn("unsatisfiable premises", checker.errors[-1])
        self.assertFalse(checker.results[-1]["passed"])
        checker.check("sufficiency legitimate", ["A"], ["A"])
        self.assertTrue(checker.results[-1]["passed"])

    @patch.object(lean, "run_lean")
    def test_tautological_clause_cannot_supply_atom_link(self, run):
        self.spec["lean_bindings"] = {x: {"criterion": "AC-101-01", "target": TARGET} for x in ("x", "y")}
        formulas = {k.split("/")[-1]: "!x y; x !y" for g in lean.contract_text(self.plan).values() for k in g}
        formulas["AC-101-01"] = "x; y !y"
        with self.assertRaisesRegex(core.PyramidError, "Lean atom y"):
            lean.check_plan(self.plan, formulas, self.fail)

    def test_replan_invalidates_reuse_consumer_and_preserves_independent_sibling(self):
        consumer, sibling = "CONTRACT-102", "TASK-201"
        self.plan["edges"] = [e for e in self.plan["edges"] if e["type"] not in {"requires", "contract-requires"}]
        self.plan["edges"].append({"from": "GATE-290", "to": NID, "type": "validation-requires"})
        ev = self.case.node(consumer)["required_evidence"][0]
        ev["verification"] = {"criteria": ["AC-102-01"], "reuse": f"{NID}/{fixtures.EID}"}
        self.fixture.create()
        run = self.fixture.execute()
        self.fixture.submit(self.fixture.review(run))
        self.case.implement(sibling)
        core.take_task(self.root, "worker", nid=consumer)
        proof = core.inspect_project(self.root, harness=consumer)["reusable_proofs"][0]
        result = self.case.result(consumer, proof)
        core.update_task(self.root, consumer, "worker", "implemented",
                         result_path=self.case.write("result.json", result))
        audit = self.fixture.review(run)
        audit.update(target=consumer, affected_claims=[consumer])
        audit["evidence_bundle"][0]["requirement"] = ev["id"]
        core.audit_node(self.root, consumer, "checker", "pass", self.case.write("audit.json", audit))
        self.node["agent"]["deliverables"] = ["Updated public deliverable"]
        revised = self.case.write("revised.json", self.plan)
        preview = core.replan_project(self.root, revised, "planner", "owner decision", False, allow_intent_change=True)
        self.assertIn(consumer, preview["invalidated_claims"])
        self.assertNotIn(sibling, preview["invalidated_claims"])
        core.replan_project(self.root, revised, "planner", "owner decision", True, allow_intent_change=True)
        states = core.load_project(self.root)[2]["nodes"]
        self.assertEqual(states[consumer]["verification"], "pending")
        self.assertEqual(states[sibling]["verification"], "passed")

    def test_non_probe_contract_retains_legacy_rules(self):
        self.spec.pop("probe")
        self.spec["procedure"] = "pytest ; exit 0"
        self.create()
        self.node["agent"]["deliverables"] = ["Revised output"]
        core.replan_project(self.root, self.case.write("edit.json", self.plan), "planner", "change", True)
