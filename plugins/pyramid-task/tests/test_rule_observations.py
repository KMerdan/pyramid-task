"""Real CLI controls for file attribution, scope revision and compact inspection."""
import json
import sys

from jsonschema import Draft202012Validator
from referencing import Registry, Resource

import test_principle_authority as fixtures

sys.path.insert(0, str(fixtures.RUNTIME.parent))
from pyramid_rules import task_record_errors

DOC = "RESEARCH-101"
WRITER = "CONTRACT-102"
SCOPE = "src/contracts/**"
FILE = "src/contracts/run.py"


class ScopedObservations(fixtures.RuleFixture):
    def setUp(self):
        super().setUp()
        self.plan = json.loads((fixtures.PLUGIN / "assets/example-plan.json").read_text())
        # Allow these two disjoint claims to start together under one common audit.
        self.plan["edges"] = [e for e in self.plan["edges"] if e["type"] != "requires"]
        self.plan["edges"].append({"from": "GATE-290", "to": DOC, "type": "validation-requires"})
        self.cli("create", "--mode", "greenfield", "--actor", "planner", "--plan",
                 self.artifact("first.json", self.plan))
        self.source = self.project / FILE
        self.source.parent.mkdir(parents=True)
        self.source.write_text("before")
        self.scope(1, SCOPE)

    def scope(self, revision, pattern):
        text = f"Require independent execution on {pattern}, revision {revision}."
        self.document(text=text)
        rule = self.proposal(action="record" if revision == 1 else "revise", base_revision=revision-1,
                             scope={"level": "component", "components": [], "paths": [pattern]},
                             source={"kind": "document", "location": fixtures.SOURCE, "quote": text}, statement=text)
        self.approve_replan(self.artifact("decision.json", dict(self.plan, rule_proposals=[rule])))

    def take(self, node):
        return self.cli("take", "--node", node, "--actor", "worker-" + node)["packet"]

    def send(self, node, packet, files=(), *, guard=True):
        result = dict(self.work_result(packet, node), changed_files=list(files))
        check = ("--expected-guard", packet["mutation_guard"]) if guard else ()
        self.cli("update", "--node", node, "--actor", "worker-" + node, "--status", "implemented",
                 "--result", self.artifact(node + ".json", result), *check)

    def active(self, node=DOC):
        return self.cli("inspect", "--rules", node)["applicability"]["current"]

    def test_snapshots_and_packets_omit_private_watch_data(self):
        from pyramid_observer import visualization_snapshot

        doc = self.take(DOC)
        self.assertNotIn(FILE, json.dumps(doc))
        self.assertNotIn("rule_inputs", json.dumps(doc))
        graph = json.loads((self.metadata / "graph.json").read_text())
        self.assertNotIn(FILE, json.dumps(visualization_snapshot(graph)))
        self.assertNotIn(FILE, json.dumps(graph))
        current = next(n["state"] for n in graph["nodes"] if n["id"] == DOC)
        self.assertRegex(current["rule_inputs"][fixtures.RUNNER_RULE], r"^[a-f0-9]{64}$")
        self.source.write_text("unreported")
        self.send(DOC, doc)
        graph = json.loads((self.metadata / "graph.json").read_text())
        self.assertNotIn(FILE, json.dumps(graph))
        current = next(n["state"] for n in graph["nodes"] if n["id"] == DOC)
        self.assertEqual([fixtures.RUNNER_RULE], current["rule_changes"])
        self.assertNotIn(FILE, json.dumps(visualization_snapshot(graph)))
        self.assertEqual(["observed-change"], self.active()[0]["matches"])

    def test_parallel_runtime_observation_protects_only_the_authorized_writer(self):
        doc, writer = self.take(DOC), self.take(WRITER)
        self.source.write_text("by writer")
        self.send(WRITER, writer, [FILE])
        self.assertEqual([], self.active())
        self.send(DOC, doc)
        self.assertEqual([], self.active())
        guard = self.cli("inspect", "--audit-readiness", DOC)["audit_guard"]
        self.cli("audit", "--node", DOC, "--actor", "reviewer", "--result", "pass", "--expected-guard", guard,
                 "--evidence", self.artifact("review.json", self.review_result(DOC)))
        self.assertEqual("proof_gap", self.active(WRITER)[0]["status"])

    def test_late_writer_submission_can_account_for_an_overlapping_claim_only(self):
        doc, writer = self.take(DOC), self.take(WRITER)
        self.source.write_text("by writer")
        self.send(DOC, doc)
        self.assertEqual(["observed-change"], self.active()[0]["matches"])
        self.send(WRITER, writer, [FILE])
        self.assertEqual([], self.active())
        self.assertEqual("proof_gap", self.active(WRITER)[0]["status"])

    def test_a_later_serial_write_cannot_excuse_an_earlier_identical_edit(self):
        doc = self.take(DOC)
        self.source.write_text("same content")
        self.send(DOC, doc)
        self.source.write_text("before")
        writer = self.take(WRITER)
        self.source.write_text("same content")
        self.send(WRITER, writer, [FILE])
        self.assertEqual(["observed-change"], self.active()[0]["matches"])

    def test_parallel_rule_revision_preserves_unrelated_guard_and_writer_obligation(self):
        doc, writer = self.take(DOC), self.take(WRITER)
        self.source.write_text("by writer")
        self.send(WRITER, writer, [FILE])
        self.assertEqual([], self.active())
        self.scope(2, SCOPE)
        self.assertEqual([], self.active())
        self.send(DOC, doc)
        self.assertEqual([], self.active())
        current = self.active(WRITER)[0]
        self.assertEqual((2, "proof_gap"), (current["revision"], current["status"]))

    def test_revision_cannot_excuse_a_further_edit_to_the_same_path(self):
        doc, writer = self.take(DOC), self.take(WRITER)
        self.source.write_text("by writer")
        self.send(WRITER, writer, [FILE])
        self.assertEqual([], self.active())
        self.source.write_text("a different unreported edit")
        self.scope(2, SCOPE)
        self.assertEqual(["observed-change"], self.active()[0]["matches"])
        self.send(DOC, doc, guard=False)
        self.assertEqual("proof_gap", self.active()[0]["status"])

    def fail_writer(self):
        failed = dict(self.review_result(WRITER), result="fail", recommended_action="repair")
        failed["checks"][0]["result"] = "failed"
        result = self.cli("audit", "--node", WRITER, "--actor", "checker", "--result", "fail",
                          "--evidence", self.artifact("failed.json", failed))
        self.assertEqual("needs-rework", result["packet"]["execution"])

    def rework_writer(self, *, writer_first):
        doc, writer = self.take(DOC), self.take(WRITER)
        self.source.write_text("by writer")
        if writer_first:
            self.send(WRITER, writer, [FILE])
            self.send(DOC, doc)
        else:
            self.send(DOC, doc)
            self.send(WRITER, writer, [FILE])
        self.assertEqual([], self.active())
        self.fail_writer()
        self.assertEqual([], self.active())
        packet = self.take(WRITER)
        self.assertEqual([], self.active())
        self.source.write_text("independent repair")
        self.send(WRITER, packet, [FILE])
        self.assertEqual([], self.active())
        self.assertEqual("proof_gap", self.active(WRITER)[0]["status"])

    def test_parallel_writer_rework_keeps_prior_attribution(self):
        self.rework_writer(writer_first=True)

    def test_late_parallel_writer_rework_keeps_prior_attribution(self):
        self.rework_writer(writer_first=False)

    def test_another_claim_cannot_mask_an_earlier_edit_by_reporting_it(self):
        doc = self.take(DOC)
        self.source.write_text("earlier unexpected change")
        writer = self.take(WRITER)
        self.send(WRITER, writer, [FILE])  # No actual change in this claim.
        self.assertEqual(["observed-change"], self.active()[0]["matches"])
        self.send(DOC, doc)
        self.assertEqual("proof_gap", self.active()[0]["status"])

    def test_an_observed_edit_outside_the_declaring_workers_scope_remains_unresolved(self):
        self.scope(2, "src/unowned/**")
        doc, writer = self.take(DOC), self.take(WRITER)
        extra = self.project / "src/unowned/other.py"
        extra.parent.mkdir()
        extra.write_text("unexpected")
        self.send(WRITER, writer, ["src/unowned/other.py"])
        self.send(DOC, doc)
        self.assertEqual(["observed-change"], self.active()[0]["matches"])

    def test_an_extra_path_or_later_edit_does_not_match_the_peer_observation(self):
        doc, writer = self.take(DOC), self.take(WRITER)
        self.source.write_text("by writer")
        self.send(WRITER, writer, [FILE])
        extra = self.source.with_name("other.py")
        extra.write_text("unreported")
        self.assertEqual(["observed-change"], self.active()[0]["matches"])
        extra.unlink()
        self.source.write_text("later edit")
        self.send(DOC, doc)
        self.assertEqual(["observed-change"], self.active()[0]["matches"])

    def test_serial_late_deletion_rebinds_only_to_intersecting_revisions(self):
        doc = self.take(DOC)
        self.source.unlink()
        self.send(DOC, doc)
        self.assertEqual(["observed-change"], self.active()[0]["matches"])
        self.scope(2, "design/diagrams/**")
        self.assertEqual([], self.active())
        self.scope(3, FILE)
        self.assertEqual((3, ["observed-change"]), (self.active()[0]["revision"], self.active()[0]["matches"]))

    def test_in_progress_replan_keeps_late_changes_without_comparing_different_scopes(self):
        doc = self.take(DOC)
        self.source.write_text("unreported")
        self.scope(2, "design/diagrams/**")
        self.assertEqual([], self.active())
        self.scope(3, FILE)
        self.assertEqual(["observed-change"], self.active()[0]["matches"])
        self.send(DOC, doc, guard=False)
        self.assertEqual(["observed-change"], self.active()[0]["matches"])

    def test_legacy_records_stay_conservative_and_invalid_watches_are_rejected(self):
        rid = fixtures.RUNNER_RULE
        self.assertFalse(task_record_errors(DOC, {"rule_inputs": {rid: "0" * 64}, "rule_changes": [rid]}))
        for invalid in ({"rule_inputs": {rid: {"revision": 0, "version": 1, "files": {}}}},
                        {"rule_changes": {rid: {"revision": 1, "version": 2, "started": 1, "paths": [FILE],
                                                 "observed": {}, "attributions": ["unverified"]}}},
                        {"rule_changes": {rid: {"revision": 1, "version": 2, "started": 1, "paths": ["../outside"],
                                                 "observed": {}}}}):
            self.assertTrue(task_record_errors(DOC, invalid))


class GlobalRuleLimit(fixtures.RuleFixture):
    def test_global_view_counts_omissions_and_scoped_view_filters_before_limiting(self):
        self.create_legacy()
        for start, end in ((0, 40), (40, 66)):
            proposals = []
            for i in range(start, end):
                text = f"Obligation {i}."
                proposals.append(self.proposal(
                    id=f"RULE-{i:03}", statement=text, conflicts_with=["RULE-000"] if i else [],
                    scope={"level": "component", "components": [DOC if i == 65 else WRITER], "paths": []},
                    source={"kind": "owner", "location": f"decision-{i}", "quote": text}))
            self.approve_replan(self.plan_with("batch.json", *proposals))
        compact = self.rules()
        self.assertEqual(64, len(compact["rules"]))
        self.assertEqual((2, 1), (compact["rules_omitted"], compact["conflicts_omitted"]))
        self.assertEqual(64, len(compact["conflicts"]))
        self.assertIn("--full", compact["next_action"])
        full = self.rules(full=True)
        self.assertEqual((66, 65), (len(full["rules"]), len(full["conflicts"])))
        scoped = self.cli("inspect", "--rules", DOC)
        self.assertEqual(["RULE-065"], [row["id"] for row in scoped["rules"]])
        self.assertEqual(1, len(scoped["conflicts"]))
        schemas = {f.name: json.loads(f.read_bytes()) for f in (fixtures.PLUGIN / "schemas").glob("*.json")}
        registry = Registry().with_resources((s["$id"], Resource.from_contents(s))
                                             for s in schemas.values() if "$id" in s)
        for report in (compact, full, scoped):
            Draft202012Validator(schemas["rule-view.schema.json"], registry=registry).validate(report)
