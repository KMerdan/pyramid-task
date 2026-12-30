"""Inspect what both host adapters send, including the automatic Check call."""
import json
import unittest
from unittest.mock import patch

import jsonschema

import test_model_routing as routing
import test_principle_authority as rules
from pyramid_errors import PyramidError
from pyramid_files import load_json, write_json
from pyramid_state import canonical_sha256


class RuleDispatchTests(unittest.TestCase):
    setUp = routing.RoutingTests.setUp
    cli = routing.RoutingTests.cli
    worker = routing.RoutingTests.worker

    def start(self, host):
        self.project = self.root
        rules.RuleFixture.document(self)
        self.cli("create", "--mode", "greenfield", "--plan", rules.PLUGIN / "assets/example-plan.json",
                 "--actor", "planner")
        self.nid = "RESEARCH-101"
        scope = {"level": "component", "components": [self.nid], "paths": []}
        registered = rules.RuleFixture.proposal(self, scope=scope, authority="established",
                                                counterexamples=["Output alone does not identify the executor."])
        local = dict(registered, id="RULE-LOCAL", scope={"level": "intent"}, statement="This time only.")
        candidate = self.files / "successor.json"
        write_json(candidate, dict(self.plan, rule_proposals=[registered, local]))
        command = ("replan", "--plan", candidate, "--actor", "coordinator", "--reason", "Use the decision")
        digest = self.cli(*command, "--preview")["rules"]["rules_sha256"]
        self.cli(*command, "--apply", *rules.RuleFixture.approval(self, digest))
        self.cli("archive", "--actor", "owner", "--reason", "Move on")
        if host == "claude":
            self.policy.update(host=host, resolved=dict(self.policy["roles"]))
            write_json(self.policy_file, self.policy)
        self.plan["plan_id"] = "PLAN-NEXT"
        next(n for n in self.plan["nodes"] if n["id"] == self.nid)["kind"] = "implementation"
        out, receipt = self.worker(self.plan, "plan", host=host)
        self.assertEqual(1, self.count)
        carried, = self.worker_context["project_rules"]
        self.assertEqual(rules.RUNNER_RULE, carried["id"])
        self.assertEqual(1, carried["revision"])
        self.assertEqual(rules.SOURCE, carried["source"]["location"])
        for key in ("authority", "scope", "counterexamples", "obligation", "statement"):
            self.assertEqual(registered[key], carried[key])
        self.assertNotIn("fixture-owner", json.dumps(carried))
        self.assertEqual(canonical_sha256([carried]), receipt["project_rules_sha256"])
        self.check_packet(self.worker_context, "plan", [carried])
        command = ("new-intent", "--plan", out, "--actor", "coordinator", "--reason", "Next")
        preview = self.cli(*command, "--preview")
        self.assertFalse(preview["rules"]["approval_required"])
        self.assertEqual([{"id": rules.RUNNER_RULE, "revision": 1}], preview["rules"]["carried"])
        self.cli(*command, "--apply", "--approved-by", "owner", "--approval-reference", "lifecycle",
                 "--approved-new-intent-sha256", preview["new_intent_sha256"])
        packet = self.cli("take", "--node", self.nid, "--actor", "worker")["packet"]
        return [carried], packet

    def check_packet(self, context, role, expected):
        self.assertEqual(role, context["role"])
        self.assertEqual(expected, context["project_rules"])
        self.assertNotIn("RULE-LOCAL", json.dumps(context))
        jsonschema.validate(context, load_json(rules.PLUGIN / "schemas/stage-context.schema.json"))

    def routed_work(self, host):
        expected, packet = self.start(host)
        node = self.nid
        context = ("models", "context", "--host", host, "--operation", "work", "--node", node)
        for profile in ("minimal", "task"):
            draft = self.cli(*context, "--context-profile", profile)
            self.assertTrue(draft["rules_withheld"])
            self.assertNotIn(rules.RUNNER_RULE, json.dumps(draft))
            self.assertNotIn(rules.STATEMENT, json.dumps(draft))
            jsonschema.validate(draft, load_json(rules.PLUGIN / "schemas/draft-context.schema.json"))
        with self.assertRaisesRegex(PyramidError, "requires at least"):
            self.cli(*context, "--context-bytes", "10")
        self.worker({"continuation_notes": ["Check executor identity."]}, "advise", node, host=host)
        self.check_packet(self.worker_context, "advise", expected)
        result = rules.RuleFixture.work_result(self, packet, node)
        out, _ = self.worker(result, "work", node, host=host)
        self.check_packet(self.worker_context, "execute", expected)
        evidence = rules.RuleFixture.review_result(self, node)
        automatic = []

        def check(selected, prompt, cwd):
            automatic.append(json.loads(prompt.split("\nStage context:\n")[-1]))
            return json.dumps(evidence), {"requested": "c", "effective": "c", "turn": "t", "session": "s"}

        with patch.object(routing.runner, "run_worker", side_effect=check):
            self.cli("update", "--node", node, "--actor", "worker", "--status", "implemented", "--result", out)
        self.assertEqual(1, len(automatic))
        self.check_packet(automatic[0], "check", expected)
        out, _ = self.worker(evidence, "audit", node, host=host)
        self.check_packet(self.worker_context, "check", expected)
        self.assertEqual(4, self.count)
        guard = self.cli("inspect", "--audit-readiness", node)["audit_guard"]
        self.assertEqual(guard, self.worker_context["guard"])
        self.assertEqual(guard, automatic[0]["guard"])
        audited = self.cli("audit", "--node", node, "--actor", "checker", "--result", "pass",
                           "--evidence", out, "--expected-guard", guard)
        self.assertEqual("pass", audited["status"])
        self.assertEqual("advisory", audited["event"]["payload"]["rule_decisions"][0]["status"])

    def test_planner_cannot_publish_after_its_source_changes(self):
        self.start("codex")
        with self.assertRaisesRegex(PyramidError, "rules changed"):
            self.worker(dict(self.plan, plan_id="PLAN-FINAL"), "plan",
                        changed=lambda: (self.root / rules.SOURCE).write_text("Different decision."))
        self.assertFalse((self.files / "output-2.json").exists())

    def test_codex(self):
        self.routed_work("codex")

    def test_claude(self):
        self.routed_work("claude")
