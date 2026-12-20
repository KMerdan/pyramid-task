"""A draft can advise an executor. Only the existing full flow can submit."""
import json
import unittest
from unittest.mock import patch

import jsonschema
import test_model_routing as routing
import pyramid_cli_models as models
from pyramid_disclosure import DRAFT_FIELDS, draft_context, local_count, redact
from pyramid_errors import PyramidError
from pyramid_files import load_json, write_json
from pyramid_model_receipts import verified_run
from pyramid_state import canonical_sha256


class DisclosureTests(unittest.TestCase):
    cli = routing.RoutingTests.cli
    worker = routing.RoutingTests.worker
    create = routing.RoutingTests.create
    context = routing.RoutingTests.context

    def setUp(self):
        routing.RoutingTests.setUp(self)
        self.create()
        self.node = "RESEARCH-101"
        self.cli("take", "--node", self.node, "--actor", "worker")
        self.common = ["--host", "codex", "--node", self.node, "--operation", "work", "--input", self.input]
        self.draft = ["--context-profile", "minimal", "--recipient", "provider.personal", "--data-class", "synthetic"]
        self.preview = self.files / "preview.json"
        self.consent = self.files / "local.json"
        self.use = ["--consent-file", self.consent]
        self.out = self.files / "proposal.json"
        self.reply = {"schema": "agent-result-v1", "task": self.node, "outcome": "implemented",
                      "continuation_notes": ["never forward draft notes"]}

    def validate(self, obj, name):
        jsonschema.validate(obj, load_json(routing.PLUGIN / "schemas" / (name + ".schema.json")))

    def mock_host(self, selected, prompt, cwd):
        self.prompt = prompt
        model = selected["model"]
        return json.dumps(self.reply), {"session": "s", "turn": "t", "requested": model, "effective": model}

    def preflight(self, *args):
        result = self.cli("models", "preflight", *self.common, *args)
        self.validate(result, "preflight")
        return result

    def stage(self, *args):
        return self.cli("models", "run", *self.common, *args, "--output", self.out)

    def decision(self, preview, choice):
        write_json(self.preview, preview)
        saved = self.cli("models", "consent", "--host", "codex", "--preview", self.preview,
                         "--decision", choice, "--reference", "message-42", *self.use)
        self.validate(saved, "consent")
        self.assertEqual(saved, load_json(self.consent))
        return saved

    def test_synthetic_draft_has_no_private_context_or_terminal_authority(self):
        self.worker({"continuation_notes": ["private prior result /Users/person/data.txt"]}, "work", self.node)
        before = self.paths["state"].read_bytes()
        self.input.write_text("Use a synthetic queue of size two.")
        with patch.object(models, "run_worker", side_effect=self.mock_host) as host:
            preview = self.preflight(*self.draft, "--show-prompt", "--context-bytes", "100")
            self.assertEqual(0, host.call_count)
            self.assertEqual("draft", preview["scope"])
            self.assertLessEqual(preview["context_bytes"], 100)
            self.assertNotIn("private prior result", json.dumps(preview))
            record = self.stage(*self.draft, "--expected-prompt-sha256", preview["prompt_sha256"])
            host.assert_called_once()
        self.assertEqual(preview["draft_prompt"], self.prompt)
        for value in ("RESEARCH-101", "GUARD-", "PLAN-001", "private prior", "last_handoff",
                      ".pyramid", "provider.personal", "/Users/", "agent-result-v1"):
            self.assertNotIn(value, self.prompt)
        memory = json.loads(self.prompt.split("Stage context:\n")[-1])
        self.validate(memory, "draft-context")
        self.assertEqual(canonical_sha256(memory), record["model_run"]["stage_context_sha256"])
        self.validate(record["model_run"], "model-run")
        proposal = load_json(self.out)
        self.validate(proposal, "draft")
        self.assertEqual(self.reply, proposal["proposal"])
        plan = load_json(self.paths["plan"])
        node = next(n for n in plan["nodes"] if n["id"] == self.node)
        for op in ("work", "audit"):
            for obj in (proposal, proposal["proposal"]):
                with self.assertRaises(PyramidError):
                    verified_run(self.paths, plan, op, obj, node, record["model_run"]["binding"]["guard"])
        self.assertEqual(before, self.paths["state"].read_bytes())
        self.assertNotIn("never forward", json.dumps(self.context("work", self.node)))

    def test_task_context_preserves_claim_fields_and_has_no_background(self):
        original = self.context("work", self.node)
        reduced = self.context("work", self.node, "--context-profile", "task")
        self.validate(reduced, "draft-context")
        self.assertEqual({k: original["task"][k] for k in DRAFT_FIELDS}, reduced["task"])
        self.assertFalse({"nodes", "intent", "decisions", "last_handoff", "worker_notes", "background"} & reduced.keys())
        for profile in ("task", "minimal"):
            for op in ("audit", "plan", "expand", "replan"):
                with self.assertRaisesRegex(PyramidError, "Drafts require"):
                    self.context(op, self.node, "--context-profile", profile)
            for op in ("review", "advise"):
                self.validate(self.context(op, self.node, "--context-profile", profile), "draft-context")
        self.assertEqual(original, self.context("work", self.node))

    def test_aliases_and_pinned_preview(self):
        self.input.write_text(f'Inspect "{self.root}/src/main.py" and "/Users/a/My Documents/sample.txt" '
                              r'with C:\Users\someone\data.txt and /private/tmp/trial.log')
        p = self.preflight(*self.draft, "--show-prompt")
        self.assertTrue(p["disclosure"]["draft_input_changed"])
        self.assertIn("[project]/src/main.py", p["draft_prompt"])
        self.assertNotIn("My Documents", p["draft_prompt"])
        self.assertNotIn("someone", p["draft_prompt"])
        self.assertEqual(0, p["disclosure"]["prompt_local_paths"])
        with patch.object(models, "run_worker", side_effect=self.mock_host) as host:
            with self.assertRaisesRegex(PyramidError, "Local paths"):
                self.stage(*self.draft)
            with self.assertRaisesRegex(PyramidError, "differs from"):
                self.stage(*self.draft, "--expected-prompt-sha256", "0" * 64)
            host.assert_not_called()
            self.stage(*self.draft, "--expected-prompt-sha256", p["prompt_sha256"])
            self.assertEqual(self.prompt, p["draft_prompt"])
        sample = r'let r = /[\\s\\S]/g, other = /\\b${method}\\b/;'
        self.assertEqual(sample, redact(sample, self.root))
        self.assertEqual(0, local_count(redact(r'file:///home/person/t \\network\share\doc', self.root)))
        packet = {"purpose": "read /home/a/test", "last_reopen": {"private": "local"}}
        compact = draft_context({"node": "X", "operation": "work", "role": "execute"}, packet,
                                "task", self.root, 1024)
        self.assertEqual("read [task-local-1]", compact["task"]["purpose"])

    def test_scope_match_cannot_follow_changed_recipient_classes_or_guard(self):
        original = self.preflight(*self.draft, *self.use)
        self.assertEqual("missing", original["disclosure"]["consent"])
        self.decision(original, "allow-scope")
        self.input.write_text("A second synthetic queue example.")
        changed = self.preflight(*self.draft, *self.use)
        self.assertNotEqual(original["prompt_sha256"], changed["prompt_sha256"])
        self.assertEqual("scope-match", changed["disclosure"]["consent"])
        with patch.object(models, "run_worker", side_effect=self.mock_host) as host:
            for override in (["--recipient", "other"], ["--data-class", "source"],
                             ["--context-profile", "task"], ["--context-profile", "full"]):
                with self.assertRaisesRegex(PyramidError, "scope-changed"):
                    self.stage(*self.draft, *self.use, *override)
            host.assert_not_called()
            self.stage(*self.draft, *self.use)
            self.assertNotIn("message-42", self.prompt)
            self.assertNotIn("provider.personal", self.prompt)
        self.cli("update", "--node", self.node, "--actor", "worker", "--status", "release")
        self.cli("take", "--node", self.node, "--actor", "another-worker")
        self.assertEqual("scope-changed", self.preflight(*self.draft, *self.use)["disclosure"]["consent"])

    def test_denial_revocation_and_full_stage_requirements(self):
        full = self.preflight("--recipient", "personal", "--data-class", "source")
        with self.assertRaisesRegex(PyramidError, "requires a draft"):
            self.decision(full, "allow-scope")
        with self.assertRaisesRegex(PyramidError, "Declare"):
            self.decision(self.preflight("--context-profile", "minimal"), "allow-scope")
        preview = self.preflight(*self.draft)
        with patch.object(models, "run_worker") as host:
            self.decision(preview, "allow-prompt")
            self.input.write_text("new material")
            with self.assertRaisesRegex(PyramidError, "prompt-changed"):
                self.stage(*self.draft, *self.use)
            for choice in ("revoked", "denied"):
                self.decision(preview, choice)
                with self.assertRaisesRegex(PyramidError, choice):
                    self.stage(*self.draft, *self.use)
            write_json(self.consent, {"broken": True})
            with self.assertRaisesRegex(PyramidError, "Invalid local"):
                self.stage(*self.draft, *self.use)
            with self.assertRaisesRegex(PyramidError, "outside the project"):
                self.preflight(*self.draft, "--consent-file", self.root / "injected")
            host.assert_not_called()

    def test_context_request_and_stale_binding_never_publish_or_retry(self):
        self.reply = {"status": "needs_context", "source": "private"}
        with patch.object(models, "run_worker", side_effect=self.mock_host) as host:
            with self.assertRaisesRegex(PyramidError, "No retry"):
                self.stage(*self.draft)
            host.assert_called_once()
        self.assertFalse(self.out.exists())
        self.reply = {"draft": "ready"}
        def stale(*args):
            self.cli("update", "--node", self.node, "--actor", "worker", "--status", "release")
            return self.mock_host(*args)
        with patch.object(models, "run_worker", side_effect=stale):
            with self.assertRaises(PyramidError):
                self.stage(*self.draft)
        self.assertFalse(self.out.exists())
