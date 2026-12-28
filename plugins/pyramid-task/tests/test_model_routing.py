import copy
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
from contextlib import nullcontext

import jsonschema

PLUGIN = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PLUGIN / "scripts"))

import pyramid
import pyramid_cli_models as models
import pyramid_model_hosts as hosts
import pyramid_stage_runner as runner
from pyramid_errors import PyramidError
from pyramid_files import load_json, project_paths, write_json
from pyramid_graph import NODE_KINDS
from pyramid_model_policy import NODE_ROLE, ROLES, model_menu, policy_errors, route
from pyramid_model_receipts import receipt_path
from pyramid_state import canonical_sha256, validate_state
from pyramid_stage_context import encode_context, pack_context
from pyramid_topology import prepare_replan
from pyramid_validation import validate_plan


class RoutingTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.files = Path(tmp.name).resolve()
        private = patch.dict("os.environ", PYRAMID_INVENTORY_DIR=str(self.files / "inventory"))
        private.start()
        self.addCleanup(private.stop)
        self.root = self.files / "project"
        self.root.mkdir()
        self.paths = project_paths(self.root)
        self.policy = {"host": "codex", "roles": dict(zip(ROLES, ["a", "b", "c", "d"]))}
        self.plan = load_json(PLUGIN / "assets/example-plan.json")
        self.policy_file = self.files / "policy.json"
        self.input = self.files / "input"
        write_json(self.policy_file, self.policy)
        self.input.write_text("Perform the requested work.")
        self.count = 0

    def cli(self, *arguments):
        args = pyramid.build_parser().parse_args([*map(str, arguments), "--project", str(self.root)])
        return pyramid.run(args)[0]

    def worker(self, artifact, operation, node=None, *, changed=None, host="codex"):
        self.count += 1
        out = self.files / f"output-{self.count}.json"
        extra = ["--policy", self.policy_file] if operation == "plan" else []
        if node:
            extra += ["--node", node]

        def execute(selected, prompt, cwd):
            self.assertEqual(cwd, self.root)
            self.worker_context = json.loads(prompt.split("\nStage context:\n")[-1])
            if node:
                self.assertIn(node, prompt)
            if changed:
                changed()
            model = selected["model"]
            return json.dumps(artifact), {"session": "session", "turn": "turn", "requested": model,
                                          "effective": selected.get("resolved", model)}

        with patch.object(models, "run_worker", side_effect=execute):
            result = self.cli("models", "run", "--host", host, "--input", self.input, "--output", out,
                              "--operation", operation, *extra)
        return out, result["model_run"]

    def create(self):
        out, _ = self.worker(self.plan, "plan")
        return self.cli("create", "--plan", out, "--actor", "planner", "--mode", "greenfield")

    def context(self, operation, node=None, *extra):
        args = ["models", "context", "--host", "codex", "--operation", operation, *extra]
        if node:
            args += ["--node", node]
        return self.cli(*args)

    def test_stage_projection_is_scoped_and_delivered_verbatim(self):
        self.create()
        nid = "RESEARCH-101"
        self.assertIsNone(self.context("plan", None, "--policy", self.policy_file)["plan_id"])
        self.assertEqual(self.context("replan")["current_plan"], load_json(self.paths["plan"]))
        self.assertEqual(nid, self.context("expand", nid)["target_contract"]["id"])
        self.cli("take", "--node", nid, "--actor", "worker")
        expected = self.context("work", nid)
        self.assertEqual({nid}, set(expected["nodes"]))
        self.assertEqual(self.plan["intent"]["constraints"], expected["intent"]["constraints"])
        self.assertEqual(self.plan["decisions"][0]["choice"], expected["decisions"][0]["choice"])
        _, receipt = self.worker({"draft": "investigation"}, "work", nid)
        self.assertEqual(expected, self.worker_context)
        self.assertEqual(canonical_sha256(expected), receipt["stage_context_sha256"])
        schema = load_json(PLUGIN / "schemas/stage-context.schema.json")
        for context in (expected, self.context("audit", nid), self.context("replan"),
                        self.context("plan", None, "--policy", self.policy_file)):
            jsonschema.validate(context, schema)

    def test_helper_findings_follow_claim_but_expire_on_change(self):
        self.create()
        nid = "RESEARCH-101"
        note = {"continuation_notes": ["Open question: is the older schema still readable?"]}
        _, receipt = self.worker(note, "advise", nid)
        self.assertNotIn(note["continuation_notes"][0], encode_context(self.context("review", "CONTRACT-102")))
        self.cli("take", "--node", nid, "--actor", "worker")
        self.assertEqual(receipt["output_sha256"], self.context("work", nid)["worker_notes"][0]["output_sha256"])
        self.worker({"continuation_notes": ["New evidence: see compatibility case 3."]}, "advise", nid)
        self.assertEqual(1, len(self.context("work", nid)["worker_notes"]))
        self.worker({"continuation_notes": []}, "advise", nid)
        self.assertEqual([], self.context("work", nid)["worker_notes"])
        self.worker(note, "advise", nid)
        self.cli("update", "--node", nid, "--actor", "worker", "--status", "blocked", "--reason", "Inputs changed")
        current = self.context("review", nid)
        self.assertEqual([], current["worker_notes"])
        self.assertEqual("Inputs changed", current["nodes"][nid]["blocker"])
        self.assertEqual([], self.context("plan", None, "--policy", self.policy_file)["background"])

    def test_memory_budget_protects_contract_and_never_splits_evidence(self):
        raw = "候補" * 600
        entries = [("large", raw), ("small", {"path": "test.py"})]
        packet = pack_context({"required": "操作"}, entries, 450)
        self.assertNotIn("value", packet["background"][0])
        self.assertEqual(canonical_sha256(raw), packet["background"][0]["sha256"])
        self.assertEqual(entries[1][1], packet["background"][1]["value"])
        full = pack_context({"required": "操作"}, entries, 8192)
        exact_size = len(encode_context(full).encode())
        self.assertEqual(full, pack_context({"required": "操作"}, entries, exact_size))
        self.assertLessEqual(len(encode_context(pack_context({"required": "操作"}, entries, exact_size - 1)).encode()), exact_size - 1)
        self.create()
        with patch.object(models, "run_worker") as host, self.assertRaisesRegex(PyramidError, "requires at least"):
            self.cli("models", "run", "--host", "codex", "--operation", "replan",
                     "--input", self.input, "--output", self.files / "too-small", "--context-bytes", 10)
        host.assert_not_called()

    def test_new_same_scope_advice_invalidates_inflight_worker(self):
        self.create()
        nid = "RESEARCH-101"
        self.cli("take", "--node", nid, "--actor", "worker")
        def advise():
            self.worker({"continuation_notes": ["Use fixture A for the legacy format."]}, "advise", nid)
        previous_count = self.count
        with self.assertRaisesRegex(PyramidError, "Stage context changed"):
            self.worker({"draft": "earlier snapshot"}, "work", nid, changed=advise)
        self.assertFalse((self.files / f"output-{previous_count + 1}.json").exists())
        with self.assertRaisesRegex(PyramidError, "continuation_notes"):
            self.worker({"continuation_notes": ["x" * 401]}, "advise", nid)
        self.assertEqual(["Use fixture A for the legacy format."], self.context("work", nid)["worker_notes"][0]["notes"])

    def test_recovery_retries_with_one_bounded_verified_excerpt(self):
        self.create()
        nid = "RESEARCH-101"
        self.cli("take", "--node", nid, "--actor", "worker")
        draft = load_json(PLUGIN / "assets/example-handoff-draft.json")
        draft["progress"] = [f"Recorded case {i} " + "近" * 100 for i in range(88)]
        handoff = self.files / "handoff.json"
        write_json(handoff, draft)
        self.cli("pause", "--node", nid, "--actor", "worker", "--reason", "survey", "--handoff", handoff)
        self.cli("resume", "--node", nid, "--actor", "worker")
        budget = 16000
        base = self.context("work", nid, "--context-bytes", budget)
        entry = next(e for e in base["background"] if e["source"].endswith("#/progress"))
        self.assertNotIn("value", entry)
        request = {"status": "needs_context", **entry, "index": 61}
        observed = {"session": "first", "turn": "one", "requested": "d", "effective": "d"}
        output = self.files / "recovered.json"
        command = ["models", "run", "--host", "codex", "--operation", "work", "--node", nid,
                   "--context-bytes", budget, "--input", self.input, "--output", output]
        receipts = set((self.paths["meta"] / "model-runs").glob("*.json"))
        for bad in (dict(request, source="../../unlisted.json"), dict(request, sha256="0" * 64),
                    dict(request, index=-1), dict(request, index=True), dict(request, index=88),
                    dict(request, other="unbounded")):
            with patch.object(models, "run_worker", return_value=(json.dumps(bad), observed)) as host:
                with self.assertRaises(PyramidError):
                    self.cli(*command)
                host.assert_called_once()
            self.assertFalse(output.exists())
        new_session = dict(observed, session="second", turn="two")
        with patch.object(models, "run_worker", side_effect=[(json.dumps(request), observed),
                                                             (json.dumps(request), new_session)]):
            with self.assertRaisesRegex(PyramidError, "One context retry"):
                self.cli(*command)
        self.assertEqual(receipts, set((self.paths["meta"] / "model-runs").glob("*.json")))
        replies = [(json.dumps(request), observed), (json.dumps({"draft": "case verified"}), new_session)]
        with patch.object(models, "run_worker", side_effect=replies) as host:
            receipt = self.cli(*command)["model_run"]
        original, retry = [json.loads(call.args[1].split("\nStage context:\n")[-1]) for call in host.call_args_list]
        self.assertEqual(host.call_args_list[0].args[0], host.call_args_list[1].args[0])
        self.assertEqual(original, base)
        self.assertEqual({**entry, "index": 61, "value": draft["progress"][61]}, retry["resolved_context"])
        self.assertNotIn(draft["progress"][60], encode_context(retry))
        self.assertLessEqual(len(encode_context(retry).encode()), budget)
        self.assertEqual(canonical_sha256(retry), receipt["stage_context_sha256"])
        self.assertEqual(observed, receipt["context_recovery"]["observation"])
        self.assertEqual(canonical_sha256(base), receipt["context_recovery"]["base_context_sha256"])
        jsonschema.validate(receipt, load_json(PLUGIN / "schemas/model-run.schema.json"))
        jsonschema.validate(retry, load_json(PLUGIN / "schemas/stage-context.schema.json"))

        def change_scope(selection, prompt, project):
            self.worker({"continuation_notes": ["A newer observation arrived."]}, "advise", nid)
            return json.dumps(request), observed

        with patch.object(models, "run_worker", side_effect=change_scope) as host:
            with self.assertRaisesRegex(PyramidError, "changed before retrieval"):
                self.cli(*command[:-1], self.files / "stale-output")
            host.assert_called_once()

    def test_excerpt_size_limit_and_object_selection(self):
        source = {"chosen": "detail", "huge": "x" * 5000}
        background = [("record", source)]
        request = {"status": "needs_context", "source": "record", "sha256": canonical_sha256(source), "key": "chosen"}
        packet = pack_context({}, background, 600, request)
        self.assertEqual("detail", packet["resolved_context"]["value"])
        with self.assertRaisesRegex(PyramidError, "exceeds"):
            pack_context({}, background, 600, dict(request, key="huge"))
        with self.assertRaisesRegex(PyramidError, "requires at least"):
            pack_context({}, background, len(encode_context(packet).encode()) - 1, request)
        with self.assertRaisesRegex(PyramidError, "no longer matches"):
            pack_context({}, [("record", dict(source, chosen="new detail"))], 600, request)

    def test_resume_and_failed_audit_reach_the_next_worker(self):
        self.create()
        nid = "RESEARCH-101"
        self.cli("take", "--node", nid, "--actor", "worker")
        draft = load_json(PLUGIN / "assets/example-handoff-draft.json")
        file = self.files / "handoff.json"
        write_json(file, draft)
        self.cli("pause", "--node", nid, "--actor", "worker", "--reason", "context test", "--handoff", file)
        self.cli("resume", "--node", nid, "--actor", "worker")
        memory = self.context("work", nid)["last_handoff"]
        for key in ("recommended_first_action", "decisions", "risks", "blockers", "next_steps", "checks"):
            self.assertEqual(draft[key], memory[key])
        failed = {"schema": "audit-result-v1", "target": nid, "result": "fail", "affected_claims": [nid],
                  "checks": [{"id": "negative", "result": "failed", "evidence": ["fixture:case-3"]}],
                  "recommended_action": "repair", "continuation_notes": ["Reproduce the old format with case 3."]}
        out, _ = self.worker(failed, "audit", nid)
        self.cli("audit", "--node", nid, "--actor", "checker", "--result", "fail", "--evidence", out)
        self.cli("take", "--node", nid, "--actor", "repairer")
        latest = self.context("work", nid)["nodes"][nid]["last_audit"]
        self.assertEqual(failed["checks"], latest["checks"])
        self.assertEqual(failed["continuation_notes"], latest["continuation_notes"])
        self.assertEqual("repair", latest["recommended_action"])

    def test_all_kinds_audit_override_and_live_suggestions(self):
        self.assertEqual(NODE_KINDS, set(NODE_ROLE))
        for kind, expected in NODE_ROLE.items():
            self.assertEqual(expected, route(self.policy, "work", {"kind": kind})["role"])
            self.assertEqual("check", route(self.policy, "audit", {"kind": kind})["role"])
        models_data = [{"label": "Future Sol", "value": "sol-next"}, {"label": "Future Astra", "value": "astra-next"}]
        menu = model_menu("codex", models_data)
        self.assertEqual(["astra-next", "sol-next", "astra-next", "sol-next"], list(menu["suggestions"].values()))
        cli_menu = model_menu("claude", [{"label": "Fable", "value": "exact[1m]"}, {"label": "Sonnet", "value": "sonnet"}])
        self.assertEqual("exact[1m]", cli_menu["suggestions"]["check"])
        with patch.object(sys, "stdin", new=io.StringIO("")):
            with self.assertRaises(PyramidError):
                models.select_policy(menu, dict.fromkeys(ROLES))
        self.assertEqual([], policy_errors(models.select_policy(menu, dict.fromkeys(ROLES, "sol-next"))))
        for bad in ({}, {"host": "other", "roles": {}}, {"host": "claude", "roles": {"plan": "a"}},
                    {"host": "codex", "roles": dict.fromkeys(ROLES, None)}):
            self.assertTrue(validate_plan(dict(self.plan, model_policy=bad)))

    def test_creation_cannot_strip_policy_or_publish_modified_output(self):
        out, receipt = self.worker(self.plan, "plan")
        self.assertEqual("plan", receipt["binding"]["role"])
        candidate = load_json(out)
        write_json(out, self.plan)
        with self.assertRaisesRegex(PyramidError, "preserve.*selections"):
            self.cli("create", "--plan", out, "--actor", "planner")
        write_json(out, dict(candidate, title="another result"))
        with self.assertRaisesRegex(PyramidError, "Missing verified"):
            self.cli("new-intent", "--plan", out, "--actor", "planner", "--preview", "--reason", "test")
        write_json(out, candidate)
        created = self.cli("create", "--plan", out, "--actor", "planner")
        self.assertEqual(receipt, created["event"]["payload"]["model_run"])
        state = load_json(self.paths["state"])
        self.assertEqual(2, state["schema_version"])
        self.assertTrue(validate_state(candidate, dict(state, schema_version=1)))
        self.assertTrue(validate_state(candidate, dict(state, model_policy_sha256="different")))
        for name, value in (("state", state), ("plan", candidate), ("model-run", receipt)):
            jsonschema.validate(value, load_json(PLUGIN / "schemas" / (name + ".schema.json")))
        revised, _ = prepare_replan(candidate, self.plan)
        self.assertEqual(self.policy, revised["model_policy"])
        with self.assertRaisesRegex(PyramidError, "preserve"):
            prepare_replan(candidate, dict(candidate, model_policy=dict(self.policy, host="claude")))

    def test_successor_and_restore_use_their_own_selections(self):
        self.create()
        archived = self.cli("archive", "--actor", "owner", "--reason", "next intent")
        self.policy["roles"]["execute"] = "another"
        write_json(self.policy_file, self.policy)
        out, receipt = self.worker(dict(self.plan, plan_id="PLAN-002"), "plan")
        command = ["new-intent", "--plan", out, "--actor", "owner", "--reason", "next intent"]
        preview = self.cli(*command, "--preview")
        self.cli(*command, "--apply", "--approved-by", "owner", "--approval-reference", "review",
                 "--approved-new-intent-sha256", preview["new_intent_sha256"])
        self.assertEqual(self.policy, load_json(self.paths["plan"])["model_policy"])
        self.assertEqual(receipt["binding"]["policy_sha256"], load_json(self.paths["state"])["model_policy_sha256"])
        self.cli("restore", "--archive", archived["archive_id"], "--actor", "owner", "--reason", "restore")
        self.assertEqual("b", load_json(self.paths["plan"])["model_policy"]["roles"]["execute"])

    def test_one_terminal_confirmation_and_claude_alias_pinning(self):
        entries = [{"label": "Fable", "value": "fable[1m]", "resolved": "claude-fable-5"},
                   {"label": "Opus", "value": "opus", "resolved": "claude-opus-5"},
                   {"label": "Sonnet", "value": "sonnet", "resolved": "claude-sonnet-5"}]
        menu = model_menu("claude", entries)
        terminal = Mock()
        terminal.readline.return_value = "\n"
        with patch.object(sys, "stdin", terminal), patch.object(sys, "stderr", io.StringIO()):
            policy = models.select_policy(menu, dict.fromkeys(ROLES))
        terminal.readline.assert_called_once_with()
        self.assertEqual(["fable[1m]", "opus", "fable[1m]", "sonnet"], list(policy["roles"].values()))
        self.assertEqual("claude-opus-5", route(policy, "work", {"kind":"implementation"})["resolved"])
        jsonschema.validate(dict(self.plan, model_policy=policy), load_json(PLUGIN / "schemas/plan.schema.json"))

    def test_completion_and_direct_audit_accept_only_current_role_outputs(self):
        self.create()
        nid = "RESEARCH-101"
        packet = self.cli("take", "--node", nid, "--actor", "worker")["packet"]
        self.assertEqual("advise", packet["model_route"]["role"])
        result = {"schema": "agent-result-v1", "task": nid, "outcome": "implemented",
                  "changed_files": [], "checks": [], "discovered_risks": [], "suggested_graph_changes": [],
                  "continuation_notes": ["Case 3 exercises compatibility with the archived format."],
                  "acceptance_evidence": [{"criterion": c["id"], "result": "passed", "reference": "fixture check"}
                                          for c in packet["acceptance_criteria"]]}
        out, receipt = self.worker(result, "work", nid)
        write_json(out, dict(result, changed_files=["unverified.py"]))
        with self.assertRaisesRegex(PyramidError, "Missing verified"):
            self.cli("update", "--node", nid, "--actor", "worker", "--status", "implemented", "--result", out)
        write_json(out, result)
        # A Check host failure cannot roll back the already accepted implementation.
        with patch.object(runner, "run_worker", side_effect=PyramidError("host offline")) as offline:
            done = self.cli("update", "--node", nid, "--actor", "worker", "--status", "implemented", "--result", out)
        offline.assert_called_once()
        self.assertEqual("retryable", done["stage_checks"][0]["status"])
        self.assertEqual(receipt, done["event"]["payload"]["model_run"])
        check = self.context("audit", nid)["nodes"][nid]["last_result"]
        self.assertEqual(result["acceptance_evidence"], check["acceptance_evidence"])
        self.assertEqual(result["continuation_notes"], check["continuation_notes"])
        self.assertEqual([], self.context("review", nid)["worker_notes"])
        dependency = self.context("review", "CONTRACT-102")["nodes"][nid]["last_result"]
        self.assertEqual(result["continuation_notes"], dependency["continuation_notes"])
        evidence = {"schema": "audit-result-v1", "target": nid, "result": "pass",
                    "checks": [{"id": "check", "result": "passed", "evidence": ["fixture"]}],
                    "affected_claims": [nid], "recommended_action": "advance"}
        def check_worker(selection, prompt, project):
            self.assertEqual(("check", "c", "audit"), (selection["role"], selection["model"], selection["operation"]))
            self.assertEqual("running", self.cli("models", "pending-checks", "--host", "codex")["stage_checks"][0]["status"])
            return json.dumps(evidence), {"requested": "c", "effective": "c", "turn": "t", "session": "s"}

        with patch.object(runner, "run_worker", side_effect=check_worker) as host:
            first = self.cli("models", "pending-checks", "--host", "codex")["stage_checks"]
            again = self.cli("models", "pending-checks", "--host", "codex")["stage_checks"]
        host.assert_called_once()
        self.assertEqual(first, again)
        self.assertEqual("ready", first[0]["status"])
        self.assertEqual(evidence, load_json(Path(first[0]["output"])))
        jsonschema.validate(first, load_json(PLUGIN / "schemas/stage-checks.schema.json"))
        evidence = dict(evidence, continuation_notes=["Coordinator inspected additional observations."])
        out, _ = self.worker(evidence, "review", nid)
        audit_args = ["audit", "--node", nid, "--actor", "auditor", "--result", "pass", "--evidence"]
        with self.assertRaisesRegex(PyramidError, "Missing verified check"):
            self.cli(*audit_args, out)
        out, receipt = self.worker(evidence, "audit", nid)
        path = receipt_path(self.paths, receipt["binding"], canonical_sha256(evidence))
        tampered = copy.deepcopy(receipt)
        tampered["observation"]["effective"] = "wrong"
        write_json(path, tampered)
        with self.assertRaisesRegex(PyramidError, "effective model"):
            self.cli(*audit_args, out)
        write_json(path, receipt)
        audited = self.cli(*audit_args, out)
        self.assertEqual([], audited["stage_checks"])
        self.assertEqual("c", audited["event"]["payload"]["model_run"]["observation"]["effective"])

    def test_diagnosed_gap_waits_for_explicit_check_and_new_receipt(self):
        self.create()
        nid = "RESEARCH-101"
        packet = self.cli("take", "--node", nid, "--actor", "worker")["packet"]
        result = {"schema": "agent-result-v1", "task": nid, "outcome": "implemented",
                  "changed_files": [], "checks": [], "discovered_risks": [], "suggested_graph_changes": [],
                  "acceptance_evidence": [{"criterion": c["id"], "result": "passed", "reference": "fixture"}
                                          for c in packet["acceptance_criteria"]]}
        output, _ = self.worker(result, "work", nid)
        check = dict(id="link", result="failed", failure_class="proof_gap", evidence=["unbound"],
                     criterion="AC-101-01", source="check", resume_when="bind receipt", missing_facts=["digest"])
        fail = dict(schema="audit-result-v1", target=nid, result="fail", checks=[check],
                    affected_claims=[nid], recommended_action="block")
        receipt = {"requested": "c", "effective": "c", "turn": "1", "session": "fixture"}
        with patch.object(runner, "run_worker", return_value=(json.dumps(fail), receipt)):
            update = self.cli("update", "--node", nid, "--actor", "worker", "--status", "implemented",
                              "--result", output)
        candidate = update["stage_checks"][0]["output"]
        args = ["audit", "--node", nid, "--actor", "reviewer"]
        self.assertEqual(self.cli(*args, "--result", "fail", "--evidence", candidate)["status"], "pending")
        with patch.object(runner, "run_worker") as host:
            pending = self.cli("models", "pending-checks", "--host", "codex")["stage_checks"]
            host.assert_not_called()
        self.assertEqual(pending[0]["status"], "waiting")
        self.assertEqual(self.context("audit", nid)["nodes"][nid]["last_audit"]["checks"], [check])
        resolved = dict(fail, result="pass", recommended_action="advance",
                        checks=[dict(id="link", result="passed", evidence=["bound receipt"])])
        passed, _ = self.worker(resolved, "audit", nid)
        self.assertEqual(self.cli(*args, "--result", "pass", "--evidence", passed)["status"], "pass")

    def test_racing_release_and_wrong_host_do_not_publish(self):
        self.create()
        nid = "RESEARCH-101"
        self.cli("take", "--node", nid, "--actor", "worker")
        with patch.object(models, "run_worker") as adapter, self.assertRaisesRegex(PyramidError, "current host"):
            self.cli("models", "run", "--host", "claude", "--operation", "work", "--node", nid,
                     "--input", self.input, "--output", self.files / "wrong.json")
        adapter.assert_not_called()
        def release():
            self.cli("update", "--node", nid, "--actor", "worker", "--status", "release")
        with self.assertRaises(PyramidError):
            self.worker({"draft": "obsolete"}, "work", nid, changed=release)
        self.assertFalse((self.files / f"output-{self.count}.json").exists())

    def test_committed_work_starts_check_and_audit_unblocks_waiting_check(self):
        for edge in self.plan["edges"]:
            if edge["from"] == "CONTRACT-102" and edge["to"] == "RESEARCH-101":
                edge["type"] = "validation-requires"
        self.create()

        def implement(nid):
            packet = self.cli("take", "--node", nid, "--actor", "worker")["packet"]
            result = {"schema": "agent-result-v1", "task": nid, "outcome": "implemented",
                      "changed_files": [], "checks": [], "discovered_risks": [], "suggested_graph_changes": [],
                      "acceptance_evidence": [{"criterion": c["id"], "result": "passed", "reference": "case log"}
                                              for c in packet["acceptance_criteria"]]}
            out, _ = self.worker(result, "work", nid)
            return self.cli("update", "--node", nid, "--actor", "worker", "--status", "implemented", "--result", out)

        def answer(selection, prompt, project):
            artifact = {"schema": "audit-result-v1", "target": selection["node"], "result": "pass",
                        "checks": [{"id": "check", "result": "passed", "evidence": ["case log"]}],
                        "affected_claims": [selection["node"]], "recommended_action": "advance"}
            return json.dumps(artifact), {"requested": "c", "effective": "c", "session": "s", "turn": "t"}

        with patch.object(runner, "run_worker", side_effect=answer) as host:
            waiting = implement("CONTRACT-102")["stage_checks"][0]
            self.assertEqual("waiting", waiting["status"])
            host.assert_not_called()
            first = implement("RESEARCH-101")["stage_checks"][0]
            self.assertEqual("ready", first["status"])
            self.assertEqual([first], self.cli("models", "pending-checks", "--host", "codex",
                                               "--node", "RESEARCH-101")["stage_checks"])
            host.assert_called_once()
            write_json(Path(first["output"]), {"modified": "after dispatch"})
            regenerated, = self.cli("models", "pending-checks", "--host", "codex", "--node", "RESEARCH-101")["stage_checks"]
            self.assertEqual("pass", load_json(Path(regenerated["output"]))["result"])
            passed = self.cli("audit", "--node", "RESEARCH-101", "--actor", "checker", "--result", "pass",
                              "--evidence", first["output"], "--expected-guard", first["model_run"]["binding"]["guard"])
            second, = passed["stage_checks"]
            self.assertEqual(("CONTRACT-102", "ready"), (second["node"], second["status"]))
            self.assertEqual(3, host.call_count)

    CLAUDE = [{"label": "Fable", "value": "fable", "resolved": "claude-fable-5"},
              {"label": "Opus", "value": "opus", "resolved": "claude-opus-5"}]
    CHOSEN = {"host": "claude", "roles": dict(zip(ROLES, ["fable", "opus", "fable", "opus"])),
              "resolved": dict(zip(ROLES, ["claude-fable-5", "claude-opus-5", "claude-fable-5", "claude-opus-5"]))}

    def reselect(self, *extra, roles=("fable", "opus", "fable", "opus"), reason="The owner approved the move",
                 catalog=None):
        with patch.object(models, "available_models", return_value=copy.deepcopy(self.CLAUDE)):
            if catalog is None:
                catalog = self.cli("models", "catalog", "--host", "claude")["catalog_sha256"]
            chosen = [flag for role, value in zip(ROLES, roles) for flag in ("--" + role, value)]
            return self.cli("models", "reselect", "--host", "claude", "--expected-catalog", catalog, *chosen,
                            "--actor", "owner", "--reason", reason, *extra)

    def result(self, nid, packet):
        return {"schema": "agent-result-v1", "task": nid, "outcome": "implemented",
                "changed_files": [], "checks": [], "discovered_risks": [], "suggested_graph_changes": [],
                "acceptance_evidence": [{"criterion": c["id"], "result": "passed", "reference": "case log"}
                                        for c in packet["acceptance_criteria"]]}

    def ledger_files(self):
        meta = self.paths["meta"]
        return {p.relative_to(meta): p.read_bytes() for p in meta.rglob("*") if p.is_file()}

    def test_reselection_requires_all_preview_guards_on_apply(self):
        self.create()
        before = self.ledger_files()
        preview = self.reselect("--preview")
        version = ("--expected-version", preview["graph_version"])
        context = ("--expected-context", preview["context"]["id"])
        for guards in ((), version, context, (*version, "--expected-context", ""),
                       (*version, "--expected-context", "  ")):
            with self.subTest(guards=guards):
                with self.assertRaisesRegex(PyramidError, "--expected-version.*--expected-context"):
                    self.reselect("--apply", *guards, catalog=preview["catalog_sha256"])
                self.assertEqual(before, self.ledger_files())
        for digest in ((), ("--expected-preview", " "), ("--expected-preview", "0" * 64)):
            with self.subTest(digest=digest), self.assertRaisesRegex(PyramidError, "--expected-preview"):
                self.reselect("--apply", *version, *context, *digest, catalog=preview["catalog_sha256"])
            self.assertEqual(before, self.ledger_files())

    def test_reselection_rejects_blank_catalog_on_preview_and_apply(self):
        self.create()
        before = self.ledger_files()
        preview = self.reselect("--preview")
        apply = ("--apply", "--expected-version", preview["graph_version"],
                 "--expected-context", preview["context"]["id"])
        for mode in (("--preview",), apply):
            for catalog in ("", "  "):
                with self.subTest(mode=mode, catalog=catalog):
                    with self.assertRaisesRegex(PyramidError, "--expected-catalog"):
                        self.reselect(*mode, catalog=catalog)
                    self.assertEqual(before, self.ledger_files())

    def test_reselection_is_one_guarded_owner_transaction(self):
        self.create()
        untouched = self.ledger_files()
        preview = self.reselect("--preview")
        self.assertEqual(("preview", self.policy, self.CHOSEN, []),
                         (preview["status"], preview["before"], preview["after"], preview["carried"]))
        self.assertEqual({"working": [], "paused": [], "awaiting_check": [], "held_checks": 0}, preview["orphaned"])
        version, context = preview["graph_version"], preview["context"]["id"]
        for pattern, expected_version, expected_context, options in (
                ("catalog changed", version, context, {"catalog": "0" * 64}),
                ("Stale graph version", version + 1, context, {}),
                ("Stale context", version, "CTX-" + "0" * 32, {}),
                ("owner's approval", version, context, {"reason": " "}),
                ("current host catalog", version, context, {"roles": ("fable", "opus", "fable", "sonnet")})):
            with self.assertRaisesRegex(PyramidError, pattern):
                self.reselect("--apply", "--expected-version", expected_version,
                              "--expected-context", expected_context, "--expected-preview", preview["preview_sha256"],
                              **options)
            self.assertEqual(untouched, self.ledger_files())
        earlier = load_json(self.paths["state"])
        applied = self.reselect("--apply", "--expected-version", version, "--expected-context", context,
                                "--expected-preview", preview["preview_sha256"], catalog=preview["catalog_sha256"])
        plan, state, event = load_json(self.paths["plan"]), load_json(self.paths["state"]), applied["event"]
        self.assertEqual(self.CHOSEN, plan["model_policy"])
        self.assertEqual(dict(self.plan, model_policy=self.CHOSEN), plan)
        self.assertEqual(canonical_sha256(self.CHOSEN), state["model_policy_sha256"])
        self.assertEqual((earlier["nodes"], earlier["graph_version"] + 1), (state["nodes"], state["graph_version"]))
        self.assertEqual(("plan.models-reselected", "owner", plan["intent"]["id"], "The owner approved the move"),
                         (event["type"], event["actor"], event["node"], event["payload"]["reason"]))
        self.assertEqual({"model_policy_sha256": earlier["model_policy_sha256"], **self.policy}, event["before"])
        self.assertEqual({"model_policy_sha256": state["model_policy_sha256"], **self.CHOSEN}, event["after"])
        self.assertEqual(preview["catalog_sha256"], event["payload"]["catalog_sha256"])
        self.assertEqual(preview["preview_sha256"], event["payload"]["preview_sha256"])
        self.assertEqual(event["id"], state["selection_generation"])
        for name, value in (("event", event), ("plan", plan), ("state", state)):
            jsonschema.validate(value, load_json(PLUGIN / "schemas" / (name + ".schema.json")))
        self.assertEqual((True, []), (self.cli("validate")["valid"], self.cli("validate")["errors"]))
        with self.assertRaisesRegex(PyramidError, "already uses"):
            self.reselect("--apply", "--expected-version", state["graph_version"],
                          "--expected-context", state["context_id"], "--expected-preview", preview["preview_sha256"])
        # A replan still preserves the selections, now the new ones.
        self.assertEqual(self.CHOSEN, prepare_replan(plan, self.plan)[0]["model_policy"])
        with self.assertRaisesRegex(PyramidError, "preserve"):
            prepare_replan(plan, dict(plan, model_policy=self.policy))

    def test_reselection_carries_the_strategy_and_needs_a_routed_intent(self):
        from pyramid_model_reselect import next_policy
        confirmed = dict(self.policy, lean=True, lean_acceptance="auto")
        moved = next_policy(confirmed, self.CHOSEN)
        self.assertEqual(dict(self.CHOSEN, lean=True, lean_acceptance="auto"), moved)
        self.assertEqual(confirmed, next_policy(moved, self.policy))
        self.assertEqual([], policy_errors(moved))
        plain = self.files / "plain.json"
        write_json(plain, self.plan)
        self.cli("create", "--plan", plain, "--actor", "planner", "--mode", "greenfield")
        with self.assertRaisesRegex(PyramidError, "no model selection"):
            self.reselect("--preview")

    def test_reselection_orphans_old_outputs_and_keeps_history_replayable(self):
        for edge in self.plan["edges"]:
            if edge["from"] == "CONTRACT-102" and edge["to"] == "RESEARCH-101":
                edge["type"] = "validation-requires"
        self.create()
        first, second = "RESEARCH-101", "CONTRACT-102"
        # One task is implemented under the old selections and waits for its Check.
        waiting = self.result(first, self.cli("take", "--node", first, "--actor", "worker")["packet"])
        out, _ = self.worker(waiting, "work", first)
        with patch.object(runner, "run_worker", side_effect=PyramidError("host offline")):
            self.cli("update", "--node", first, "--actor", "worker", "--status", "implemented", "--result", out)
        # Another holds an old output that was never submitted.
        unsent = self.result(second, self.cli("take", "--node", second, "--actor", "worker")["packet"])
        stale, _ = self.worker(unsent, "work", second)
        old = load_json(self.paths["state"])["model_policy_sha256"]
        preview = self.reselect("--preview")
        self.assertEqual(([second], [first]), (preview["orphaned"]["working"], preview["orphaned"]["awaiting_check"]))
        applied = self.reselect("--apply", "--expected-version", preview["graph_version"],
                                "--expected-context", preview["context"]["id"], "--expected-preview",
                                preview["preview_sha256"], catalog=preview["catalog_sha256"])
        self.assertEqual(preview["orphaned"], applied["orphaned"])

        with patch.object(models, "run_worker") as host, self.assertRaisesRegex(PyramidError, "current host"):
            self.worker(unsent, "work", second)
        host.assert_not_called()
        with patch.object(runner, "run_worker") as host:
            with self.assertRaisesRegex(PyramidError, "Missing verified"):
                self.cli("update", "--node", second, "--actor", "worker", "--status", "implemented", "--result", stale)
            self.assertEqual({"status": "superseded"},
                             runner.run_check(self.paths, self.plan["plan_id"], old, first, 49152))
            with self.assertRaisesRegex(PyramidError, "no matching host"):
                self.cli("models", "pending-checks", "--host", "codex")
            host.assert_not_called()

        def answer(selection, prompt, project):
            self.assertEqual(("claude", "check", "fable", "claude-fable-5"),
                             tuple(selection[key] for key in ("host", "role", "model", "resolved")))
            artifact = {"schema": "audit-result-v1", "target": selection["node"], "result": "pass",
                        "checks": [{"id": "check", "result": "passed", "evidence": ["case log"]}],
                        "affected_claims": [selection["node"]], "recommended_action": "advance"}
            return json.dumps(artifact), {"requested": "fable", "effective": "claude-fable-5",
                                          "session": "s", "turn": "t"}

        with patch.object(runner, "run_worker", side_effect=answer):
            ready, = self.cli("models", "pending-checks", "--host", "claude", "--node", first)["stage_checks"]
            passed = self.cli("audit", "--node", first, "--actor", "checker", "--result", "pass",
                              "--evidence", ready["output"], "--expected-guard", ready["model_run"]["binding"]["guard"])
            self.assertEqual("claude-fable-5", passed["event"]["payload"]["model_run"]["observation"]["effective"])
            fresh, receipt = self.worker(unsent, "work", second, host="claude")
            self.assertEqual(("claude", "plan", "fable"), tuple(receipt["binding"][key] for key in ("host", "role", "model")))
            done = self.cli("update", "--node", second, "--actor", "worker", "--status", "implemented", "--result", fresh)
        self.assertEqual(receipt, done["event"]["payload"]["model_run"])

        # The ledger with the reselection in it archives, chronicles and restores.
        archived = self.cli("archive", "--actor", "owner", "--reason", "next intent")
        out, _ = self.worker(dict(self.plan, plan_id="PLAN-002"), "plan")
        command = ["new-intent", "--plan", out, "--actor", "owner", "--reason", "next intent"]
        approval = self.cli(*command, "--preview")
        self.cli(*command, "--apply", "--approved-by", "owner", "--approval-reference", "review",
                 "--approved-new-intent-sha256", approval["new_intent_sha256"])
        self.assertEqual(self.policy, load_json(self.paths["plan"])["model_policy"])
        chronicle, = self.cli("history")["chronicles"]
        self.assertEqual(1, sum(point.startswith("plan.models-reselected at graph version")
                                for point in chronicle["turning_points"]))
        restored = self.cli("restore", "--archive", archived["archive_id"], "--actor", "owner", "--reason", "restore")
        self.assertEqual(self.CHOSEN, load_json(self.paths["plan"])["model_policy"])
        self.assertEqual(restored["event"]["id"], load_json(self.paths["state"])["selection_generation"])
        self.assertNotEqual(applied["event"]["id"], restored["event"]["id"])
        self.assertEqual((True, []), (self.cli("validate")["valid"], self.cli("validate")["errors"]))
        self.assertEqual("healthy", self.cli("doctor")["status"])


class HostTests(unittest.TestCase):
    def test_changed_alias_or_missing_model_stops_before_inference(self):
        selected = {"host":"claude", "model":"opus", "resolved":"claude-opus-5"}
        stream = Mock()
        for catalog in ([], [{"value":"opus", "resolved":"claude-opus-6"}]):
            with patch.object(hosts, "connection", return_value=nullcontext(stream)), \
                    patch.object(hosts, "catalog", return_value=catalog), \
                    patch.object(hosts, "_claude_turn") as turn, self.assertRaises(PyramidError):
                hosts.run_worker(selected, "work", Path.cwd())
            turn.assert_not_called()

    def test_codex_rejects_substitution_and_reroute(self):
        stream = Mock()
        stream.rpc.side_effect = [{"config": {}}, {"thread": {"id": "t"}, "model": "different"}]
        with self.assertRaisesRegex(PyramidError, "instead of"):
            hosts._codex_turn(stream, "selected", "prompt", Path.cwd())
        for event in [{"method": "model/rerouted", "params": {"toModel": "another"}},
                      {"method": "thread/settings/updated", "params": {"threadSettings": {"model": "another"}}}]:
            event["params"]["threadId"] = "t"
            stream.rpc.side_effect = [{"config": {}}, {"thread": {"id": "t"}, "model": "selected"}, {"turn": {"id": "u"}}]
            stream.receive.return_value = event
            with self.assertRaisesRegex(PyramidError, "rerouted|changed"):
                hosts._codex_turn(stream, "selected", "prompt", Path.cwd())

    def test_claude_alias_requires_consistent_assistant_identity(self):
        init = {"type":"system", "subtype":"init", "session_id":"s", "model":"claude-opus-5"}
        reply = {"type":"assistant", "session_id":"s", "message":{"model":"claude-opus-5", "content":[]}}
        final = {"type":"result", "subtype":"success", "session_id":"s", "uuid":"u", "result":"{}"}
        stream = Mock()
        stream.receive.side_effect = [init, reply, final]
        self.assertEqual("claude-opus-5", hosts._claude_turn(stream, "opus", "prompt", "claude-opus-5")[1]["effective"])
        bad = dict(reply, message={"model":"another", "content":[]})
        for messages in ([init, bad, final], [init, final], [init, reply, dict(final, is_error=True)],
                         [init, {"type":"system", "subtype":"model_refusal_fallback"}]):
            stream.receive.side_effect = messages
            with self.assertRaises(PyramidError):
                hosts._claude_turn(stream, "opus", "prompt", "claude-opus-5")
