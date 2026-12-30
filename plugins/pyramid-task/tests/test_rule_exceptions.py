"""Real CLI decision boundaries with synthetic owner attestations."""
from datetime import datetime, timedelta, timezone
import json
import shutil
import sys
from unittest.mock import patch

from jsonschema import Draft202012Validator
from referencing import Registry, Resource

import test_principle_authority as fixtures

sys.path.insert(0, str(fixtures.RUNTIME.parent))
from pyramid_rule_exceptions import applicable
from pyramid_errors import PyramidError
from pyramid_rule_exceptions import run as change_exception
from pyramid_rule_scope import applicable_rules
from pyramid_state import validate_state
from pyramid_storage import load_project

RULE = fixtures.RUNNER_RULE
NODE = "RESEARCH-101"
OWNER = "fixture-owner"


class RuleExceptions(fixtures.RuleFixture):
    def setUp(self):
        super().setUp()
        self.create_legacy()
        self.document()
        self.source = self.project / "src" / "runner" / "main.py"
        self.source.parent.mkdir(parents=True)
        self.source.write_text("version = 1\n")
        self.scope = {"level": "component", "components": [NODE], "paths": ["src/runner/**"]}
        rule = self.proposal(allow_exception=True, scope=self.scope)
        self.approve_replan(self.plan_with("approve.json", rule))
        self.until = (datetime.now(timezone.utc) + timedelta(hours=1)).replace(microsecond=0)
        schemas = [json.loads(f.read_bytes()) for f in (fixtures.PLUGIN / "schemas").glob("*.json")]
        self.registry = Registry().with_resources(
            (s["$id"], Resource.from_contents(s)) for s in schemas if "$id" in s)
        self.schemas = {s["$id"].split("/")[-1]: s for s in schemas if "$id" in s}

    def validate(self, name, data):
        Draft202012Validator(self.schemas[name + ".schema.json"], registry=self.registry,
                             format_checker=Draft202012Validator.FORMAT_CHECKER).validate(data)

    def decision(self, *, preview=None, actor="coordinator", owner=OWNER, node=NODE, rev=1,
                 until=None, revoke=None, ref="owner-review-14", reason="One isolated rehearsal", error=None):
        args = ["rule-exception", "--rule", RULE, "--revision", rev, "--node", node,
                "--reason", reason, "--actor", actor]
        args += ["--revoke", revoke] if revoke else ["--until", until or self.until.strftime("%Y-%m-%dT%H:%M:%SZ")]
        args += (["--preview"] if preview is None else
                 ["--apply", "--expected-preview", preview, "--approved-by", owner, "--approval-reference", ref])
        before = self.canonical()
        result = self.cli(*args, expected=2 if error else 0)
        if not preview or error:
            self.assertEqual(before, self.canonical())
        if error:
            self.assertIn(error, result["error"])
            return
        self.validate("rule-exception", result)
        self.validate("state", json.loads((self.metadata / "state.json").read_bytes()))
        return result

    def live(self, *, now=None, root=None):
        root = root or self.project
        _, plan, state = load_project(root)
        rid, rule, fingerprint, _ = applicable_rules(root, plan, state, NODE)[0]
        self.assertEqual(RULE, rid)
        return applicable(root, plan, state, rule, NODE, fingerprint, now=now)

    def test_expiry_revocation_and_candidate_binding(self):
        preview = self.decision()["preview_sha256"]
        issued = self.decision(preview=preview)["event"]
        self.assertEqual("rule.exception-granted", issued["type"])
        grant = issued["after"]
        self.assertEqual(grant["id"], self.live()["id"])
        self.assertIsNotNone(self.live(now=self.until - timedelta(seconds=1)))
        self.assertIsNone(self.live(now=self.until))
        self.assertIsNone(self.live(root=shutil.copytree(self.project, self.box / "copy")))
        (self.project / "docs" / "notes.md").write_text("unrelated")
        self.assertEqual(grant["id"], self.live()["id"])
        self.source.write_text("version = 2\n")
        self.assertIsNone(self.live())
        self.decision(revoke="f" * 64, error="No matching")
        revocation = self.decision(revoke=grant["id"])["preview_sha256"]
        revoked = self.decision(revoke=grant["id"], preview=revocation)["event"]
        self.assertEqual("rule.exception-revoked", revoked["type"])
        self.assertEqual(grant, revoked["before"])
        self.assertIsNone(revoked["after"])
        self.source.write_text("version = 1\n")
        self.assertIsNone(self.live())
        self.decision(preview=preview, error="exact current")

    def test_component_only_waiver_is_bound_to_the_claimed_candidate(self):
        # This node declares a directory in required_context, without a path
        # selector on the rule or a probe of its own.
        scope = {"level": "component", "components": [NODE], "paths": []}
        revision = self.proposal(action="revise", base_revision=1, scope=scope, allow_exception=True)
        self.approve_replan(self.plan_with("component.json", revision))
        candidate = self.project / "src/operation-plan/contract.json"
        candidate.parent.mkdir()
        candidate.write_text("{}")
        preview = self.decision(rev=2)["preview_sha256"]
        self.decision(preview=preview, rev=2)
        self.assertIsNotNone(self.live())
        before = self.canonical()
        (self.project / "docs" / "notes.md").write_text("outside the candidate")
        self.assertIsNotNone(self.live())
        candidate.write_text('{"changed": true}')
        self.assertIsNone(self.live())
        view = self.cli("inspect", "--rules", NODE)["applicability"]["current"]
        self.assertEqual("proof_gap", view[0]["status"])
        self.assertEqual(before, self.canonical())

    def test_rejections_preserve_every_committed_byte(self):
        self.decision(node="CONTRACT-102", error="does not apply")
        self.decision(rev=2, error="does not apply")
        self.decision(actor=OWNER, error="cannot approve")
        self.decision(until="2000-01-01T00:00:00Z", error="future UTC")
        preview = self.decision()["preview_sha256"]
        for owner in ("monitor", "worker", "model", "coordinator"):
            self.decision(preview=preview, owner=owner, error="approving owner")
        for ref in ("report.json", ".pyramid/events/authority", "monitor", NODE):
            self.decision(preview=preview, ref=ref, error="owner decision reference")
        self.decision(preview=preview, reason="changed", error="exact current")
        self.source.write_text("version = 2")
        self.decision(preview=preview, error="exact current")
        self.document(text="A different decision")
        self.decision(error="Reconcile")

    def test_rule_revision_and_restore_never_revive_a_grant(self):
        self.decision(preview=self.decision()["preview_sha256"])
        _, plan, state = load_project(self.project)
        state["nodes"][NODE]["rule_exceptions"][RULE]["reason"] = "modified"
        self.assertIn("invalid exception", str(validate_state(plan, state)))
        archive = self.cli("archive", "--actor", OWNER, "--reason", "keep decision history")["archive_id"]
        self.start_intent(self.plan_with("later.json", plan_id="PLAN-SECOND"))
        self.assertIsNone(self.live())
        self.cli("restore", "--archive", archive, "--actor", "owner", "--reason", "restore test")
        self.assertIsNone(self.live())
        self.decision(preview=self.decision()["preview_sha256"])
        restricted = self.proposal(action="revise", base_revision=1, allow_exception=False, scope=self.scope)
        self.approve_replan(self.plan_with("revision.json", restricted))
        self.assertIsNone(self.live())
        self.decision(rev=2, error="does not authorize")

    def test_expired_preview_and_interrupted_grant_do_not_change_authority(self):
        from argparse import Namespace
        import pyramid_storage
        preview = self.decision()["preview_sha256"]
        args = Namespace(project=self.project, actor="coordinator", node=NODE, rule=RULE,
                         revision=1, reason="One isolated rehearsal", approved_by=OWNER,
                         until=self.until.strftime("%Y-%m-%dT%H:%M:%SZ"), revoke=None,
                         apply=True, approval_reference="owner-review-14", expected_preview=preview)
        before = self.canonical()
        with patch("pyramid_rule_exceptions.utc_now", return_value=args.until):
            with self.assertRaisesRegex(PyramidError, "future UTC"):
                change_exception(args)
        self.assertEqual(before, self.canonical())
        real = pyramid_storage.commit_event

        def interrupt(*args, **kwargs):
            def write(path, value):
                if path == self.metadata / "state.json":
                    raise OSError("interrupted grant")
                pyramid_storage.write_json(path, value)
            return real(*args, writer=write, **kwargs)

        with patch("pyramid_rule_exceptions.commit_event", interrupt), self.assertRaisesRegex(OSError, "interrupted grant"):
            change_exception(args)
        self.assertEqual(before, self.canonical())
        self.assertIsNone(self.live())

    def test_worker_and_reviewer_cannot_supply_runtime_decisions(self):
        claim = self.cli("take", "--node", NODE, "--actor", "worker")["packet"]
        update = ("update", "--node", NODE, "--actor", "worker")
        work = self.work_result(claim, NODE)
        forged = {"rule_exceptions": {RULE: {"approved_by": OWNER, "reason": "self-approved"}}}
        for status in ("implemented", "blocked"):
            before = self.canonical()
            out = self.cli(*update, "--status", status, "--reason", "fixture",
                           "--result", self.artifact("fake-work.json", dict(work, **forged)), expected=2)
            self.assertIn("runtime", out["error"])
            self.assertEqual(before, self.canonical())
        self.cli(*update, "--status", "implemented", "--result", self.artifact("work.json", work))
        self.decision(preview=self.decision()["preview_sha256"])
        audit = self.review_result(NODE)
        before = self.canonical()
        for field in ("rule_exception", "rule_exceptions", "rule_decisions"):
            result = self.artifact("fake-audit.json", {**audit, field: forged})
            out = self.cli("audit", "--node", NODE, "--actor", "reviewer", "--result", "pass",
                           "--evidence", result, expected=2)
            self.assertIn("runtime", out["error"])
            self.assertEqual(before, self.canonical())
