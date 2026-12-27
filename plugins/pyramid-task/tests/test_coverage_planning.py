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
                           {"exclude": ["src/**/*.py"]}, {"command": "check"},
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
        for gate in (None, "off", dict(self.policy, minimum=89), dict(self.policy, exclude=["src/**"]),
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
        policy = dict(self.policy, scope="changed", base=commit)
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
        write_json(floor, {"coverage_gate": dict(policy, minimum=95)})
        head = self.root / ".pyramid/head.json"
        before = head.read_bytes()
        with self.assertRaisesRegex(PyramidError, "repository minimum"):
            restore_project(self.root, archive, "planner", "recover")
        self.assertEqual(before, head.read_bytes())
        write_json(floor, {"coverage_gate": policy})
        restore_project(self.root, archive, "planner", "recover")
        self.assertEqual(policy, load_project(self.root)[1]["coverage_gate"])

    def test_replan_cannot_remove_or_weaken_the_gate(self):
        self.create(self.gated)
        head = self.root / ".pyramid/head.json"
        before = head.read_bytes()
        for proposal in (self.plan, dict(self.plan, coverage_gate="off"),
                         dict(self.gated, coverage_gate=dict(self.policy, minimum=85)),
                         dict(self.gated, coverage_gate=dict(self.policy, exclude=["src/extra.py"]))):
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
        # Model a prior coverage-verifying runtime only while completing the fixture.
        # Exercise actual archive, packing, offload and restore without mocks.
        with patch("pyramid_results.coverage_blockers", new=lambda *_: []), \
                patch("pyramid_state.coverage_blockers", new=lambda *_: []):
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
        self.assertIn("coverage-verifying runtime", " ".join(preview["warnings"]))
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
