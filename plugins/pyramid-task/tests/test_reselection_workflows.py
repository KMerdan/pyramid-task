"""Model changes across the CLI, automatic Checks, resource registry and publication."""
import errno
import json
import os
import shutil
import stat
import subprocess
import sys
import unittest
from contextlib import nullcontext
from pathlib import Path
from unittest.mock import Mock, patch

import jsonschema
import test_model_routing as routing
from test_resources import ResourceCase, RESERVE
from pyramid_errors import PyramidError
from pyramid_files import load_json, project_paths, write_json
from pyramid_resources import PUBLIC, REGISTRY, SEAL
from pyramid_state import canonical_sha256
from pyramid_model_policy import ROLES
from pyramid_model_receipts import policy_marker

NODE = "RESEARCH-101"
SIBLING = "CONTRACT-102"
CODEX = [dict(label=v, value=v) for v in "abcde"]
CLAUDE = routing.RoutingTests.CLAUDE


def answer(binding, prompt, project):
    artifact = {"schema": "audit-result-v1", "target": binding["node"], "result": "pass",
                "checks": [{"id": "check", "result": "passed", "evidence": ["fixture"]}],
                "affected_claims": [binding["node"]], "recommended_action": "advance"}
    return json.dumps(artifact), {"requested": binding["model"], "effective": binding.get("resolved", binding["model"]),
                                  "session": "isolated", "turn": "1"}


class WorkflowCase(unittest.TestCase):
    """One routed project with two independent tasks and a scripted provider."""

    def setUp(self):
        t = self.t = routing.RoutingTests()
        t.setUp()
        self.addCleanup(t.doCleanups)
        for edge in t.plan["edges"]:
            if edge["from"] == SIBLING and edge["to"] == NODE:
                edge.update({"from": "GATE-290", "type": "validation-requires"})
        self.prepare(t.plan)
        t.create()
        self.cli = t.cli
        self.paths = t.paths
        self.ledger = t.ledger_files
        self.catalog = patch.object(routing.models, "available_models",
                                    side_effect=lambda host, root: CLAUDE if host == "claude" else CODEX)
        self.catalog.start()
        self.addCleanup(self.catalog.stop)

    def prepare(self, plan):
        """Adjust the plan before the project is created."""

    def args(self, roles="ebcd", host="codex", actor="owner", reason="approved", preview=None):
        args = ["models", "reselect", "--host", host, "--actor", actor, "--reason", reason,
                "--expected-catalog", self.cli("models", "catalog", "--host", host)["catalog_sha256"]]
        for role, value in zip(ROLES, roles):
            args.extend(["--" + role, value])
        if preview is None:
            return [*args, "--preview"]
        args.extend(["--apply", "--expected-version", str(preview["graph_version"]),
                     "--expected-context", preview["context"]["id"]])
        args.extend(["--expected-preview", preview["preview_sha256"]])
        return args

    def change(self, roles="ebcd", host="codex"):
        preview = self.cli(*self.args(roles, host))
        return self.cli(*self.args(roles, host, preview=preview))

    def move(self):
        return self.change(("fable", "opus", "fable", "opus"), "claude")

    def work(self, node=NODE, host="codex"):
        packet = self.cli("take", "--node", node, "--actor", "worker")["packet"]
        return self.t.worker(self.t.result(node, packet), "work", node, host=host)[0]

    def submit(self, out, node=NODE):
        return self.cli("update", "--node", node, "--actor", "worker", "--status", "implemented", "--result", out)

    def pending(self, *args, host="codex"):
        return self.cli("models", "pending-checks", "--host", host, *args)["stage_checks"][0]

    def denied(self):
        with patch.object(routing.runner, "run_worker", side_effect=PyramidError("approval denied")) as provider:
            check = self.submit(self.work())["stage_checks"][0]
            self.assertEqual("denied", check["interruption"]["category"])
            self.assertEqual("waiting", self.pending()["status"])
            provider.assert_called_once()
            binding, prompt, project = provider.call_args.args
            self.assertEqual(("codex", "c", NODE, self.t.root), (binding["host"], binding["model"], binding["node"], project))
            self.assertIn(NODE, prompt)


class Workflows(WorkflowCase):
    def test_denial_survives_unrelated_changes_and_provider_switch(self):
        self.denied()
        with patch.object(routing.runner, "run_worker", side_effect=answer) as provider:
            for roles in ("ebcd", "aecd", "abce"):
                self.change(roles)
                self.assertEqual("waiting", self.pending()["status"])
            self.move()
            held = self.pending("--node", NODE, host="claude")
            self.assertEqual("waiting", held["status"])
            provider.assert_not_called()
            ready = self.pending("--node", NODE, "--retry-denied", held["hold_sha256"],
                                 "--approval-reference", "owner-approval-2", host="claude")
            self.assertEqual("ready", ready["status"])
            provider.assert_called_once()
            binding, prompt, project = provider.call_args.args
            self.assertEqual(("claude", "claude-fable-5", NODE, self.t.root),
                             (binding["host"], binding["resolved"], binding["node"], project))
            self.assertIn(NODE, prompt)
            self.assertNotIn("owner-approval-2", prompt)
            self.assertEqual({"hold_sha256": held["hold_sha256"],
                              "reference_sha256": canonical_sha256("owner-approval-2")},
                             ready["model_run"]["retry_approval"])
            for name, value in (("model-run", ready["model_run"]), ("interruption", held["interruption"]),
                                ("stage-checks", [held, ready])):
                jsonschema.validate(value, load_json(routing.PLUGIN / "schemas" / (name + ".schema.json")))
            # The result stays usable. Another switch retires it, and the refusal still stands.
            self.assertEqual(ready, self.pending(host="claude"))
            self.assertEqual(1, self.cli(*self.args())["orphaned"]["held_checks"])
            self.change()
            self.assertEqual("waiting", self.pending()["status"])
            provider.assert_called_once()

    def test_retry_requires_one_current_approval_and_never_replays_on_failure(self):
        self.denied()
        token = self.pending()["hold_sha256"]
        flags = ("--node", NODE, "--retry-denied", token, "--approval-reference", "consent-1")
        with patch.object(routing.models, "run_worker") as direct:
            with self.assertRaisesRegex(PyramidError, "Check denied"):
                self.cli("models", "run", "--operation", "audit", "--host", "codex", "--node", NODE,
                         "--input", self.t.input, "--output", self.t.files / "bypass.json")
            direct.assert_not_called()
        with patch.object(routing.runner, "run_worker", side_effect=PyramidError("offline")) as provider:
            for args in (flags[2:], flags[:-2], (*flags[:-3], "0" * 64, *flags[-2:])):
                with self.assertRaises(PyramidError):
                    self.pending(*args)
            provider.assert_not_called()
            self.pending(*flags)
            with self.assertRaises(PyramidError):
                self.pending(*flags)
            self.assertEqual("waiting", self.pending()["status"])
            provider.assert_called_once()

    def test_legacy_hold_follows_the_same_implementation(self):
        self.denied()
        folder = self.paths["meta"] / "model-runs/checks"
        binding, _ = routing.runner.active_binding(self.t.root, "audit", NODE, 49152)
        hold, = folder.glob("*.hold.json")
        hold.unlink()
        write_json(folder / (canonical_sha256(binding) + ".hold.json"),
                   routing.runner.interrupted(PyramidError("approval denied"))["interruption"])
        self.change()
        with patch.object(routing.runner, "run_worker", side_effect=answer) as provider:
            self.assertEqual("waiting", self.pending()["status"])
            provider.assert_not_called()

    def test_restore_preserves_legacy_hold_under_the_pre_archive_guard(self):
        self.denied()
        folder = self.paths["meta"] / "model-runs/checks"
        binding, _ = routing.runner.active_binding(self.t.root, "audit", NODE, 49152)
        hold, = folder.glob("*.hold.json")
        hold.unlink()
        legacy = folder / (canonical_sha256(binding) + ".hold.json")
        write_json(legacy, routing.runner.interrupted(PyramidError("approval denied"))["interruption"])
        self.move()
        archive = self.cli("archive", "--actor", "owner", "--reason", "save")["archive_id"]
        self.cli("restore", "--archive", archive, "--actor", "owner", "--reason", "restore")
        self.assertEqual(1, self.cli(*self.args())["orphaned"]["held_checks"])
        with patch.object(routing.runner, "run_worker", side_effect=answer) as provider:
            held = self.pending(host="claude")
            self.assertEqual("waiting", held["status"])
            provider.assert_not_called()
            ready = self.pending("--node", NODE, "--retry-denied", held["hold_sha256"],
                                 "--approval-reference", "owner", host="claude")
            self.assertEqual("ready", ready["status"])
            provider.assert_called_once()

    def test_legacy_timeout_replaced_by_denial_can_be_authorized(self):
        with patch.object(routing.runner, "run_worker", side_effect=PyramidError("offline")):
            self.submit(self.work())
        binding, _ = routing.runner.active_binding(self.t.root, "audit", NODE, 49152)
        legacy = self.paths["meta"] / "model-runs/checks" / (canonical_sha256(binding) + ".hold.json")
        write_json(legacy, routing.runner.interrupted(PyramidError("approval request timed out"))["interruption"])
        self.change()
        with patch.object(routing.runner, "run_worker", side_effect=PyramidError("approval denied")):
            self.assertEqual("denied", self.pending("--node", NODE)["interruption"]["category"])
        with patch.object(routing.runner, "run_worker", side_effect=answer) as provider:
            held = self.pending()
            provider.assert_not_called()
            ready = self.pending("--node", NODE, "--retry-denied", held["hold_sha256"],
                                 "--approval-reference", "owner-approval")
            self.assertEqual("ready", ready["status"])
            provider.assert_called_once()

    def test_sibling_audit_never_dispatches_denied_check(self):
        self.denied()
        self.change()
        with patch.object(routing.runner, "run_worker", side_effect=answer) as provider:
            check = self.submit(self.work(SIBLING), SIBLING)["stage_checks"][0]
            result = self.cli("audit", "--node", SIBLING, "--actor", "checker", "--result", "pass",
                              "--evidence", check["output"], "--expected-guard", check["model_run"]["binding"]["guard"])
            self.assertEqual([SIBLING], [call.args[0]["node"] for call in provider.call_args_list])
            self.assertEqual("waiting", result["stage_checks"][0]["status"])

    def test_preview_is_exact_single_use_and_read_only(self):
        before = self.ledger()
        p = self.cli(*self.args())
        self.assertEqual(p, self.cli(*self.args()))
        for kwargs in ({"roles": "aecd"}, {"actor": "someone"}, {"reason": "another approval"}):
            with self.assertRaises(PyramidError):
                self.cli(*self.args(preview=p, **kwargs))
            self.assertEqual(before, self.ledger())
        args = self.args(preview=p)
        self.assertEqual("applied", self.cli(*args)["status"])
        after = self.ledger()
        with self.assertRaises(PyramidError):
            self.cli(*args)
        self.assertEqual(after, self.ledger())

    def test_preview_lists_every_open_finding_that_the_change_drops(self):
        """The owner decides with the findings in view. None of them reaches the new models."""
        def report(operation, node, *notes):
            self.t.worker({"continuation_notes": notes}, operation, node)

        def listed(preview):
            return [(entry["node"], entry["operation"], entry["notes"]) for entry in preview["dropped_notes"]]

        self.assertEqual([], listed(self.cli(*self.args())))
        report("advise", NODE, "The legacy format breaks", "Is version 2 still in use?")
        self.cli("take", "--node", NODE, "--actor", "worker")  # A claim keeps the advice from before it.
        report("review", SIBLING, "Two contracts disagree")
        report("advise", "TASK-201", "Settled by the next answer")
        report("advise", "TASK-201")
        report("advise", None, "The goal needs a date")
        preview = self.cli(*self.args())
        self.assertEqual([(None, "advise", ["The goal needs a date"]),
                          (SIBLING, "review", ["Two contracts disagree"]),
                          (NODE, "advise", ["The legacy format breaks", "Is version 2 still in use?"])], listed(preview))
        report("review", NODE, "It also loses dates")
        with self.assertRaisesRegex(PyramidError, "Review changes again"):
            self.cli(*self.args(preview=preview))
        self.change()
        for node in (NODE, SIBLING, None):
            self.assertEqual([], self.t.context("review", node)["worker_notes"])
        self.assertEqual([], listed(self.cli(*self.args("abcd"))))

    def test_unreadable_finding_is_reported_and_does_not_block_the_change(self):
        self.t.worker({"continuation_notes": ["damaged later"]}, "advise", NODE)
        damaged, = (self.paths["meta"] / "model-runs/notes").iterdir()
        damaged.write_text("{")
        self.t.worker({"continuation_notes": ["intact"]}, "advise", SIBLING)
        intact, unreadable = self.cli(*self.args())["dropped_notes"]
        self.assertEqual((SIBLING, ["intact"]), (intact["node"], intact["notes"]))
        self.assertEqual(NODE, unreadable["node"])
        self.assertIn(damaged.name, unreadable["unreadable"])
        self.assertEqual("applied", self.change()["status"])

    def test_denial_after_preview_invalidates_approval(self):
        with patch.object(routing.runner, "run_worker", side_effect=PyramidError("offline")):
            self.submit(self.work())
        p = self.cli(*self.args())
        with patch.object(routing.runner, "run_worker", side_effect=PyramidError("approval denied")):
            self.assertEqual("waiting", self.pending()["status"])
        before = self.ledger()
        with self.assertRaises(PyramidError):
            self.cli(*self.args(preview=p))
        self.assertEqual(before, self.ledger())

    def direct_audit(self, host="codex", *extra):
        return self.cli("models", "run", "--host", host, "--operation", "audit", "--node", NODE,
                        "--input", self.t.input, "--output", self.t.files / "direct.json", *extra)

    def test_direct_retry_requires_current_authorization_and_excludes_other_workers(self):
        self.denied()
        token = self.pending()["hold_sha256"]

        def attempt(binding, prompt, project):
            self.assertEqual("running", self.pending()["status"])
            self.assertNotIn("private-approval", prompt)
            return answer(binding, prompt, project)

        with patch.object(routing.runner, "run_worker") as scan, \
                patch.object(routing.models, "run_worker", side_effect=attempt) as direct:
            for flags in (("--retry-denied", token), ("--approval-reference", "ref"),
                          ("--retry-denied", "0" * 64, "--approval-reference", "ref")):
                with self.assertRaisesRegex(PyramidError, "explicit approval"):
                    self.direct_audit("codex", *flags)
            direct.assert_not_called()
            result = self.direct_audit("codex", "--retry-denied", token, "--approval-reference", "private-approval")
            self.assertEqual(token, result["model_run"]["retry_approval"]["hold_sha256"])
            held, = self.cli(*self.args())["holds"]
            self.assertEqual(["denied"], held["categories"])
            self.assertNotEqual(token, held["hold_sha256"])
            direct.assert_called_once()
            scan.assert_not_called()

    def test_direct_worker_exit_requires_new_approval(self):
        with patch.object(routing.runner, "run_worker", side_effect=PyramidError("offline")):
            self.submit(self.work())
        crash = """
import sys, os
sys.path.insert(0, sys.argv[1])
import pyramid, pyramid_cli_models
pyramid_cli_models.run_worker = lambda *args: os._exit(74)
pyramid.run(pyramid.build_parser().parse_args(sys.argv[2:]))
"""
        result = subprocess.run([sys.executable, "-B", "-c", crash, str(routing.PLUGIN / "scripts"),
                                 "models", "run", "--host", "codex", "--operation", "audit", "--node", NODE,
                                 "--input", self.t.input, "--output", self.t.files / "direct.json",
                                 "--project", self.t.root], capture_output=True, text=True, timeout=15,
                                env=dict(os.environ, PYRAMID_USAGE="off"))
        self.assertEqual(74, result.returncode, result.stderr)
        self.assertEqual(["unconfirmed"], self.cli(*self.args())["holds"][0]["categories"])
        self.move()
        with patch.object(routing.runner, "run_worker") as scan:
            held = self.pending("--node", NODE, host="claude")
            self.assertEqual("unconfirmed", held["interruption"]["category"])
            jsonschema.validate(held["interruption"], load_json(routing.PLUGIN / "schemas/interruption.schema.json"))
            scan.assert_not_called()

    def test_unwritable_pending_record_prevents_both_dispatches(self):
        out = self.work()
        with patch("pyramid_check_holds.record_hold", side_effect=PermissionError("read only")), \
                patch.object(routing.models, "run_worker") as direct, patch.object(routing.runner, "run_worker") as scan:
            self.assertEqual("waiting", self.submit(out)["stage_checks"][0]["status"])
            with self.assertRaisesRegex(PyramidError, "Check not sent"):
                self.direct_audit()
            direct.assert_not_called()
            scan.assert_not_called()

    def test_interrupted_cleanup_cannot_restore_spent_retry_token(self):
        self.denied()
        flags = ("--node", NODE, "--retry-denied", self.pending()["hold_sha256"], "--approval-reference", "ref")
        unlink = Path.unlink
        def fail_previous(path, *args, **kwargs):
            if path.name.endswith(".hold.pending"):
                raise PermissionError("hold still locked")
            return unlink(path, *args, **kwargs)

        with patch.object(routing.runner, "run_worker", side_effect=answer) as host:
            with patch.object(Path, "unlink", fail_previous):
                self.assertEqual("ready", self.pending(*flags)["status"])
            with self.assertRaisesRegex(PyramidError, "explicit approval"):
                self.pending(*flags)
            self.assertEqual("ready", self.pending()["status"])
            host.assert_called_once()

    def test_failed_candidate_publication_does_not_trigger_another_send(self):
        self.denied()
        token = self.pending()["hold_sha256"]
        replace = os.replace

        def fail_candidate(src, dst):
            if Path(src).name == "candidate.json":
                raise PermissionError("cannot publish Check")
            replace(src, dst)

        with patch.object(routing.runner, "run_worker", side_effect=answer) as host:
            with patch("os.replace", side_effect=fail_candidate):
                result = self.pending("--node", NODE, "--retry-denied", token, "--approval-reference", "ref")
            self.assertEqual("waiting", result["status"])
            self.assertEqual("waiting", self.pending()["status"])
            host.assert_called_once()

    def test_direct_denial_blocks_pending_checks_and_direct_audits_on_new_host(self):
        with patch.object(routing.runner, "run_worker", side_effect=PyramidError("offline")):
            self.submit(self.work())
        preview = self.cli(*self.args())
        with patch.object(routing.models, "run_worker", side_effect=PyramidError("approval denied")) as host:
            with self.assertRaisesRegex(PyramidError, "approval denied"):
                self.direct_audit()
            host.assert_called_once()
            self.assertEqual("codex", host.call_args.args[0]["host"])
        with self.assertRaisesRegex(PyramidError, "expected-preview"):
            self.cli(*self.args(preview=preview))
        self.move()
        with patch.object(routing.runner, "run_worker", side_effect=answer) as scan, \
                patch.object(routing.models, "run_worker", side_effect=answer) as direct:
            held = self.pending(host="claude")
            self.assertEqual("waiting", held["status"])
            with self.assertRaisesRegex(PyramidError, "Check denied"):
                self.direct_audit("claude")
            direct.assert_not_called()
            scan.assert_not_called()
            ready = self.pending("--node", NODE, "--retry-denied", held["hold_sha256"],
                                 "--approval-reference", "new decision", host="claude")
            self.assertEqual("ready", ready["status"])
            scan.assert_called_once()
            self.assertEqual("claude", scan.call_args.args[0]["host"])

    def test_failed_denial_write_keeps_dispatch_blocked(self):
        replace = os.replace
        def fail_hold(src, dst):
            if str(dst).endswith(".hold.json"):
                raise PermissionError("cannot save denial")
            replace(src, dst)

        with patch("os.replace", side_effect=fail_hold), \
                patch.object(routing.runner, "run_worker", side_effect=PyramidError("approval denied")) as host:
            first = self.submit(self.work())["stage_checks"][0]
            host.assert_called_once()
        self.move()
        with patch.object(routing.runner, "run_worker", side_effect=answer) as host:
            held = self.pending(host="claude")
            host.assert_not_called()
            self.assertEqual(("waiting", "waiting"), (first["status"], held["status"]))
            ready = self.pending("--node", NODE, "--retry-denied", held["hold_sha256"],
                                 "--approval-reference", "new decision", host="claude")
            self.assertEqual("ready", ready["status"])
            host.assert_called_once()
            self.assertEqual(ready, self.pending(host="claude"))
            host.assert_called_once()

    def test_historical_holds_are_excluded(self):
        folder = self.paths["meta"] / "model-runs/checks"
        write_json(folder / ("0" * 64 + ".hold.json"), routing.runner.interrupted(PyramidError("approval denied"))["interruption"])
        self.assertEqual(0, self.cli(*self.args())["orphaned"]["held_checks"])

    def test_old_receipt_rejected_but_identical_fresh_output_accepted(self):
        old = self.work()
        prior = {p: p.read_bytes() for p in self.paths["events"].glob("*.json")}
        self.move()
        self.change("abcd")
        with patch.object(routing.runner, "run_worker", side_effect=answer):
            with self.assertRaisesRegex(PyramidError, "Missing verified"):
                self.submit(old)
            fresh, _ = self.t.worker(load_json(old), "work", NODE)
            self.assertEqual(old.read_bytes(), fresh.read_bytes())
            self.assertEqual("task.implemented", self.submit(fresh)["event"]["type"])
        for path, data in prior.items():
            self.assertEqual(data, path.read_bytes())

    def test_check_cache_only_reused_within_generation(self):
        with patch.object(routing.runner, "run_worker", side_effect=answer) as provider:
            first = self.submit(self.work())["stage_checks"][0]
            self.assertEqual(first, self.pending())
            provider.assert_called_once()
            self.move()
            self.change("abcd")
            second = self.pending()
            self.assertEqual(2, provider.call_count)
            self.assertNotEqual(first["output"], second["output"])
            self.assertEqual(second, self.pending())
            self.assertEqual(2, provider.call_count)

    def test_adapters_receive_fresh_checks_after_round_trip(self):
        raw, _ = answer(dict(node=NODE, model="c"), "", self.t.root)
        prompts = []
        def rpc(method, params, observe=None):
            if method == "model/list":
                return {"data": [dict(model="c", displayName="c", hidden=False, isDefault=True)]}
            if method == "config/read":
                return {"config": {}}
            if method == "thread/start":
                return {"thread": {"id": "s"}, "model": params["model"]}
            self.assertEqual("turn/start", method)
            prompts.append(params["input"][0]["text"])
            observe(dict(method="item/completed", params=dict(threadId="s", turnId="t",
                         item=dict(type="agentMessage", text=raw))))
            observe(dict(method="turn/completed", params=dict(threadId="s", turn=dict(id="t", status="completed"))))
            return {"turn": {"id": "t"}}
        claude = Mock()
        model = "claude-fable-5"
        claude.receive.side_effect = [
            dict(type="control_response", response=dict(request_id="model-menu", subtype="success",
                 response=dict(models=[dict(displayName="Fable", value="fable", resolvedModel=model)]))),
            dict(type="system", subtype="init", session_id="s", model=model),
            dict(type="assistant", session_id="s", message=dict(model=model, content=[])),
            dict(type="result", subtype="success", result=raw, session_id="s", uuid="t")]
        codex = Mock()
        codex.rpc.side_effect = rpc
        with patch.object(routing.hosts, "connection", side_effect=lambda host, cwd, model:
                          nullcontext(codex if host == "codex" else claude)) as conn:
            self.submit(self.work())
            self.move()
            self.assertEqual("ready", self.pending(host="claude")["status"])
            self.change("abcd")
            self.assertEqual("ready", self.pending()["status"])
            self.assertEqual([("codex", self.t.root, "c"), ("claude", self.t.root, "fable"),
                              ("codex", self.t.root, "c")], [c.args for c in conn.call_args_list])
            prompts.append(claude.send.call_args.args[0]["message"]["content"])
            self.assertEqual(3, len(prompts))
            for prompt in prompts:
                self.assertIn(NODE, prompt)
                self.assertIn("Stage context:", prompt)

    def test_inflight_worker_cannot_publish_after_round_trip(self):
        packet = self.cli("take", "--node", NODE, "--actor", "worker")["packet"]
        def change_twice():
            self.move()
            self.change("abcd")
        with self.assertRaisesRegex(PyramidError, "context changed"):
            self.t.worker(self.t.result(NODE, packet), "work", NODE, changed=change_twice)

    def test_consent_scope_expires_after_round_trip(self):
        self.work()
        args = ["--host", "codex", "--operation", "work", "--node", NODE, "--input", self.t.input,
                "--recipient", "host.one", "--data-class", "synthetic", "--context-profile", "minimal"]
        preview = self.t.files / "preview.json"
        consent = self.t.files / "consent.json"
        write_json(preview, self.cli("models", "preflight", *args))
        self.cli("models", "consent", "--host", "codex", "--preview", preview, "--decision", "allow-scope",
                 "--reference", "owner", "--consent-file", consent)
        self.move()
        self.change("abcd")
        again = self.cli("models", "preflight", *args, "--consent-file", consent)
        self.assertEqual("scope-changed", again["disclosure"]["consent"])

    def test_registered_resources_follow_successful_apply_only(self):
        r = ResourceCase()
        r.root, r.seq = self.t.root, 0
        r.held()
        before = r.inspect()
        p = self.cli(*self.args())
        self.assertEqual(before, r.inspect())
        with self.assertRaises(PyramidError):
            self.cli(*self.args(preview=dict(p, graph_version=0)))
        self.assertEqual(before, r.inspect())
        self.cli(*self.args(preview=p))
        self.assertEqual("current", r.inspect()["status"])
        self.assertEqual("held", r.record()["claim"])
        self.assertEqual("taken", self.cli("take", "--node", NODE, "--actor", "worker")["status"])
        r.act("register", dict(RESERVE, task=SIBLING), rid="r2")
        self.assertEqual("current", r.inspect()["status"])

    def restore_same_archive_twice(self):
        with patch.object(routing.runner, "run_worker", side_effect=PyramidError("offline")):
            self.submit(self.work())
        archive = self.cli("archive", "--actor", "owner", "--reason", "save route A")["archive_id"]
        restore = ("restore", "--archive", archive, "--actor", "owner", "--reason", "resume A")
        self.cli(*restore)
        with patch.object(routing.runner, "run_worker", side_effect=answer):
            original = self.pending()
            self.move()
            self.assertEqual("ready", self.pending(host="claude")["status"])
        restored = self.cli(*restore)
        self.assertTrue(self.cli("validate")["valid"])
        return original, restored["event"]

    def test_restore_does_not_reactivate_a_cached_check(self):
        original, restored = self.restore_same_archive_twice()
        with patch.object(routing.runner, "run_worker", side_effect=answer) as provider:
            fresh = self.pending()
            provider.assert_called_once()
            self.assertNotEqual(original["output"], fresh["output"])
            self.assertEqual(restored["id"], fresh["model_run"]["binding"]["selection_generation"])
            self.assertEqual(fresh, self.pending())
            provider.assert_called_once()

    def test_restore_does_not_reactivate_a_verified_receipt(self):
        original, _ = self.restore_same_archive_twice()
        with self.assertRaisesRegex(PyramidError, "Missing verified"):
            self.cli("audit", "--node", NODE, "--actor", "checker", "--result", "pass",
                     "--evidence", original["output"], "--expected-guard", original["model_run"]["binding"]["guard"])

    def test_restore_preserves_denial_and_invalidates_retry_and_consent(self):
        self.denied()
        archive = self.cli("archive", "--actor", "owner", "--reason", "save hold")["archive_id"]
        restore = ("restore", "--archive", archive, "--actor", "owner", "--reason", "resume")
        self.cli(*restore)
        consent = self.t.files / "consent.json"
        preview = self.t.files / "preview.json"
        args = ("--host", "codex", "--operation", "audit", "--node", NODE, "--input", self.t.input,
                "--recipient", "fixture", "--data-class", "synthetic")
        write_json(preview, self.cli("models", "preflight", *args))
        self.cli("models", "consent", "--host", "codex", "--preview", preview, "--decision", "allow-prompt",
                 "--reference", "owner", "--consent-file", consent)
        with patch.object(routing.runner, "run_worker") as host:
            token = self.pending()["hold_sha256"]
            self.move()
            self.cli(*restore)
            self.assertEqual("denied", self.pending()["interruption"]["category"])
            with self.assertRaisesRegex(PyramidError, "explicit approval"):
                self.pending("--node", NODE, "--retry-denied", token, "--approval-reference", "expired")
            host.assert_not_called()
        again = self.cli("models", "preflight", *args, "--consent-file", consent)
        self.assertEqual("scope-changed", again["disclosure"]["consent"])

    def test_interrupted_publication_recovers_on_reopen(self):
        args = self.args(preview=self.cli(*self.args()))
        original = self.ledger()
        source = self.t.root
        for name in ("before-plan", "before-marker", "before-event", "before-state", "before-head",
                     "plan", "marker", "event", "state", "head"):
            with self.subTest(boundary=name):
                self.t.root = shutil.copytree(source, self.t.files / name)
                self.t.paths = self.paths = project_paths(self.t.root)
                result = subprocess.run([sys.executable, "-B", "-c", CRASH, str(routing.PLUGIN / "scripts"),
                                         name, *args, "--project", str(self.t.root)], capture_output=True,
                                        text=True, timeout=15, env=dict(os.environ, PYRAMID_USAGE="off"))
                self.assertEqual(73, result.returncode, result.stderr)
                jsonschema.validate(load_json(self.paths["reselection"]),
                                    load_json(routing.PLUGIN / "schemas/reselection-undo.schema.json"))
                self.assertTrue(self.cli("validate")["valid"])
                if name != "head":
                    self.assertEqual(original, self.ledger())
                    self.assertEqual("applied", self.cli(*args)["status"])
                    self.assertEqual("taken", self.cli("take", "--node", NODE, "--actor", "worker")["status"])
        with self.assertRaises(PyramidError):
            self.cli(*args)
        events = [load_json(path) for path in self.paths["events"].glob("*.json")]
        self.assertEqual(1, sum(e["type"] == "plan.models-reselected" for e in events))

    def test_crash_at_committed_head_keeps_resources_current(self):
        r = ResourceCase()
        r.root, r.seq = self.t.root, 0
        r.held()
        args = self.args(preview=self.cli(*self.args()))
        result = subprocess.run([sys.executable, "-B", "-c", CRASH, str(routing.PLUGIN / "scripts"),
                                 "head", *args, "--project", str(self.t.root)], capture_output=True,
                                text=True, timeout=15, env=dict(os.environ, PYRAMID_USAGE="off"))
        self.assertEqual(73, result.returncode, result.stderr)
        self.assertTrue(self.cli("validate")["valid"])
        self.assertEqual("current", r.inspect()["status"])
        self.assertEqual("held", r.record()["claim"])

    def test_torn_resource_publication_reopens_once(self):
        r = ResourceCase()
        r.root, r.seq = self.t.root, 0
        r.held()
        replace = os.replace
        for boundary, occurrence, roles in ((SEAL, 1, "ebcd"), (REGISTRY, 1, "abcd"),
                                            (SEAL, 2, "ebcd"), (PUBLIC, 1, "abcd")):
            with self.subTest(boundary=boundary, occurrence=occurrence):
                generation = r.inspect()["generation"]
                seen = 0

                def interrupted(src, dst):
                    nonlocal seen
                    if dst == self.t.root / boundary:
                        seen += 1
                        if seen == occurrence:
                            raise PermissionError("registry unavailable")
                    replace(src, dst)

                with patch("os.replace", side_effect=interrupted):
                    result = self.change(roles)
                self.assertEqual(("applied", "pending"), (result["status"], result["recovery_status"]))
                self.assertTrue(self.paths["reselection"].exists())
                self.assertTrue(self.cli("validate")["valid"])
                self.assertFalse(self.paths["reselection"].exists())
                self.assertEqual("current", r.inspect()["status"])
                self.assertEqual(generation + 1, r.inspect()["generation"])
                self.assertEqual("held", r.record()["claim"])

    def test_permission_failure_rolls_back_without_an_event(self):
        p = self.cli(*self.args())
        before = self.ledger()
        replace = os.replace
        marker = policy_marker(self.paths, self.t.plan["plan_id"])
        def fail_marker(src, dst):
            if dst == marker:
                raise PermissionError("marker unavailable")
            replace(src, dst)
        with patch("os.replace", side_effect=fail_marker), self.assertRaises(PyramidError):
            self.cli(*self.args(preview=p))
        self.assertEqual(before, self.ledger())
        self.assertTrue(self.cli("validate")["valid"])

    def without_folder_sync(self):
        sync = os.fsync

        def files_only(fd):
            if stat.S_ISDIR(os.fstat(fd).st_mode):
                raise OSError(errno.EINVAL, "Invalid argument")
            sync(fd)

        return patch("os.fsync", files_only)

    def test_resource_claims_need_folder_syncs_before_a_change_starts(self):
        r = ResourceCase()
        r.root, r.seq = self.t.root, 0
        r.held()
        args = self.args(preview=self.cli(*self.args()))
        before = self.ledger()
        with self.without_folder_sync():
            with self.assertRaisesRegex(PyramidError, "Invalid argument"):
                self.cli(*args)
            self.assertTrue(self.cli("validate")["valid"])
            self.assertFalse(self.paths["reselection"].exists())
        self.assertEqual(before, self.ledger())
        self.assertEqual("applied", self.cli(*args)["status"])
        self.assertEqual("current", r.inspect()["status"])

    def test_change_works_where_folders_cannot_be_synced(self):
        self.denied()
        with self.without_folder_sync():
            self.assertEqual("applied", self.change()["status"])
            self.assertFalse(self.paths["reselection"].exists())
            held = self.pending()
            self.assertEqual("waiting", held["status"])
            with patch.object(routing.runner, "run_worker", side_effect=answer) as provider:
                ready = self.pending("--node", NODE, "--retry-denied", held["hold_sha256"], "--approval-reference", "again")
                self.assertEqual("ready", ready["status"])
                provider.assert_called_once()

    def test_projection_failure_reports_already_committed(self):
        with patch("pyramid_plan_bundle.compile_project", side_effect=OSError("disk full")):
            result = self.change()
        self.assertEqual("applied", result["status"])
        self.assertEqual("pending", result["projection_status"])
        self.assertTrue(self.cli("validate")["valid"])

    def test_event_unreadable_after_head_still_reports_applied(self):
        args = self.args(preview=self.cli(*self.args()))
        old = set(self.paths["events"].glob("*.json"))
        replace, open_file = os.replace, Path.open
        committed = False

        def publish(src, dst):
            nonlocal committed
            replace(src, dst)
            if dst == self.paths["head"]:
                committed = True

        def fail_read(path, *a, **kw):
            if committed and path.parent == self.paths["events"] and path not in old:
                raise PermissionError("cannot re-read new event")
            return open_file(path, *a, **kw)

        with patch("os.replace", side_effect=publish), patch.object(Path, "open", fail_read):
            result = self.cli(*args)
        self.assertEqual("applied", result["status"])
        self.assertEqual(load_json(self.paths["head"])["event"]["id"], result["event"]["id"])
        self.assertTrue(self.cli("validate")["valid"])
        with self.assertRaisesRegex(PyramidError, "Stale"):
            self.cli(*args)
        self.assertEqual(1, len(set(self.paths["events"].glob("*.json")) - old))


CRASH = """
import os, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
import pyramid, pyramid_cli_models
pyramid_cli_models.available_models = lambda host, root: [dict(label=v, value=v) for v in 'abcde']
replace = os.replace
def interrupt(src, dst):
    path = Path(dst)
    name = 'marker' if path.name.startswith('intent-') else 'event' if path.parent.name == 'events' else path.stem
    if "before-" + name == sys.argv[2]:
        os._exit(73)
    replace(src, dst)
    if name == sys.argv[2]:
        os._exit(73)
os.replace = interrupt
pyramid.run(pyramid.build_parser().parse_args(sys.argv[3:]))
"""
