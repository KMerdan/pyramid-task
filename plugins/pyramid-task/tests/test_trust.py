"""Trust is computed from current observations, authority and the accepted graph."""
from __future__ import annotations

import json
from pathlib import Path
import unittest

import test_execution_probes as fixture
from pyramid_core import PyramidError, audit_node, close_project, load_project, take_task, update_task, validate_plan
from pyramid_probe_gate import assumptions

NID, EID = fixture.NID, fixture.EID
OTHER = "CONTRACT-102"


class TrustTests(unittest.TestCase):
    def setUp(self):
        self.probes = fixture.ExecutionProbeTests()
        self.probes.setUp()
        self.addCleanup(self.probes.doCleanups)
        self.case = self.probes.case
        self.plan = self.probes.plan
        self.root = self.probes.root
        self.assumption = self.plan["intent"]["assumptions"][0]

    def observe(self):
        return assumptions(self.root, *load_project(self.root)[1:])[0]

    def close(self):
        self.probes.complete()
        closed = close_project(self.root, "owner")
        report = json.loads(Path(closed["report"]).read_text())
        fixture.validate(report, "final-report")
        return report["trust_manifest"]

    def judgment_case(self, marked):
        if marked:
            self.case.node(NID)["acceptance_criteria"][0]["judgment_only"] = True
        self.probes.create()
        return self.close()["nodes"][NID]

    def test_declared_judgment_caps_even_passing_probe(self):
        self.assertEqual("review_only", self.judgment_case(True)["strength"])

    def test_machine_claim_gets_execution_credit(self):
        self.assertEqual("execution_and_review", self.judgment_case(False)["strength"])

    def review_case(self, actor):
        self.probes.create()
        self.probes.submit(self.probes.review(self.probes.execute()))
        take_task(self.root, "worker", nid=OTHER)
        update_task(self.root, OTHER, "worker", "implemented",
                    result_path=self.case.write("result.json", self.case.result(OTHER)))
        audit = {"schema": "audit-result-v1", "target": OTHER, "result": "pass",
                 "affected_claims": [OTHER], "recommended_action": "advance"}
        head = self.root / ".pyramid/head.json"
        before = head.read_bytes()
        try:
            return audit_node(self.root, OTHER, actor, "pass", self.case.write("audit.json", audit))
        except PyramidError:
            self.assertEqual(before, head.read_bytes())
            raise

    def test_review_only_self_audit_cannot_enter_graph(self):
        with self.assertRaisesRegex(PyramidError, "implementer"):
            self.review_case("  WORKER  ")

    def test_review_only_independent_actor_can_advance(self):
        self.assertEqual("pass", self.review_case("other")["status"])

    def validation_case(self, drift):
        self.assumption["validity"] = {"effect": "invalidating", "requirement": EID, "linked_nodes": [OTHER]}
        self.probes.create()
        self.probes.submit(self.probes.review(self.probes.execute()))
        if drift:
            self.probes.source.write_text(fixture.SOURCE + "# changed\n")
        else:
            (self.root / "unrelated.txt").write_text("independent")
        return self.observe()

    def test_stale_probe_cannot_discharge_assumption(self):
        self.assertEqual("stale", self.validation_case(True)["status"])

    def test_unrelated_input_does_not_block_discharge(self):
        self.assertEqual("probe_reviewed", self.validation_case(False)["status"])

    def test_mixed_claim_and_expired_scope_only_lower_linked_consumers(self):
        self.assumption["validity"] = {"effect": "scoping", "linked_nodes": ["TASK-201"],
                                       "review_by": "2000-01-01T00:00:00Z"}
        self.probes.create()
        manifest = self.close()
        self.assertEqual("pyramid-trust-manifest-v2", manifest["schema"])
        self.assertEqual({"independence": "independent", "strength": "review_only",
                          "freshness": "refuted_or_expired"}, manifest["trust"])
        for nid, row in manifest["nodes"].items():
            self.assertEqual("fresh" if nid in {NID, OTHER} else "refuted_or_expired", row["trust"]["freshness"])
            self.assertTrue(all(grade == row["trust"] for grade in row["criteria"].values()))
        self.assertEqual("exec_verified", manifest["nodes"][NID]["trust"]["strength"])

    def test_per_criterion_profiles_distinguish_local_review_in_same_probe(self):
        node = self.case.node(NID)
        node["acceptance_criteria"].append({"id": "AC-STYLE", "description": "Wording is readable.",
                                            "judgment_only": True})
        self.probes.spec["criteria"].append("AC-STYLE")
        fixture.validate(self.plan, "plan")
        self.probes.create()
        manifest = self.close()
        row = manifest["nodes"][NID]
        self.assertEqual("exec_verified", row["criteria"]["AC-101-01"]["strength"])
        self.assertEqual("review_only", row["criteria"]["AC-STYLE"]["strength"])
        self.assertEqual("review_only", row["trust"]["strength"])
        self.assertEqual(["AC-STYLE"], row["judgment_only"])

    def test_cycle_and_reordered_reuse_converge_without_unrelated_downgrade(self):
        from pyramid_trust import propagate

        def row(deps, strength="exec_verified", independence="independent"):
            return {"trust_dependencies": deps, "criteria": {"ac": {
                "strength": strength, "independence": independence, "freshness": "fresh"}}}

        for ids in (["A", "B", "C", "D"], ["D", "C", "B", "A"]):
            nodes = {"A": row(["B"]), "B": row(["C"]), "C": row(["A"], "waived", "human_signed"), "D": row([])}
            propagate({i: nodes[i] for i in ids},
                      [{"linked_nodes": ["B"], "validation_node": None, "status": "stale"}])
            for nid in ("A", "B", "C"):
                self.assertEqual({"strength": "waived", "independence": "human_signed", "freshness": "stale"},
                                 nodes[nid]["trust"])
            self.assertEqual("fresh", nodes["D"]["trust"]["freshness"])
            self.assertEqual("exec_verified", nodes["D"]["trust"]["strength"])

    def test_judgment_and_authority_fields_cannot_discharge_validation(self):
        criterion = self.case.node(NID)["acceptance_criteria"][0]
        criterion["judgment_only"] = "true"
        self.assertTrue(validate_plan(self.plan))
        criterion["judgment_only"] = True
        for key in ("status", "validated", "accepted", "approval"):
            self.assumption[key] = "granted"
            self.assertTrue(validate_plan(self.plan))
            del self.assumption[key]
        self.assumption["validity"] = {"effect": "invalidating", "requirement": EID, "linked_nodes": [OTHER]}
        self.assumption["validity"]["acceptance_rule"] = "RULE-FAKE"
        self.assertTrue(validate_plan(self.plan))
        del self.assumption["validity"]["acceptance_rule"]
        self.probes.create()
        self.probes.complete()
        self.assertEqual("unverified", self.observe()["status"])
        with self.assertRaisesRegex(PyramidError, "invalidating assumption"):
            close_project(self.root, "owner")

    def test_worker_cannot_submit_trust_by_failing_or_passing_audit(self):
        self.probes.create()
        audit = self.probes.review(self.probes.execute())
        head = self.root / ".pyramid/head.json"
        before = head.read_bytes()
        for verdict in ("pass", "fail"):
            for key in ("assumptions", "trust_manifest", "trust", "close_verify_digest"):
                payload = {**audit, key: "forged", "result": verdict}
                with self.assertRaisesRegex(PyramidError, "trust decisions"):
                    audit_node(self.root, NID, "checker", verdict, self.case.write("forged.json", payload))
                self.assertEqual(before, head.read_bytes())
        self.probes.submit(audit)
        take_task(self.root, "worker", nid=OTHER)
        forged = dict(self.case.result(OTHER), assumption_status="accepted")
        before = head.read_bytes()
        with self.assertRaisesRegex(PyramidError, "trust decisions"):
            update_task(self.root, OTHER, "worker", "implemented", result_path=self.case.write("forged.json", forged))
        self.assertEqual(before, head.read_bytes())

    def test_accepted_scope_requires_matching_live_owner_exception_and_never_replaces_probe(self):
        from argparse import Namespace
        import test_principle_authority as rules
        from pyramid_core import replan_project
        from pyramid_rule_exceptions import run

        self.assumption.pop("validation_node")
        self.assumption.update(statement=rules.STATEMENT, validity={
            "effect": "scoping", "linked_nodes": [NID], "acceptance_rule": rules.RUNNER_RULE})
        fixture.validate(self.plan, "plan")
        self.probes.create()
        self.assertEqual("unverified", self.observe()["status"])
        rule = rules.RuleFixture()
        rule.project = self.root
        rule.document()
        proposal = rule.proposal(allow_exception=True,
                                 scope={"level": "component", "components": [NID], "paths": []})
        candidate = self.case.write("rule.json", dict(self.plan, rule_proposals=[proposal]))
        args = (self.root, candidate, "planner", "Record an owner-approved rule")
        preview = replan_project(*args, apply=False)
        replan_project(*args, apply=True, approved_by="fixture-owner", approval_reference="owner-record",
                       approved_rules_sha256=preview["rules"]["rules_sha256"])
        grant = Namespace(project=self.root, actor="planner", node=NID, rule=rules.RUNNER_RULE, revision=1,
                          reason="Document a scoped limitation", revoke=None, until="2099-01-01T00:00:00Z",
                          apply=False, approved_by="fixture-owner", approval_reference="owner-exception")
        grant.expected_preview = run(grant)[0]["preview_sha256"]
        grant.apply = True
        approved = run(grant)[0]["event"]["after"]["id"]
        self.assertEqual("unverified", self.observe()["status"])
        with self.assertRaisesRegex(PyramidError, "proof_gap"):
            self.probes.submit(self.probes.review({"proof_id": "PROBE-" + "0" * 64}))
        self.probes.complete()
        record = self.observe()
        self.assertEqual("accepted", record["status"])
        self.assertEqual([approved], record["exception_ids"])
        self.assertEqual([], record["proof_ids"])
        _, plan, state = load_project(self.root)
        plan["intent"]["assumptions"][0]["statement"] = "Different claim"
        self.assertEqual("unverified", assumptions(self.root, plan, state)[0]["status"])
        report = json.loads(Path(close_project(self.root, "owner")["report"]).read_text())
        self.assertEqual("waived", report["trust_manifest"]["trust"]["strength"])
        self.assertEqual("human_signed", report["trust_manifest"]["trust"]["independence"])

    def test_transitive_probe_reuse_keeps_every_implementer_out_of_review(self):
        """Isolate A → B → C reuse from ordinary task dependencies."""
        leaf = "TASK-201"
        self.plan["edges"] = [e for e in self.plan["edges"] if e["type"] not in {"requires", "contract-requires"}]
        self.plan["edges"].append({"from": "GATE-290", "to": NID, "type": "validation-requires"})
        for consumer, producer in ((OTHER, NID), (leaf, OTHER)):
            ev = self.case.node(consumer)["required_evidence"][0]
            source = self.case.node(producer)["required_evidence"][0]
            ev["verification"] = {"criteria": ev["verification"]["criteria"], "reuse": producer + "/" + source["id"]}
        self.case.node(OTHER)["acceptance_criteria"][0]["judgment_only"] = True
        self.probes.create()
        run = self.probes.execute()
        self.probes.submit(self.probes.review(run))

        def prepare(nid, actor):
            proof = fixture.core.inspect_project(self.root, harness=nid)["reusable_proofs"][0]
            if actor:
                take_task(self.root, actor, nid=nid)
                result = self.case.result(nid, proof)
                update_task(self.root, nid, actor, "implemented", result_path=self.case.write("result.json", result))

            def review(reviewer):
                audit = self.probes.review(run)
                audit.update(target=nid, affected_claims=[nid], proofs=[proof])
                ev = self.case.node(nid)["required_evidence"][0]
                audit["evidence_bundle"][0].update(requirement=ev["id"], reviewer=reviewer)
                audit_node(self.root, nid, reviewer, "pass", self.case.write("audit.json", audit))
            return review

        prepare(OTHER, "middle")("checker")
        review_leaf = prepare(leaf, "leaf")
        head = self.root / ".pyramid/head.json"
        original = head.read_bytes()
        for actor in ("operator", "leaf", "middle"):
            with self.subTest(actor=actor), self.assertRaisesRegex(PyramidError, "implementer"):
                review_leaf(actor)
            self.assertEqual(original, head.read_bytes())
        review_leaf("checker")
        for nid, actor in (("GATE-290", "gate"), ("OUTCOME-010", None), ("INTENT-001", None)):
            prepare(nid, actor)("checker")
        report = json.loads(Path(close_project(self.root, "owner")["report"]).read_text())
        linked = report["trust_manifest"]["nodes"][leaf]
        self.assertIn(OTHER, linked["trust_dependencies"])
        self.assertEqual("review_only", linked["trust"]["strength"])
        self.assertEqual("independent", linked["trust"]["independence"])
