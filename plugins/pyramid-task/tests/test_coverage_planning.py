"""C02 line-gate planning, writer contract and lifecycle boundaries."""
from __future__ import annotations

import copy
import json
import os
import shutil
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import jsonschema
import test_model_routing
import test_verification

PLUGIN = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PLUGIN / "scripts"))
from pyramid_core import (PyramidError, close_project, create_project,
                          load_project, new_intent_project, replan_project, reset_project,
                          restore_project, take_task, update_task, validate_plan)
from pyramid_coverage_planning import planning_decision
from pyramid_queries import inspect_project
from pyramid_cold import offload
from pyramid_packing import pack
from pyramid_pack_io import package
from pyramid_storage_transaction import MARKER
from pyramid_files import load_json, write_json


ONE_LINE_COMMAND = [sys.executable, "-c", """
from pathlib import Path
import sys
Path(sys.argv[1]).write_text("SF:src/executor/entry.py\\nDA:1,1\\nend_of_record\\n")
Path(sys.argv[2]).write_text('<testsuite tests="1"><testcase name="fixture"/></testsuite>')
""".strip().replace("\n", "; "), "{report}", "{junit}"]


class CoveragePlanningTests(unittest.TestCase):
    def setUp(self):
        tmp = self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.files = Path(tmp.name).resolve()
        self.root = self.files / "project"
        self.root.mkdir()
        self.plan = load_json(PLUGIN / "assets/example-harness-plan.json")
        self.policy = {"scope": "project", "minimum": 90, "format": "lcov",
                       "include": ["src/**/*.py"], "exclude": ["src/generated/**"],
                       "command": ["check", "{report}", "{junit}"]}
        self.gated = dict(self.plan, schema_version=3, coverage_gate=self.policy)
        self.candidate = self.files / "candidate.json"
        self.decision = self.files / "decision.json"
        write_json(self.decision, {"coverage_gate": self.policy})
        write_json(self.candidate, self.gated)
        self.schema = jsonschema.Draft202012Validator(load_json(PLUGIN / "schemas/plan.schema.json"))

    def create(self, plan):
        write_json(self.candidate, plan)
        return create_project(self.root, self.candidate, "planner", mode="greenfield")

    def cli(self, *args, expected=0):
        result = subprocess.run(
            [sys.executable, str(PLUGIN / "scripts/pyramid.py"), *map(str, args),
             "--project", str(self.root), "--json"],
            env=dict(os.environ, HOME=str(self.files), PYRAMID_USAGE="off",
                     PYTHONDONTWRITEBYTECODE="1"),
            capture_output=True, text=True, timeout=30,
        )
        self.assertEqual(expected, result.returncode, result.stdout + result.stderr)
        return json.loads(result.stdout)

    def cli_create(self, plan):
        write_json(self.candidate, plan)
        self.cli("create", "--plan", self.candidate, "--actor", "planner", "--mode", "greenfield")

    def repository_floor(self, gate):
        write_json(self.root / ".pyramid-coverage.json", {"coverage_gate": gate})

    def snapshot(self):
        meta = self.root / ".pyramid"
        return {path.relative_to(meta): path.read_bytes()
                for path in meta.rglob("*") if path.is_file() and path.name != "lock"}

    def test_repository_policy_schema_matches_the_six_shared_plan_fields(self):
        document = load_json(PLUGIN / "schemas/coverage-policy.schema.json")
        jsonschema.Draft202012Validator.check_schema(document)
        actual = document["properties"]["coverage_gate"]
        options = self.schema.schema["properties"]["coverage_gate"]["oneOf"]
        expected = next(option for option in options if option.get("type") == "object")
        shared = {name: value for name, value in expected["properties"].items() if name != "base"}
        self.assertEqual(shared, actual["properties"])
        self.assertEqual(set(shared), set(actual["required"]))
        self.assertFalse(actual["additionalProperties"])

    def test_repository_plan_and_stage_context_have_distinct_base_requirements(self):
        policy_schema = jsonschema.Draft202012Validator(load_json(PLUGIN / "schemas/coverage-policy.schema.json"))
        stage_schema = jsonschema.Draft202012Validator(load_json(PLUGIN / "schemas/stage-context.schema.json"))
        model_policy = self.files / "models.json"
        write_json(model_policy, {"host": "codex", "roles": dict(zip(test_model_routing.ROLES, "abcd"))})
        command = ("models", "context", "--host", "codex", "--operation", "plan", "--policy", model_policy,
                   "--coverage-gate", self.decision)
        stage = self.cli(*command)
        stage_schema.validate(stage)
        self.git("init", "-q")
        self.git("commit", "-q", "--allow-empty", "-m", "base")
        base = self.git("rev-parse", "HEAD")
        rule_file = self.root / ".pyramid-coverage.json"
        for scope in ("project", "changed"):
            for with_base in (False, True):
                with self.subTest(scope=scope, with_base=with_base):
                    rule_file.unlink(missing_ok=True)
                    gate = dict(self.policy, scope=scope)
                    if with_base:
                        gate["base"] = base
                    fragment = {"coverage_gate": gate}
                    proposed = dict(self.gated, **fragment)
                    plan_valid = with_base == (scope == "changed")
                    self.assertEqual(plan_valid, self.schema.is_valid(proposed))
                    self.assertEqual(plan_valid, not validate_plan(proposed))
                    self.assertEqual(plan_valid, stage_schema.is_valid(dict(stage, **fragment)))
                    self.assertEqual(not with_base, policy_schema.is_valid(fragment))
                    write_json(self.decision, fragment)
                    actual = self.cli(*command, expected=0 if plan_valid else 2)
                    if plan_valid:
                        stage_schema.validate(actual)
                        self.assertEqual(gate, actual["coverage_gate"])

                    write_json(rule_file, fragment)
                    approved = dict(self.policy, scope=scope)
                    if scope == "changed":
                        approved["base"] = base
                    write_json(self.decision, {"coverage_gate": approved})
                    result = self.cli(*command, expected=2 if with_base else 0)
                    if with_base:
                        self.assertIn("base", result["error"])
                    else:
                        stage_schema.validate(result)
                        self.assertEqual(approved, result["coverage_gate"])
        self.assertFalse((self.root / ".pyramid/plan.json").exists())

    def test_malformed_repository_documents_are_rejected_by_schema_and_cli(self):
        validator = jsonschema.Draft202012Validator(load_json(PLUGIN / "schemas/coverage-policy.schema.json"))
        cases = {
            "additional top-level key": {"coverage_gate": self.policy, "unknown": True},
            "missing gate": {},
            "opt-out": {"coverage_gate": "off"},
            **{f"missing {field}": {"coverage_gate": {key: value for key, value in self.policy.items() if key != field}}
               for field in self.policy},
        }
        for name, rule in cases.items():
            with self.subTest(rule=name):
                self.assertFalse(validator.is_valid(rule))
                write_json(self.root / ".pyramid-coverage.json", rule)
                self.assertEqual({}, self.snapshot())
                result = self.cli("create", "--plan", self.candidate, "--actor", "planner",
                                  "--mode", "greenfield", expected=2)
                self.assertIn("repository coverage policy", result["error"].lower())
                self.assertEqual({}, self.snapshot())

    def test_policy_bounds_scopes_and_schema_contract(self):
        for minimum in (1, 100):
            proposal = dict(self.gated, coverage_gate=dict(self.policy, minimum=minimum))
            self.schema.validate(proposal)
            self.assertEqual([], validate_plan(proposal))
        for invalid in (0, 101, False, True, 0.1, "80", None):
            with self.subTest(minimum=invalid):
                proposal = dict(self.gated, coverage_gate=dict(self.policy, minimum=invalid))
                self.assertFalse(self.schema.is_valid(proposal))
                self.assertTrue(validate_plan(proposal))
        for proposal in (dict(self.gated, schema_version=2),
                         dict(self.plan, schema_version=3),
                         dict(self.gated, coverage_gate="off"),
                         dict(self.gated, coverage_gate=dict(self.policy, scope="changed")),
                         dict(self.gated, coverage_gate=dict(self.policy, base="e"*40))):
            self.assertFalse(self.schema.is_valid(proposal))
            self.assertTrue(validate_plan(proposal))
        for patch_gate in ({"include": []}, {"include": [None]}, {"include": ["../src/*"]},
                           {"include": ["/root"]}, {"include": [".git/**"]},
                           {"exclude": ["src/**/*.py"]}, {"exclude": ["**"]},
                           {"exclude": ["src/**"]}, {"command": "check"},
                           {"command": ["check", "{report}{report}", "{junit}"]},
                           {"format": "unknown"}, {"unexpected": True}):
            with self.subTest(invalid=patch_gate):
                self.assertTrue(validate_plan(dict(self.gated, coverage_gate={**self.policy, **patch_gate})))
        no_proof = copy.deepcopy(self.gated)
        del no_proof["nodes"][0]["required_evidence"][0]["verification"]
        self.assertFalse(self.schema.is_valid(no_proof))
        self.assertTrue(validate_plan(no_proof))

    def test_opt_out_is_preserved_in_a_compatible_v3_project(self):
        off = dict(self.plan, coverage_gate="off")
        self.schema.validate(off)
        result = self.create(off)
        self.assertEqual(3, result["project_format_version"])
        self.assertNotIn("warnings", result)
        write_json(self.candidate, self.plan)
        replan_project(self.root, self.candidate, "planner", "refine", True)
        self.assertEqual("off", load_project(self.root)[1]["coverage_gate"])

    def test_repository_policy_rejects_decline_and_weakening_before_mutation(self):
        path = self.root / ".pyramid-coverage.json"
        path.symlink_to(self.decision)
        with self.assertRaisesRegex(PyramidError, "regular file"):
            self.create(self.gated)
        path.unlink()
        write_json(path, {"coverage_gate": self.policy})
        for gate in (None, "off", dict(self.policy, minimum=89), dict(self.policy, exclude=["src/extra.py"]),
                     dict(self.policy, command=["other", "{report}", "{junit}"])):
            with self.subTest(gate=gate), self.assertRaisesRegex(PyramidError, "repository minimum"):
                if gate is None:
                    self.create(self.plan)
                elif gate == "off":
                    self.create(dict(self.plan, coverage_gate=gate))
                else:
                    self.create(dict(self.gated, coverage_gate=gate))
        with self.assertRaisesRegex(PyramidError, "repository minimum"):
            planning_decision(self.root, "off")
        self.assertFalse((self.root / ".pyramid/plan.json").exists())
        self.create(dict(self.gated, coverage_gate=dict(self.policy, minimum=95)))
        head = self.root / ".pyramid/head.json"
        before = head.read_bytes()
        write_json(self.candidate, dict(self.plan, plan_id="PLAN-NEXT", coverage_gate="off"))
        with self.assertRaisesRegex(PyramidError, "repository minimum"):
            reset_project(self.root, self.candidate, "planner", "new plan")
        self.assertEqual(before, head.read_bytes())

    def git(self, *args):
        return subprocess.check_output(["git", "-C", self.root, "-c", "core.hooksPath=/dev/null",
            "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid", *args],
            env=dict(os.environ, GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1"),
            text=True).strip()

    def test_fixed_git_base_is_verified_and_preserved_through_restore(self):
        git = self.git
        git("init", "-q")
        git("commit", "-q", "--allow-empty", "-m", "base")
        commit = git("rev-parse", "HEAD")
        required = dict(self.policy, scope="changed")
        policy = dict(required, base=commit)
        for base in ("HEAD", "0"*len(commit), git("rev-parse", "HEAD^{tree}")):
            with self.subTest(base=base), self.assertRaisesRegex(PyramidError, "coverage_gate.base"):
                self.create(dict(self.gated, coverage_gate=dict(policy, base=base)))
        self.create(dict(self.gated, coverage_gate=policy))
        git("commit", "-q", "--allow-empty", "-m", "new head")
        write_json(self.candidate, dict(self.gated, coverage_gate=dict(policy, base=git("rev-parse", "HEAD"))))
        with self.assertRaisesRegex(PyramidError, "preserve the approved coverage"):
            replan_project(self.root, self.candidate, "planner", "weaker", True, True)
        write_json(self.candidate, dict(self.plan, schema_version=3))
        replan_project(self.root, self.candidate, "planner", "refine", True)
        write_json(self.candidate, dict(self.plan, plan_id="PLAN-OTHER"))
        archive = reset_project(self.root, self.candidate, "planner", "new plan")["previous_archive"]
        floor = self.root / ".pyramid-coverage.json"
        write_json(floor, {"coverage_gate": dict(required, minimum=95)})
        before = self.snapshot()
        restore = ("restore", "--archive", archive, "--actor", "planner", "--reason", "recover")
        blocked = self.cli(*restore, expected=2)
        self.assertIn("repository minimum", blocked["error"].lower())
        self.assertEqual(before, self.snapshot())
        self.assertNotIn("coverage_gate", load_json(self.root / ".pyramid/plan.json"))
        write_json(floor, {"coverage_gate": required})
        self.assertTrue(self.cli("validate")["valid"])
        self.cli(*restore)
        self.assertEqual(policy, load_project(self.root)[1]["coverage_gate"])

    def test_cli_replan_can_record_off_when_the_plan_omits_coverage(self):
        self.cli_create(self.plan)
        write_json(self.candidate, dict(self.plan, coverage_gate="off"))
        self.cli("replan", "--plan", self.candidate, "--actor", "planner",
                 "--reason", "record the approved opt-out", "--apply")
        approved = load_json(self.root / ".pyramid/plan.json")
        self.assertEqual(2, approved["schema_version"])
        self.assertEqual("off", approved["coverage_gate"])

    def test_cli_changed_repository_policy_allows_two_intent_baselines(self):
        self.git("init", "-q")
        self.git("commit", "-q", "--allow-empty", "-m", "first baseline")
        first_base = self.git("rev-parse", "HEAD")
        required = dict(self.policy, scope="changed")
        self.repository_floor(required)
        first_gate = dict(required, base=first_base)
        self.cli_create(dict(self.gated, coverage_gate=first_gate))
        self.assertEqual(first_gate, load_json(self.root / ".pyramid/plan.json")["coverage_gate"])

        self.git("commit", "-q", "--allow-empty", "-m", "second baseline")
        second_base = self.git("rev-parse", "HEAD")
        self.assertNotEqual(first_base, second_base)
        second_gate = dict(required, base=second_base)
        write_json(self.candidate, dict(self.gated, plan_id="PLAN-NEXT", coverage_gate=second_gate))
        reset = self.cli("reset", "--plan", self.candidate, "--actor", "planner", "--reason", "next intent")
        self.assertEqual(second_gate, load_json(self.root / ".pyramid/plan.json")["coverage_gate"])
        self.assertEqual({"coverage_gate": required}, load_json(self.root / ".pyramid-coverage.json"))
        self.cli("restore", "--archive", reset["previous_archive"], "--actor", "planner",
                 "--reason", "restore first intent")
        self.assertEqual(first_gate, load_json(self.root / ".pyramid/plan.json")["coverage_gate"])

    def test_cli_changed_repository_policy_rejects_a_base_in_the_policy_file(self):
        self.git("init", "-q")
        self.git("commit", "-q", "--allow-empty", "-m", "baseline")
        gate = dict(self.policy, scope="changed", base=self.git("rev-parse", "HEAD"))
        self.repository_floor(gate)
        write_json(self.candidate, dict(self.gated, coverage_gate=gate))
        result = self.cli("create", "--plan", self.candidate, "--actor", "planner",
                          "--mode", "greenfield", expected=2)
        self.assertIn("base", result["error"])
        self.assertFalse((self.root / ".pyramid/plan.json").exists())

    def test_cli_repository_policy_added_or_raised_blocks_readiness_audit_and_close(self):
        gate = "GATE-290"
        prepared = load_json(PLUGIN / "schemas/audit-preparation.schema.json")
        views = [
            (("--status",), load_json(PLUGIN / "schemas/status.schema.json")),
            (("--status", gate), load_json(PLUGIN / "schemas/node-status.schema.json")),
            (("--summary",), None),
            (("--audit-readiness", gate), prepared["properties"]["readiness"]),
            (("--audit-readiness", gate, "--readiness-summary"),
             load_json(PLUGIN / "schemas/proof-inspection.schema.json")),
            (("--audit-readiness", gate, "--with-harness"), prepared),
        ]
        for name, plan, minimum in (("added", self.plan, 90), ("raised", self.gated, 95)):
            self.root = self.files / name
            self.root.mkdir()
            if name == "raised":
                self.repository_floor(self.policy)
            harness = self.harness(plan)
            self.cli_create(plan)
            for nid in ("RESEARCH-101", "CONTRACT-102", "TASK-201"):
                harness.implement(nid)
            self.cli("take", "--node", gate, "--actor", "worker")
            proof = self.cli("inspect", "--harness", gate)["reusable_proofs"][0]
            result = harness.write("result.json", harness.result(gate, proof))
            self.cli("update", "--node", gate, "--actor", "worker", "--status", "implemented",
                     "--result", result)
            audit = harness.write("audit.json", {
                "schema": "audit-result-v1", "target": gate, "result": "pass",
                "affected_claims": [gate], "recommended_action": "advance",
            })
            self.repository_floor(dict(self.policy, minimum=minimum))
            before = self.snapshot()
            for options, schema in views:
                with self.subTest(policy=name, inspection=options):
                    inspected = self.cli("inspect", *options)
                    if schema is not None:
                        jsonschema.Draft202012Validator(schema).validate(inspected)
                    self.assertIn("repository minimum", json.dumps(inspected).lower())
                    self.assertEqual(before, self.snapshot())
            with self.subTest(policy=name, operation="close"):
                result = self.cli("close", "--actor", "owner", expected=2)
                self.assertIn("repository minimum", result["error"].lower())
                self.assertEqual(before, self.snapshot())
            with self.subTest(policy=name, operation="audit"):
                result = self.cli("audit", "--node", gate, "--actor", "reviewer", "--result", "pass",
                                  "--evidence", audit, expected=2)
                self.assertIn("repository minimum", result["error"].lower())
                self.assertEqual(before, self.snapshot())

    def test_cli_added_repository_policy_refuses_closure_after_the_final_audit(self):
        harness = self.harness(self.plan)
        self.cli_create(self.plan)
        harness.complete()
        self.repository_floor(self.policy)
        before = self.snapshot()
        result = self.cli("close", "--actor", "owner", expected=2)
        self.assertIn("repository minimum", result["error"].lower())
        self.assertEqual(before, self.snapshot())

    def test_cli_repository_policy_refuses_task_pass_and_allows_failure(self):
        task = "RESEARCH-101"
        harness = self.harness(self.plan)
        self.cli_create(self.plan)
        self.cli("take", "--node", task, "--actor", "worker")
        proof = harness.write("result.json", harness.result(task))
        self.cli("update", "--node", task, "--actor", "worker", "--status", "implemented",
                 "--result", proof)
        self.repository_floor(self.policy)
        command = ("audit", "--node", task, "--actor", "reviewer", "--evidence", self.decision)
        write_json(self.decision, {
            "schema": "audit-result-v1", "target": task, "result": "pass",
            "affected_claims": [task], "recommended_action": "advance",
        })
        before = self.snapshot()
        blocked = self.cli(*command, "--result", "pass", expected=2)
        self.assertIn("repository minimum", blocked["error"].lower())
        self.assertEqual(before, self.snapshot())

        write_json(self.decision, {
            "schema": "audit-result-v1", "target": task, "result": "fail",
            "checks": [{"id": "FIXTURE", "result": "failed", "evidence": ["synthetic failure"]}],
            "affected_claims": [task], "recommended_action": "repair",
        })
        result = self.cli(*command, "--result", "fail")
        self.assertEqual("audit.fail", result["event"]["type"])

    def test_cli_replan_can_add_or_raise_a_gate_to_meet_the_repository_floor(self):
        for name, plan, minimum in (("added", self.plan, 90), ("raised", self.gated, 95)):
            with self.subTest(policy=name):
                self.root = self.files / name
                self.root.mkdir()
                if name == "raised":
                    self.repository_floor(self.policy)
                self.cli_create(plan)
                self.cli("take", "--node", "RESEARCH-101", "--actor", "worker")
                _, _, original = load_project(self.root)
                required = dict(self.policy, minimum=minimum)
                self.repository_floor(required)
                before = self.snapshot()
                replan = ("replan", "--plan", self.candidate, "--actor", "planner",
                          "--reason", "adopt the approved repository floor")
                unchanged = self.cli(*replan, "--apply", expected=2)
                self.assertIn("repository minimum", unchanged["error"].lower())
                self.assertEqual(before, self.snapshot())
                write_json(self.candidate, dict(self.gated, coverage_gate=required))
                self.cli(*replan, "--preview")
                self.assertEqual(before, self.snapshot())
                self.cli(*replan, "--apply")
                applied = load_json(self.root / ".pyramid/plan.json")
                self.assertEqual(3, applied["schema_version"])
                self.assertEqual(required, applied["coverage_gate"])
                _, _, state = load_project(self.root)
                task = "RESEARCH-101"
                for field in ("owner", "execution", "lease_expires_at"):
                    self.assertEqual(original["nodes"][task][field], state["nodes"][task][field])

    def test_cli_replan_reopens_only_prior_audits_affected_by_a_changed_gate(self):
        self.policy["command"] = ONE_LINE_COMMAND
        reopened = {"GATE-290": "pending", "INTENT-001": "unverified", "OUTCOME-010": "unverified"}
        for name, plan, minimum in (("added", self.plan, 90), ("raised", self.gated, 95)):
            with self.subTest(policy=name):
                self.root = self.files / name
                self.root.mkdir()
                if name == "raised":
                    self.repository_floor(self.policy)
                harness = self.harness(plan)
                self.cli_create(plan)
                if name == "raised":
                    self.cli("coverage", "--collect", "--actor", "collector")
                harness.complete()
                _, _, approved = load_project(self.root)
                before = self.snapshot()
                replan = ("replan", "--plan", self.candidate, "--actor", "planner",
                          "--reason", "apply the approved coverage decision")
                self.assertEqual([], self.cli(*replan, "--preview")["invalidated_claims"])
                self.assertEqual(before, self.snapshot())
                control = self.cli(*replan, "--apply")
                self.assertEqual([], control["event"]["payload"]["invalidated_claims"])
                _, _, after_control = load_project(self.root)
                for item in after_control["nodes"].values():
                    self.assertEqual("passed", item["verification"])

                required = dict(self.policy, minimum=minimum)
                self.repository_floor(required)
                write_json(self.candidate, dict(self.gated, coverage_gate=required))
                before = self.snapshot()
                preview = self.cli(*replan, "--preview")
                self.assertEqual(sorted(reopened), preview["invalidated_claims"])
                self.assertEqual(before, self.snapshot())
                applied = self.cli(*replan, "--apply")
                self.assertEqual(sorted(reopened), applied["event"]["payload"]["invalidated_claims"])
                _, _, state = load_project(self.root)
                for nid, old in approved["nodes"].items():
                    new = state["nodes"][nid]
                    self.assertEqual(reopened.get(nid, "passed"), new["verification"], nid)
                    self.assertEqual(old["execution"], new["execution"], nid)
                    self.assertEqual(old["last_result"], new["last_result"], nid)
                before_close = self.snapshot()
                closed = self.cli("close", "--actor", "owner", expected=2)
                self.assertIn("Final intent INTENT-001 has not passed its audit", closed["error"])
                self.assertEqual(before_close, self.snapshot())

    def test_replan_cannot_remove_or_weaken_the_gate(self):
        self.create(self.gated)
        head = self.root / ".pyramid/head.json"
        before = head.read_bytes()
        for proposal in (self.plan, dict(self.plan, coverage_gate="off"),
                         dict(self.gated, coverage_gate=dict(self.policy, minimum=85)),
                         dict(self.gated, coverage_gate=dict(self.policy, minimum=95, exclude=["src/extra.py"])),
                         dict(self.gated, coverage_gate=dict(self.policy, minimum=95, include=["src/**"])),
                         dict(self.gated, coverage_gate=dict(self.policy, minimum=95, format="coverage-json")),
                         dict(self.gated, coverage_gate=dict(self.policy, minimum=95,
                                                             command=["other", "{report}", "{junit}"]))):
            write_json(self.candidate, proposal)
            with self.assertRaisesRegex(PyramidError, "preserve the approved coverage"):
                replan_project(self.root, self.candidate, "planner", "revise", True, True)
            self.assertEqual(before, head.read_bytes())

    def harness(self, plan):
        harness = test_verification.HarnessTests()
        harness.root = self.root
        harness.temp = self.tmp
        harness.plan = plan
        for name in ("src/operation-plan/schema.json", "src/contracts/rules.txt",
                     "src/executor/entry.py", "tests/contracts/example.txt", "proof-output/check.txt"):
            path = self.root / name
            path.parent.mkdir(exist_ok=True, parents=True)
            path.write_text("Synthetic evidence\n", encoding="utf-8")
        harness.artifact = self.root / 'proof-output/check.txt'
        return harness

    def cold_archive(self, plan):
        harness = self.harness(plan)
        self.create(plan)
        if isinstance(plan.get("coverage_gate"), dict):
            self.cli("coverage", "--collect", "--actor", "collector")
        harness.complete()
        close_project(self.root, "owner")
        write_json(self.candidate, dict(self.plan, plan_id="PLAN-SECOND"))
        archive = reset_project(self.root, self.candidate, "owner", "next")["previous_archive"]
        # The most recent completed archive is reserved for rollback.
        harness.complete()
        close_project(self.root, "owner")
        write_json(self.candidate, dict(self.plan, plan_id="PLAN-THIRD"))
        reset_project(self.root, self.candidate, "owner", "next")
        # Storage checks external references, including harness run IDs, as files.
        for name in (self.root / ".pyramid/archives").iterdir():
            for item in load_project(name)[2]["nodes"].values():
                for proof in item["last_audit"]["proofs"]:
                    write_json(self.root / proof["run"]["id"], proof["run"])
        pack(self.root, archive)
        backup = shutil.copytree(package(self.root, archive), self.files / "backup")
        preview = offload(self.root, archive, backup)
        offload(self.root, archive, backup, apply=True, expected=preview["expected"], exclusive=True)
        self.assertFalse((self.root / ".pyramid/archives" / archive).exists())
        return archive

    def test_cold_restore_enforces_the_current_repository_floor(self):
        archive = self.cold_archive(dict(self.plan, coverage_gate="off"))
        write_json(self.root / ".pyramid-coverage.json", {"coverage_gate": self.policy})
        head = self.root / ".pyramid/head.json"
        before = head.read_bytes()
        with self.assertRaisesRegex(PyramidError, "repository minimum"):
            restore_project(self.root, archive, "owner", "recover")
        self.assertEqual(before, head.read_bytes())
        self.assertEqual("PLAN-THIRD", load_project(self.root)[1]["plan_id"])
        self.assertFalse((self.root / MARKER).exists())

    def test_cold_restore_resolves_changed_baseline_in_the_actual_worktree(self):
        self.policy["command"] = ONE_LINE_COMMAND
        self.git("init", "-q")
        (self.root / ".gitignore").write_text(".pyramid/local-v1/\n", encoding="utf-8")
        self.git("commit", "-q", "--allow-empty", "-m", "base")
        policy = dict(self.policy, scope="changed", base=self.git("rev-parse", "HEAD"))
        archive = self.cold_archive(dict(self.gated, coverage_gate=policy))
        self.git("commit", "-q", "--allow-empty", "-m", "later")
        result = restore_project(self.root, archive, "owner", "recover")
        self.assertEqual(archive, result["restored_from"])
        self.assertEqual(policy, load_project(self.root)[1]["coverage_gate"])
        self.assertFalse((self.root / MARKER).exists())

    def test_read_only_status_warns_and_only_verified_work_can_advance(self):
        harness = self.harness(self.gated)
        preview = new_intent_project(self.root, self.candidate, "planner", "new plan", mode="greenfield")
        self.assertIn("coverage --collect", " ".join(preview["warnings"]))
        self.assertIn("warnings", self.create(self.gated))
        for nid in ("RESEARCH-101", "CONTRACT-102", "TASK-201"):
            harness.implement(nid)
        gate = "GATE-290"
        take_task(self.root, "worker", nid=gate)
        proof = inspect_project(self.root, harness=gate)["reusable_proofs"][0]
        result = harness.write("result.json", harness.result(gate, proof))
        update_task(self.root, gate, "worker", "implemented", result_path=result)
        head = self.root / ".pyramid/head.json"
        before = head.read_bytes()
        with patch("subprocess.run", side_effect=AssertionError("unexpected command")):
            status = inspect_project(self.root, status_view=True)
        self.assertEqual("candidate-bound", status["verification_mode"])
        self.assertFalse(status["focus"]["ready"])
        self.assertIn("Code coverage", " ".join(status["focus"]["blockers"]))
        with self.assertRaisesRegex(PyramidError, "Code coverage"):
            harness.audit(gate)
        with self.assertRaisesRegex(PyramidError, "Code coverage"):
            close_project(self.root, "coordinator")
        self.assertEqual(before, head.read_bytes())

    def test_routed_plan_authority_stays_with_the_coordinator(self):
        routing = test_model_routing.RoutingTests()
        routing.setUp()
        self.addCleanup(routing.doCleanups)
        output = routing.files / "candidate.json"

        def run(proposal, setting):
            def model(selected, prompt, cwd):
                context = json.loads(prompt.split("\nStage context:\n")[-1])
                jsonschema.validate(context, load_json(PLUGIN / "schemas/stage-context.schema.json"))
                expected = self.policy if setting == self.decision else "off"
                self.assertEqual(expected, context["coverage_gate"])
                return json.dumps(proposal), dict(session="one", turn="1", requested=selected["model"],
                                                  effective=selected["model"])
            with patch("pyramid_cli_models.run_worker", side_effect=model):
                return routing.cli("models", "run", "--host", "codex", "--operation", "plan",
                                   "--policy", routing.policy_file, "--coverage-gate", setting,
                                   "--input", routing.input, "--output", output)

        with self.assertRaisesRegex(PyramidError, "approved coverage"):
            run(dict(self.gated, coverage_gate=dict(self.policy, minimum=60)), self.decision)
        with self.assertRaisesRegex(PyramidError, "approved coverage"):
            run(self.gated, "off")
        self.assertFalse(output.exists())
        self.assertIn("warnings", run(self.plan, self.decision))
        self.assertEqual(3, load_json(output)["schema_version"])
        self.assertEqual(self.policy, load_json(output)["coverage_gate"])
        routing.cli("create", "--plan", output, "--actor", "planner", "--mode", "greenfield")
        self.assertEqual(self.policy, routing.context("replan")["coverage_gate"])
        audit = routing.context("audit", "GATE-290")
        self.assertNotIn("coverage_gate", audit)
        self.assertTrue(any("Code coverage" in error for error in audit["audit_blockers"]))
        with self.assertRaisesRegex(PyramidError, "Only initial planning"):
            routing.context("replan", None, "--coverage-gate", "off")
        self.root = routing.root
        self.repository_floor(dict(self.policy, minimum=95))
        before = self.snapshot()
        audit = self.cli("models", "context", "--host", "codex", "--operation", "audit", "--node", "GATE-290")
        jsonschema.Draft202012Validator(load_json(PLUGIN / "schemas/stage-context.schema.json")).validate(audit)
        self.assertTrue(any("repository minimum" in error for error in audit["audit_blockers"]))
        self.assertEqual(before, self.snapshot())
