"""Check decisions across entry points, providers, plan changes and process exits.

Each simulated inference is counted where the provider would receive it.
"""
import io
import json
import os
import random
import re
import shutil
import subprocess
import sys
import time
import unittest
from contextlib import contextmanager
from datetime import datetime, timedelta
from itertools import combinations_with_replacement, product
from pathlib import Path
from unittest.mock import patch

import jsonschema
import test_model_routing as routing
import test_reselection_workflows as flows
import pyramid_check_holds
import pyramid_check_legacy
import pyramid_files
import pyramid_model_receipts
import pyramid_storage
from pyramid_errors import PyramidError
from pyramid_files import load_json, project_paths, write_json
from pyramid_interruptions import interruption
from pyramid_model_receipts import receipt_path
from pyramid_stage_context import DEFAULT_CONTEXT_BYTES, budget_report, encode_context
from pyramid_state import canonical_sha256
from pyramid_verification import MAX_OBSERVATION_ARTIFACTS
from test_reselection_workflows import NODE, SIBLING, answer

ENTRIES = ("automatic", "direct")
# A receipt of 5.4 names the version that the Check got. For one of 5.3 something else must prove it.
OUTDATED = "has changed since this Check was sent|Nothing proves that this result concerns"
OUTCOME, GATE = "OUTCOME-010", "GATE-290"
REFUSALS = {"approval denied": "denied",
            "approval denied: private source disclosure": "disclosure",
            "approval denied: missing evidence proof": "proof",
            "approval denied: destructive action side-effect": "side-effect",
            "cyberPolicy": "policy"}


def sections(prompt):
    return json.loads(prompt.split("\nStage context:\n")[-1])


def asks_for(key, reply=answer):
    """Ask for one field of the first record that the packet only references. Reply once it was supplied."""
    def worker(binding, prompt, project):
        memory = sections(prompt)
        if "resolved_context" in memory:
            return reply(binding, prompt, project)
        entry = next(e for e in memory["background"] if "value" not in e and "value_from" not in e)
        _, observed = answer(binding, prompt, project)
        return json.dumps({"status": "needs_context", **entry, "key": key}), dict(observed, session="first")
    return worker


wants_context = asks_for("claim")


def damaged_requests(saved):
    """Valid JSON that does not tell what the worker asked for."""
    request, known = saved["request"], {key: saved[key] for key in ("base_context_sha256", "observation")}
    requests = (None, {}, 5, "text", [], {**request, "source": ["x"]}, {**request, "key": 5}, {**request, "sha256": None})
    return (None, {}, 5, "text", ["x"], {"request": request}, known, *({**known, "request": other} for other in requests))


def needs_proof(binding, prompt, project):
    """Fail for a missing proof. It asks for fresh evidence, not for rework."""
    artifact, observed = answer(binding, prompt, project)
    gap = {"id": "link", "result": "failed", "failure_class": "proof_gap", "evidence": ["unbound"], "source": "check",
           "criterion": sections(prompt)["task"]["acceptance_criteria"][0]["id"], "resume_when": "bind receipt",
           "missing_facts": ["digest"]}
    return json.dumps({**json.loads(artifact), "result": "fail", "checks": [gap], "recommended_action": "block"}), observed


def finds_a_defect(binding, prompt, project):
    """Fail in a way that only rework can resolve."""
    text, observed = needs_proof(binding, prompt, project)
    return text.replace("proof_gap", "implementation_defect"), observed


class LastWeek(datetime):
    @classmethod
    def now(cls, tz=None):
        return datetime.now(tz) - timedelta(days=7)


def last_week():
    """Events recorded in this context are a week old."""
    return patch.dict(pyramid_files.utc_now.__kwdefaults__, clock=LastWeek)


def supplies_proof(binding, prompt, project):
    """Pass, and account for the proof that was missing."""
    text, observed = answer(binding, prompt, project)
    return text.replace('"id": "check"', '"id": "link"'), observed


class Host:
    """The provider as seen from both entry points. A string reply is a host error."""

    def __init__(self, replies):
        self.replies, self.sent = list(replies), []

    def __call__(self, binding, prompt, project):
        self.sent.append((binding, prompt))
        reply = self.replies.pop(0) if self.replies else answer
        if isinstance(reply, str):
            raise PyramidError(reply)
        return reply(binding, prompt, project)

    @property
    def nodes(self):
        return [binding["node"] for binding, _ in self.sent]


class NoHost(BaseException):
    """A scan reports every `Exception` as the problem of one node. This one must reach the test."""


class CheckCase(flows.WorkflowCase):
    copies = 0

    def setUp(self):
        super().setUp()
        # A test that forgets its host must fail instead of starting the installed CLI.
        for module in (routing.runner, routing.models):
            guard = patch.object(module, "run_worker", side_effect=NoHost("no simulated host"))
            guard.start()
            self.addCleanup(guard.stop)

    @contextmanager
    def host(self, *replies):
        host = Host(replies)
        with patch.object(routing.runner, "run_worker", host), patch.object(routing.models, "run_worker", host):
            yield host

    def cases(self, values):
        """Run every case on its own copy of the project."""
        source = self.t.root
        for value in values:
            type(self).copies += 1
            self.use(Path(shutil.copytree(source, self.t.files / f"case-{self.copies}")))
            yield value
        self.use(source)

    def use(self, root):
        self.t.root = root
        self.t.paths = self.paths = project_paths(root)

    def main(self, *args):
        """The exact JSON and exit status a coordinating client receives."""
        output = io.StringIO()
        argv = ["pyramid", *map(str, args), "--project", str(self.t.root), "--json"]
        with patch.object(sys, "argv", argv), patch.object(sys, "stdout", output), \
                patch.dict(os.environ, PYRAMID_USAGE="off"):
            code = routing.pyramid.main()
        return code, json.loads(output.getvalue())

    def direct(self, *flags, host="codex", node=NODE, instructions=None):
        self.t.count += 1
        output = self.t.files / f"direct-{self.t.count}.json"
        return self.main("models", "run", "--host", host, "--operation", "audit", "--node", node,
                         "--input", instructions or self.t.input, "--output", output, *flags)[1]

    def attempt(self, entry, *flags, host="codex", node=NODE):
        """Use one entry point for one task and return its machine-readable outcome."""
        if entry == "direct":
            return self.direct(*flags, host=host, node=node)
        data = self.main("models", "pending-checks", "--host", host, "--node", node, *flags)[1]
        return data["stage_checks"][0] if "stage_checks" in data else data

    def approval(self, held, reference="decision"):
        return "--retry-denied", held["hold_sha256"], "--approval-reference", reference

    def implement(self, reply="offline"):
        with self.host(reply):
            self.submit(self.work())

    def refuse(self, reply="approval denied"):
        with self.host(reply) as host:
            self.submit(self.work())
            self.assertEqual([NODE], host.nodes)

    def pass_sibling(self, host="codex"):
        """An unrelated accepted audit sweeps every pending Check."""
        check, = self.submit(self.work(SIBLING, host), SIBLING)["stage_checks"]
        return self.accept(SIBLING, check)

    def cover(self):
        """Pass all the work below the gate."""
        for node in (NODE, SIBLING, "TASK-201"):
            with self.host():
                self.accept(node, self.implemented(node))

    def implemented(self, node, host="codex"):
        """Implement one node and return the report of its automatic Check."""
        return next(c for c in self.submit(self.work(node, host), node)["stage_checks"] if c["node"] == node)

    def accept(self, node, check, result="pass"):
        return self.cli("audit", "--node", node, "--actor", "checker", "--result", result, "--evidence",
                        check["output"], "--expected-guard", check["model_run"]["binding"]["guard"])

    def reopen(self, node=NODE):
        self.cli("reopen", "--node", node, "--actor", "owner", "--reason", "rework")

    def replan(self, node=SIBLING, host="codex", change=None):
        """Retitle one node, or apply another change. The original task keeps its implementation event."""
        plan = load_json(self.paths["plan"])
        plan["revision"] += 1
        next(n for n in plan["nodes"] if n["id"] == node)["title"] += " again"
        if change:
            change(plan)
        out = self.t.worker(plan, "replan", host=host)[0]
        self.cli("replan", "--plan", out, "--actor", "planner", "--reason", "unrelated", "--apply")

    def amend(self, node=SIBLING):
        """Claim one task and give it one more context file. That starts a new plan revision."""
        self.cli("take", "--node", node, "--actor", "worker")
        (self.t.root / "notes.txt").write_text("context")
        proposal = self.t.files / "amendment.json"
        write_json(proposal, {"schema": "pyramid-amendment-v1", "task": node, "reason": "needed context",
                              "add_write_paths": [], "add_context_paths": ["notes.txt"],
                              "boundary_review": "No change of authority."})
        token = self.cli("amend", "--proposal", proposal, "--actor", "worker", "--preview")["amendment_id"]
        self.cli("amend", "--proposal", proposal, "--actor", "worker", "--apply", "--expected-amendment", token)

    def archive(self):
        return self.cli("archive", "--actor", "owner", "--reason", "save")["archive_id"]

    def restore(self, archive):
        self.cli("restore", "--archive", archive, "--actor", "owner", "--reason", "resume")

    def next_intent(self):
        archive = self.archive()
        out = self.t.worker(dict(self.t.plan, plan_id="PLAN-002"), "plan")[0]
        command = ("new-intent", "--plan", out, "--actor", "owner", "--reason", "next")
        preview = self.cli(*command, "--preview")
        self.cli(*command, "--apply", "--approved-by", "owner", "--approval-reference", "review",
                 "--approved-new-intent-sha256", preview["new_intent_sha256"])
        return archive

    def held(self, host="codex", roles="ebcd"):
        return self.cli(*self.args(roles, host))["orphaned"]["held_checks"]

    def hold(self, host="codex", node=NODE):
        """The outstanding stop of one task. The preview never sends or writes."""
        roles = "ebcd" if host == "codex" else ("fable", "opus", "opus", "fable")
        if load_json(self.paths["plan"])["model_policy"]["roles"]["plan"] == roles[0] == "e":
            roles = "abcd"
        return next((h for h in self.cli(*self.args(roles, host))["holds"] if h["node"] == node), None)

    def preflight(self, *flags):
        return self.cli("models", "preflight", "--host", "codex", "--operation", "audit", "--node", NODE,
                        "--input", self.t.input, *flags)

    def consent(self):
        """Preview the next request and record the owner's decision for exactly that prompt."""
        self.t.count += 1
        saved, decision = (self.t.files / f"{name}-{self.t.count}.json" for name in ("preview", "consent"))
        declared = ("--recipient", "fixture", "--data-class", "synthetic")
        preview = self.preflight(*declared)
        write_json(saved, preview)
        self.cli("models", "consent", "--host", "codex", "--preview", saved, "--decision", "allow-prompt",
                 "--reference", "owner", "--consent-file", decision)
        return preview, (*declared, "--consent-file", decision)

    @contextmanager
    def older_runtime(self):
        """5.3 starts no selection generation on restore and leaves its records where they are."""
        identity = pyramid_storage.canonical_context_id

        def without_generation(plan, state):
            state.pop("selection_generation", None)
            return identity(plan, state)

        with patch.object(pyramid_storage, "canonical_context_id", without_generation), \
                patch.object(pyramid_check_holds, "keep_older_holds"):
            yield

    def as_older_record(self, node=NODE):
        """Store the current stop as 5.3 does, under the digest of its whole binding."""
        binding, _ = routing.runner.active_binding(self.t.root, "audit", node, 49152)
        binding.pop("selection_generation", None)
        record, = self.records().values()
        for path in self.folder.glob("*.hold.*"):
            path.unlink()
        older = self.folder / (canonical_sha256(binding) + ".hold.json")
        write_json(older, {k: record[k] for k in ("schema", "category", "next_action", "automatic_retry",
                                                  "authorizes_action")})
        return older

    def receipt(self, run):
        return receipt_path(self.paths, run["binding"], run["output_sha256"])

    def as_5_3_receipt(self, run):
        """5.3 saves neither the audited version nor the failed checks."""
        path = self.receipt(run)
        write_json(path, {key: value for key, value in load_json(path).items()
                          if key not in ("audited_sha256", "failed_checks")})

    def submit_before_upgrade(self, node, check, verdict="pass"):
        """5.3 accepted the verified output without a version check. Only the fixture runs that old submission."""
        with patch.object(pyramid_check_legacy.Ledger, "proves", return_value=True):
            return self.accept(node, check, verdict)

    def lose_owners(self, how):
        owners = self.folder / pyramid_check_holds.OWNERS
        if how == "lost":
            owners.unlink(missing_ok=True)
        elif how == "damaged":
            owners.write_text("{")

    def schema(self, name):
        return load_json(routing.PLUGIN / f"schemas/{name}.schema.json")

    @property
    def folder(self):
        return self.paths["meta"] / "model-runs/checks"

    def records(self):
        return {p.name: load_json(p) for p in self.folder.glob("*.hold.*")}

    @contextmanager
    def in_use(self, suffix):
        """These files can be read, but not removed."""
        unlink = Path.unlink

        def locked(path, *args, **kwargs):
            if path.name.endswith(suffix):
                raise PermissionError("in use")
            return unlink(path, *args, **kwargs)

        with patch.object(Path, "unlink", locked):
            yield

    def assert_blocked(self, host="codex", node=NODE):
        """Neither entry sends without a decision. One current decision sends once."""
        for entry in self.cases(ENTRIES):
            with self.host() as provider:
                self.main("models", "pending-checks", "--host", host)
                for attempt in (entry, *ENTRIES):
                    self.attempt(attempt, host=host, node=node)
                self.assertNotIn(node, provider.nodes, f"unapproved send from {entry}")
                sent = len(provider.sent)
                self.attempt(entry, *self.approval(self.hold(host, node)), host=host, node=node)
                self.assertEqual([node], provider.nodes[sent:])


class Decisions(CheckCase):
    def test_verified_candidate_stays_visible_behind_a_later_stop(self):
        """Another audit can stop. The candidate that is already complete needs no second request."""
        self.implement()
        missing = ("--consent-file", self.t.files / "missing.json", "--recipient", "fixture", "--data-class", "synthetic")
        later = {"no consent": missing, "approval request timed out": (), "approval denied": (), "offline": ()}
        for first, (reply, flags) in self.cases(product(ENTRIES, later.items())):
            with self.subTest(first=first, later=reply):
                with self.host():
                    self.attempt(first)
                with self.host(reply) as host:
                    stopped = self.direct(*flags)
                    sent = len(host.sent)
                    for scope in ((), ("--node", NODE)):
                        code, data = self.main("models", "pending-checks", "--host", "codex", *scope)
                        jsonschema.validate(data["stage_checks"], self.schema("stage-checks"))
                        check, = data["stage_checks"]
                        self.assertEqual((0, "ready"), (code, check["status"]))
                        self.assertEqual(stopped.get("hold_sha256"), check.get("hold_sha256"))
                    self.assertEqual(sent, len(host.sent), "a completed Check was sent again")
                    self.assertEqual("pass", self.accept(NODE, check)["status"])

    def test_completed_audit_counts_when_its_marker_cannot_be_removed(self):
        self.implement()
        for refused, entry in self.cases(product((False, True), ENTRIES)):
            with self.subTest(refused=refused, entry=entry):
                if refused:
                    with self.host("approval denied"):
                        self.attempt("automatic")
                flags = self.approval(self.hold()) if refused else ()
                with self.host() as host:
                    with self.in_use(".hold.pending"):
                        report = self.attempt(entry, *flags)
                    self.assertTrue(Path(report["output"]).is_file())
                    self.assertIn("in use", report["reason"])
                    if entry == "automatic":
                        jsonschema.validate([report], self.schema("stage-checks"))
                    for scope in ((), ("--node", NODE)):
                        check = self.pending(*scope)
                        self.assertEqual(("ready", report["hold_sha256"]), (check["status"], check["hold_sha256"]))
                    self.assertEqual([NODE], host.nodes)

    def test_completed_audit_closes_a_proof_gap_without_another_request(self):
        with self.host(needs_proof):
            gap, = self.submit(self.work())["stage_checks"]
        self.accept(NODE, gap, "fail")
        with self.host(supplies_proof) as host:
            self.assertEqual("waiting", self.pending()["status"])
            self.direct()
            swept, = self.pass_sibling()["stage_checks"]
            self.assertEqual(("ready", [NODE, SIBLING]), (swept["status"], host.nodes))
            self.assertEqual("pass", self.accept(NODE, swept)["status"])

    def test_every_scan_reports_the_saved_stop(self):
        """Another blocker hides neither a refusal nor the token for its decision."""

        def small_packet():
            self.refuse()
            return NODE, "Stage context requires", ("--context-bytes", 500)

        def proof_gap():
            with self.host(needs_proof):
                gap, = self.submit(self.work())["stage_checks"]
            self.accept(NODE, gap, "fail")
            with self.host("approval denied"):
                self.direct()
            return NODE, "fresh evidence", ()

        def prerequisite():
            for node in (NODE, SIBLING):
                with self.host():
                    self.accept(node, self.submit(self.work(node), node)["stage_checks"][0])
            with self.host("approval denied"):
                self.submit(self.work("TASK-201"), "TASK-201")
            self.reopen(SIBLING)
            return "TASK-201", SIBLING, ()

        for blocker in self.cases((small_packet, proof_gap, prerequisite)):
            with self.subTest(blocker=blocker.__name__):
                node, reason, flags = blocker()
                with self.host() as host:
                    token = self.direct(node=node)["hold_sha256"]
                    for scope in ((), ("--node", node)):
                        code, data = self.main("models", "pending-checks", "--host", "codex", *scope, *flags)
                        jsonschema.validate(data["stage_checks"], self.schema("stage-checks"))
                        check = next(c for c in data["stage_checks"] if c["node"] == node)
                        self.assertEqual((1, "waiting", token), (code, check["status"], check.get("hold_sha256")))
                        self.assertTrue(check["interruption"]["denied"])
                        self.assertIn(reason, " ".join(check["blockers"]))
                    self.assertEqual([], host.nodes)

    def test_damaged_record_waits_for_a_decision(self):
        """Nobody can tell what it said. It counts as a refusal, and the owner can decide."""
        self.refuse()
        half = json.dumps({**interruption("denied", True), "hold_id": "\ud800"}).encode()
        contents = (b"", b"{", b"[]", b"\xff", b'{"category": "denied"}', b"[" * 100_000, half)
        for suffix, content in self.cases(product((".json", ".pending"), contents)):
            with self.subTest(suffix=suffix, content=content[:20]), self.host() as host:
                hold, = self.folder.glob("*.hold.json")
                damaged = hold.with_suffix(suffix)
                damaged.write_bytes(content)
                self.assertEqual(1, self.held())
                self.preflight()
                for entry in ENTRIES:
                    self.assertIn(damaged.name, json.dumps(self.attempt(entry)))
                self.assertEqual([], host.nodes)
                self.assert_blocked()
                # A result answers one request. It does not settle what the record said.
                self.direct(*self.approval(self.hold()))
                self.replan()
                self.assertEqual(1, self.held())

    def test_damaged_candidate_or_receipt_is_checked_again(self):
        """Neither proves a Check any more. The report names the file. Accepting other work must not fail because of it."""
        self.implement()
        contents = (b"", b"{", b"\xff", b'{"a": ' + b"9" * 5000 + b"}", b"[" * 100_000, b'{"a": "\\ud800"}')
        damages = *product(("candidate", "receipt"), contents), ("candidate", b'{"a": 1}'), ("receipt", b"{}"), ("receipt", None)
        for entry, (file, content) in self.cases(product(ENTRIES, damages)):
            with self.subTest(entry=entry, file=file, content=str(content)[:20]), self.host() as host:
                run = self.attempt(entry)["model_run"]
                candidate = Path(self.pending()["output"])
                damaged = candidate if file == "candidate" else self.receipt(run)
                damaged.unlink() if content is None else damaged.write_bytes(content)
                check, = self.pass_sibling()["stage_checks"]
                self.assertEqual(("ready", [NODE, SIBLING, NODE]), (check["status"], host.nodes))
                for name in (damaged.name, candidate.name):
                    self.assertIn(name, check["reason"])
                jsonschema.validate([check], self.schema("stage-checks"))
                # An automatic Check never replaces the file of a direct audit.
                stays = entry == "direct" and file == "candidate" and content != b'{"a": 1}'
                self.assertEqual(stays, damaged.name in self.pending().get("reason", ""))
                self.assertEqual([NODE, SIBLING, NODE], host.nodes)

    def test_damaged_receipt_is_not_reported_as_rework(self):
        """The message names the file that nobody can rely on. A new Check replaces it."""
        with self.host():
            check = self.submit(self.work())["stage_checks"][0]
        run = check["model_run"]
        path = self.receipt(run).relative_to(self.t.root)
        damages = ({"audited_sha256": "xyz"}, {"audited_sha256": 5}, {"audited_sha256": run["audited_sha256"][:-1]},
                   {"failed_checks": "none"}, {"continuation_notes": "none"}, {"observation": None}, {"binding": {}})
        for damage in self.cases(damages):
            with self.subTest(**damage), self.host() as host:
                write_json(self.t.root / path, {**run, **damage})
                before = self.ledger()
                with self.assertRaisesRegex(PyramidError, f"(receipt|observation).*{path.name}"):
                    self.accept(NODE, check)
                self.assertEqual(before, self.ledger())
                again = self.pending()
                self.assertEqual(("ready", [NODE], True), (again["status"], host.nodes, path.name in again["reason"]))
                self.assertEqual("pass", self.accept(NODE, again)["status"])

    def test_malformed_answer_is_invalid_output(self):
        """JSON can contain half a character or 1,000 nested lists, but no file and no digest can. The next request
        needs no decision."""
        self.implement()
        lists = dict.fromkeys(("impact_ids", "inspection_ids", "finding_ids", "limitations", "scope_review"), [])
        contents = (r'"continuation_notes": ["\ud83d"]', '"continuation_notes": ["\ud83d"]',
                    f'"assurance": {json.dumps(lists)}',
                    *(f'"extra": {"[" * levels}{"]" * levels}' for levels in (101, 990, 5000, 200_000)))
        for entry, content in self.cases(product(ENTRIES, contents)):
            def malformed(*request):
                text, observed = answer(*request)
                return f"{text[:-1]}, {content}}}", observed

            with self.subTest(entry=entry, content=ascii(content[:40]), size=len(content)), self.host(malformed) as host:
                self.assertRegex(json.dumps(self.attempt(entry)), "Worker output|Invalid audit output")
                self.assertEqual({}, self.records())
                self.assertIn("model_run", self.attempt(entry))
                self.assertEqual([NODE] * 2, host.nodes)

    def test_unexpected_error_of_the_host_leaves_the_outcome_open(self):
        """Nobody knows then whether the request ran. The report names the stop that the owner has to decide on."""
        self.implement()
        for entry in self.cases(ENTRIES):
            def fail(*_):
                raise KeyError("thread")

            with self.subTest(entry=entry), self.host(fail) as host:
                report = self.attempt(entry)
                self.assertIn("KeyError", json.dumps(report))
                self.assertEqual(("unconfirmed", self.hold()["hold_sha256"]),
                                 (report["interruption"]["category"], report["hold_sha256"]))
                self.assert_blocked()
                self.assertEqual([NODE], host.nodes)
                self.attempt(entry, *self.approval(report))
                self.assertEqual(("ready", [NODE] * 2), (self.pending()["status"], host.nodes))

    def test_unexpected_error_of_one_task_stops_no_other(self):
        """Whatever a saved file contains, another task still gets its Check and the update stays accepted."""
        self.implement()
        run_check = routing.runner.run_check

        def fail(paths, plan_id, policy, node, *args, **kwargs):
            if node == NODE:
                raise KeyError("target")
            return run_check(paths, plan_id, policy, node, *args, **kwargs)

        with self.host("offline"):
            self.submit(self.work(SIBLING), SIBLING)
        with patch.object(routing.runner, "run_check", fail), self.host() as host:
            reports = self.main("models", "pending-checks", "--host", "codex")[1]["stage_checks"]
            jsonschema.validate(reports, self.schema("stage-checks"))
            self.assertEqual({NODE: ("retryable", "KeyError: 'target'"), SIBLING: ("ready", None)},
                             {entry["node"]: (entry["status"], entry.get("reason")) for entry in reports})
            self.assertEqual([SIBLING], host.nodes)
        self.reopen(SIBLING)
        with patch.object(routing.runner, "pending_checks", side_effect=KeyError("plan")):
            report, = self.submit(self.work(SIBLING), SIBLING)["stage_checks"]
        jsonschema.validate([report], self.schema("stage-checks"))
        self.assertEqual("KeyError: 'plan'", report["reason"])
        self.assertEqual("implemented", load_json(self.paths["state"])["nodes"][SIBLING]["execution"])

    def test_every_scan_names_a_damaged_record(self):
        """A completed Check, a proof gap or a small budget does not hide which file to inspect."""

        def completed():
            self.implement()
            with self.host(answer, "approval denied"):
                self.direct()
                self.direct()
            return "ready", ()

        def proof_gap():
            with self.host(needs_proof):
                self.accept(NODE, self.implemented(NODE), "fail")
            with self.host("approval denied"):
                self.direct()
            return "waiting", ()

        def small_packet():
            self.refuse()
            return "waiting", ("--context-bytes", 500)

        for case in self.cases((completed, proof_gap, small_packet)):
            with self.subTest(case=case.__name__), self.host() as host:
                status, flags = case()
                sent = len(host.sent)
                record, = self.folder.glob("*.hold.json")
                record.write_text("{")
                for scope in ((), ("--node", NODE)):
                    data = self.main("models", "pending-checks", "--host", "codex", *scope, *flags)[1]["stage_checks"]
                    jsonschema.validate(data, self.schema("stage-checks"))
                    self.assertEqual(status, data[0]["status"])
                    self.assertIn(record.name, json.dumps(data))
                self.assertEqual(sent, len(host.sent))

    def test_damaged_outcome_record_stops_only_that_outcome(self):
        for later_intent in self.cases((False, True)):
            with self.subTest(later_intent=later_intent):
                self.implement()
                with self.host("approval denied"):
                    self.direct(node=OUTCOME)
                record, = self.folder.glob("*.hold.json")
                if later_intent:
                    self.next_intent()
                    self.implement()
                record.write_text("{")
                with self.host() as host:
                    self.assertEqual("ready", self.pending()["status"])
                    self.direct(node=OUTCOME)
                    self.assertEqual([NODE, OUTCOME] if later_intent else [NODE], host.nodes)

    def test_refusal_with_a_reason_needs_the_same_decision_everywhere(self):
        self.implement()
        for (message, category), first in self.cases([(r, e) for r in REFUSALS.items() for e in ENTRIES]):
            with self.subTest(message=message, first=first):
                with self.host(message) as host:
                    self.assertEqual(category, self.attempt(first)["interruption"]["category"])
                    self.assertEqual([NODE], host.nodes)
                with self.host() as host:
                    for provider in ("codex", "claude"):
                        if provider == "claude":
                            self.move()
                        for second in ENTRIES:
                            stopped = self.attempt(second, host=provider)
                            self.assertEqual([], host.nodes, f"{second} on {provider}")
                            self.assertEqual(category, stopped["interruption"]["category"])
                    self.attempt("direct", *self.approval(self.pending(host="claude")), host="claude")
                    self.assertEqual([NODE], host.nodes)

    def test_local_stop_can_be_corrected_and_approved_again(self):
        self.refuse()
        oversized = self.t.files / "oversized.json"
        write_json(oversized, {"proofs": [{"run": {"observations": [
            {"artifacts": ["file"] * (MAX_OBSERVATION_ARTIFACTS + 1)}]}}]})
        for category in self.cases(("disclosure", "proof")):
            with self.subTest(category=category), self.host() as host:
                _, flags = self.consent()
                if category == "disclosure":
                    self.restore(self.archive())
                spent = self.approval(self.pending())
                wrong = {"instructions": oversized} if category == "proof" else {}
                stopped = self.direct(*spent, *(() if wrong else flags), **wrong)
                self.assertEqual((category, []), (stopped["interruption"]["category"], host.nodes))
                _, flags = self.consent()
                held = self.pending()
                self.assertEqual((category, "waiting"), (held["interruption"]["category"], held["status"]))
                for old in (spent, ()):
                    self.assertFalse(self.direct(*old, *flags).get("output"))
                self.assertEqual([], host.nodes)
                self.assertTrue(self.direct(*self.approval(held, "corrected"), *flags).get("output"))
                self.assertEqual([NODE], host.nodes)

    def test_reported_interruption_matches_the_saved_record(self):
        self.implement()
        replace = os.replace

        def fail_hold(src, dst):
            if str(dst).endswith(".hold.json"):
                raise PermissionError("cannot save denial")
            replace(src, dst)

        with self.host("approval denied") as host, patch("os.replace", side_effect=fail_hold):
            reports = [self.direct()]
            self.assertEqual([NODE], host.nodes)
        with self.host() as host:
            reports += [self.attempt("automatic"), self.direct(), self.attempt("automatic")]
            self.assertEqual([], host.nodes)
        self.assertEqual({"unconfirmed"}, {r["category"] for r in self.records().values()})
        self.assertEqual(["unconfirmed"] * 4, [r["interruption"]["category"] for r in reports])
        self.assertEqual(1, len({r.get("hold_sha256") for r in reports}))
        for report in reports:
            jsonschema.validate(report["interruption"], self.schema("interruption"))

    def test_refused_outcome_audit_needs_a_decision_for_the_whole_plan(self):
        """An outcome has no implementation event. No change to the work it covers releases it."""
        for node in (NODE, SIBLING):
            with self.host("offline"):
                self.submit(self.work(node), node)
        with self.host("approval denied") as host:
            self.direct(node=OUTCOME)
            self.assertEqual([OUTCOME], host.nodes)

        def replace_latest_work(plan):
            old = next(n for n in plan["nodes"] if n["id"] == SIBLING)
            plan["nodes"].append(json.loads(json.dumps(old).replace("-102", "-103")))
            old["selection"] = "superseded"
            for edge in plan["edges"]:
                edge.update({end: "CONTRACT-103" for end in ("from", "to") if edge[end] == SIBLING})

        changes = {"replan": self.replan, "restore": lambda: self.restore(self.archive()),
                   "covered work replaced": lambda: self.replan(OUTCOME, change=replace_latest_work),
                   "covered work implemented again": lambda: (self.reopen(), self.implement())}
        for name in self.cases(changes):
            with self.subTest(change=name):
                changes[name]()
                with self.host() as host:
                    stopped = self.direct(node=OUTCOME)
                    self.assertEqual([], host.nodes)
                    self.assertTrue(self.direct(*self.approval(stopped), node=OUTCOME).get("output"))
                    self.direct(node=OUTCOME)
                    self.assertEqual([OUTCOME], host.nodes)

    def test_one_decision_covers_one_request_whatever_the_dispatcher_does(self):
        self.refuse()

        def send_twice(paths, operation, nid, budget, binding, *_, worker, **kwargs):
            for prompt in ("first", "second"):
                worker(binding, prompt, paths["root"])

        for entry in self.cases(ENTRIES):
            with self.subTest(entry=entry), self.host() as host, \
                    patch.object(routing.runner, "dispatch_stage", send_twice):
                self.attempt(entry, *self.approval(self.hold()))
                self.assertEqual(["first"], [prompt for _, prompt in host.sent])

    def test_new_implementation_starts_without_the_earlier_refusal(self):
        self.refuse()
        self.reopen()
        with self.host() as host:
            check, = self.submit(self.work())["stage_checks"]
            self.assertEqual(("ready", [NODE]), (check["status"], host.nodes))
            self.assertIsNone(self.hold())

    def test_failed_export_keeps_the_candidate_without_another_request(self):
        self.refuse()
        output = self.t.files / f"direct-{self.t.count + 1}.json"

        def answer_late(*request):
            output.write_text("written by another process")
            return answer(*request)

        with self.host(answer_late) as host:
            report = self.direct(*self.approval(self.pending()))
            ready = self.pending()
            self.assertEqual(("ready", [NODE]), (ready["status"], host.nodes))
            self.assertIn(ready["output"], report["error"])
            self.assertEqual("written by another process", output.read_text())


class Gates(CheckCase):
    """The binding of a gate covers only the work below it, so its versions share one binding."""

    def setUp(self):
        super().setUp()
        self.cover()

    def test_every_version_of_a_gate_gets_its_own_check(self):
        """However the last result was obtained, it says nothing about the next version."""

        def first(entry, reply, stop="offline"):
            with self.host(stop):
                held = self.implemented(GATE)
            flags = self.approval(held) if "hold_sha256" in held and held["interruption"]["denied"] else ()
            with self.host(reply) as host:
                check = self.attempt(entry, *flags, node=GATE)
                self.assertEqual([GATE], host.nodes)
            return check

        def scanned():
            with self.host():
                self.implemented(GATE)

        def rejected():
            self.accept(GATE, first("direct", finds_a_defect), "fail")

        def before_the_work():
            with self.host(finds_a_defect):
                self.accept(GATE, self.direct(node=GATE), "fail")

        histories = {
            "scan": scanned, "audited": lambda: first("direct", answer), "audited and rejected": rejected,
            "approved scan": lambda: first("automatic", answer, "approval denied"),
            "approved audit": lambda: first("direct", answer, "approval denied"),
            "timeout followed up": lambda: first("automatic", answer, "approval request timed out"),
            "rejected before the work": before_the_work}
        for name in self.cases(histories):
            with self.subTest(first=name):
                histories[name]()
                if load_json(self.paths["state"])["nodes"][GATE]["execution"] == "implemented":
                    self.reopen(GATE)
                with self.host(supplies_proof) as host:
                    check = self.implemented(GATE)
                    self.assertEqual(("ready", [GATE]), (check["status"], host.nodes))
                    self.assertEqual("pass", self.accept(GATE, check)["status"])

    def test_result_is_accepted_only_for_the_version_that_it_audited(self):
        """The guard does not tell the versions apart. Not even a missing or failed new Check brings the old result back."""
        with self.host("offline"):
            self.implemented(GATE)
        verdicts = {"pass": supplies_proof, "fail": finds_a_defect}
        cases = product(ENTRIES, verdicts, (False, True), (False, True), ("offline", "other verdict"))
        for entry, first, older, submitted, reply in self.cases(cases):
            with self.subTest(entry=entry, first=first, older=older, submitted=submitted, new=reply):
                with self.host(verdicts[first]):
                    earlier = self.attempt(entry, node=GATE)
                if older:
                    self.as_5_3_receipt(earlier["model_run"])
                if submitted:
                    self.accept(GATE, earlier, first)
                if not submitted or first == "pass":
                    self.reopen(GATE)
                second = {"pass": "fail", "fail": "pass"}[first]
                with self.host("offline" if reply == "offline" else verdicts[second]) as host:
                    current = self.implemented(GATE)
                    self.assertEqual([GATE], host.nodes)
                before = self.ledger()
                with self.assertRaisesRegex(PyramidError, OUTDATED):
                    self.accept(GATE, earlier, first)
                self.assertEqual(before, self.ledger())
                self.assertEqual("pending", load_json(self.paths["state"])["nodes"][GATE]["verification"])
                self.assertEqual(earlier["model_run"]["output_sha256"],
                                 canonical_sha256(load_json(Path(earlier["output"]))))
                if reply != "offline":
                    self.assertEqual(second, self.accept(GATE, current, second)["status"])

    def test_result_is_not_accepted_after_a_failure_marked_its_gate_at_risk(self):
        """A failed outcome makes the verification below it stale. Every scan already asked for a new Check then."""
        with self.host(answer, finds_a_defect):
            earlier = self.implemented(GATE)
            self.accept(OUTCOME, self.direct(node=OUTCOME), "fail")
        with self.assertRaisesRegex(PyramidError, f"{GATE} has changed since"):
            self.accept(GATE, earlier)
        with self.host() as host:
            check = self.pending("--node", GATE)
            self.assertEqual([GATE], host.nodes)
        self.assertEqual("pass", self.accept(GATE, check)["status"])

    def test_result_that_is_not_accepted_opens_no_way_around_a_refusal(self):
        """`audit` asks for a new Check. The open refusal still stops it, and one current approval sends it once."""
        with self.host("offline"):
            self.implemented(GATE)
        with self.host(needs_proof, answer, "approval denied"):
            first, second, _ = (self.direct(node=GATE) for _ in range(3))
        earlier = self.approval(self.hold(node=GATE))
        self.accept(GATE, first, "fail")
        with self.assertRaisesRegex(PyramidError, f"{GATE} has changed since"):
            self.accept(GATE, second)
        for entry in self.cases(ENTRIES):
            with self.subTest(entry=entry), self.host() as host:
                for flags in ((), earlier):
                    self.assertTrue(self.attempt(entry, *flags, node=GATE)["interruption"]["denied"])
                self.assertEqual([], host.nodes)
                approval = self.approval(self.hold(node=GATE))
                for _ in range(2):
                    self.direct(*approval, node=GATE)
                self.assertEqual([GATE], host.nodes)

    def test_equal_packet_of_another_version_gets_its_own_check(self):
        """A 5.3 restore starts no generation. The same gate result submitted again then makes an equal packet."""
        with self.older_runtime():
            archive = self.archive()
            self.restore(archive)
        with self.host(needs_proof):
            earlier = self.implemented(GATE)
        run, name = earlier["model_run"], Path(earlier["output"]).relative_to(self.t.root)
        for older, reply in self.cases(product((False, True), (needs_proof, answer))):
            with self.subTest(older=older, reply=reply.__name__), self.host(reply, "offline") as host:
                if older:
                    self.as_5_3_receipt(run)
                kept = load_json(self.t.root / name), load_json(self.receipt(run))
                with self.older_runtime():
                    self.restore(archive)
                check = self.implemented(GATE)
                self.assertEqual(run["stage_context_sha256"], check["model_run"]["stage_context_sha256"])
                self.assertEqual(("ready", [GATE]), (check["status"], host.nodes))
                self.assertEqual(kept[0], load_json(self.t.root / name))
                self.assertIn(kept[1], [load_json(path) for path in self.receipt(run).parent.glob("*.json")])
                again = self.pending("--node", GATE)
                self.assertEqual(("ready", check["model_run"], [GATE]), (again["status"], again["model_run"], host.nodes))
                if reply is answer:
                    with self.assertRaisesRegex(PyramidError, OUTDATED):
                        self.accept(GATE, {"output": self.t.root / name, "model_run": run}, "fail")
                self.assertEqual("pass" if reply is answer else "pending",
                                 self.accept(GATE, check, "pass" if reply is answer else "fail")["status"])

    def test_equal_result_of_another_version_keeps_the_earlier_receipt(self):
        """A receipt is named after the binding and the result. A new Check that returns the same result needs both."""
        with self.host():
            earlier = self.implemented(GATE)
        for older in self.cases((False, True)):
            with self.subTest(older=older):
                if older:
                    self.as_5_3_receipt(earlier["model_run"])
                path = self.receipt(earlier["model_run"])
                saved = path.read_bytes()
                self.reopen(GATE)
                with self.host() as host:
                    check = self.implemented(GATE)
                    self.assertEqual([GATE], host.nodes)
                self.assertEqual(path, self.receipt(check["model_run"]))
                self.assertEqual(1, [file.read_bytes() for file in path.parent.glob("*.json")].count(saved))
                accepted = self.accept(GATE, check)
                self.assertEqual(("pass", check["model_run"]),
                                 (accepted["status"], accepted["event"]["payload"]["model_run"]))
                self.assertEqual([], self.cli(*self.args())["dropped_notes"])

    def test_restore_retires_every_earlier_result(self):
        """It brings back the records of an earlier version, not its files. 5.3 starts no generation for a restore, so
        the gate and its binding are the same as before. An equal later result makes no difference."""
        with self.host("offline"):
            self.implemented(GATE)
        with self.older_runtime():
            archive = self.archive()
            self.restore(archive)
        for entry, later in self.cases(product(ENTRIES, (needs_proof, answer))):
            with self.subTest(entry=entry, equal=later is answer):
                with self.host(answer, "offline", later):
                    earlier = self.attempt(entry, node=GATE)
                    self.reopen(GATE)
                    self.implemented(GATE)
                    self.attempt(entry, node=GATE)
                with self.older_runtime():
                    self.restore(archive)
                with self.assertRaisesRegex(PyramidError, OUTDATED):
                    self.accept(GATE, earlier)
                with self.host() as host:
                    check = self.pending("--node", GATE)
                    self.assertEqual(("ready", [GATE]), (check["status"], host.nodes))
                self.assertEqual(earlier["model_run"]["binding"], check["model_run"]["binding"])
                self.assertEqual("pass", self.accept(GATE, check)["status"])

    def test_damaged_result_of_an_earlier_version_explains_nothing(self):
        """The next version gets its first Check. Nothing is repeated, so its report names no file."""
        with self.host("offline") as host:
            self.implemented(GATE)
            self.direct(node=GATE)
            Path(self.pending()["output"]).write_text("{")
            self.reopen(GATE)
            check = self.implemented(GATE)
            self.assertEqual(("ready", [GATE] * 3), (check["status"], host.nodes))
            self.assertNotIn("reason", check)

    def test_gate_waits_for_evidence_until_a_result_supplies_it(self):
        """A submitted result is not offered again. A new one stays ready until it is submitted."""
        with self.host("offline"):
            self.implemented(GATE)
        with self.host(needs_proof):
            self.accept(GATE, self.direct(node=GATE), "fail")
        with self.host(supplies_proof) as host:
            for scope in ((), ("--node", GATE)):
                gap = self.pending(*scope)
                self.assertEqual("waiting", gap["status"])
                self.assertIn("fresh evidence", " ".join(gap["blockers"]))
            self.assertEqual([], host.nodes)
            self.direct(node=GATE)
            for scope in ((), ("--node", GATE)):
                ready = self.pending(*scope)
                self.assertEqual(("ready", [GATE]), (ready["status"], host.nodes))
            self.assertEqual("pass", self.accept(GATE, ready)["status"])

    def test_result_is_not_offered_for_a_version_made_meanwhile(self):
        """Another session can rework or restore the gate during the request, or while the result is being saved."""
        with self.host("offline"):
            self.implemented(GATE)
        publish = routing.runner.publish_check
        with self.older_runtime():
            archive = self.archive()
            self.restore(archive)

        def rework():
            self.reopen(GATE)
            self.submit(self.work(GATE), GATE)

        def restore():
            with self.older_runtime():
                self.restore(archive)

        def during_the_request(*request):
            change()
            return answer(*request)

        def before_saving(*args):
            with patch.object(routing.runner, "publish_check", publish):
                change()
            return publish(*args)

        for change, entry, saving in self.cases(product((rework, restore), ENTRIES, (False, True))):
            with self.subTest(change=change.__name__, entry=entry, saving=saving):
                with self.host(answer if saving else during_the_request), \
                        patch.object(routing.runner, "publish_check", before_saving if saving else publish):
                    self.assertNotEqual("ready", self.attempt(entry, node=GATE).get("status"))
                with self.host() as host:
                    self.assertEqual(("ready", [GATE]), (self.pending()["status"], host.nodes))


class AddedContext(CheckCase):
    """The budget decides which notes a packet contains, and a worker can ask for one that it omits."""

    def prepare(self, plan):
        # These notes exceed the default packet. The last ones are only referenced.
        plan["evidence"] += [
            {"id": f"EV-1{i:02}", "claim": f"Observation {i}. " + "detail " * 400, "source": "log",
             "confidence": "high", "freshness": "Repository observation", "supports": [NODE], "contradicts": []}
            for i in range(24)]

    def packet(self, budget, recovery=None):
        return routing.runner.active_binding(self.t.root, "audit", NODE, budget, recovery=recovery)[1]

    def budgets(self):
        """The default, others with the same content, and the largest one with another content."""
        size = len(encode_context(self.packet(DEFAULT_CONTEXT_BYTES)))
        return DEFAULT_CONTEXT_BYTES, DEFAULT_CONTEXT_BYTES + 1, size, size - 1

    def test_completed_audit_is_not_repeated_by_a_sweep(self):
        """An explicit or authorized result does not depend on the packet that produced it."""
        results = ("offline", "direct"), ("approval denied", "direct"), ("approval denied", "automatic")
        for (first, entry), budget in self.cases(product(results, ((), ("--context-bytes", 40000)))):
            with self.subTest(first=first, entry=entry, budget=budget):
                with self.host(first):
                    self.submit(self.work())
                flags = self.approval(self.pending()) if first == "approval denied" else ()
                with self.host() as host:
                    self.attempt(entry, *flags, *budget)
                    self.assertEqual([NODE], host.nodes)
                    self.pass_sibling()
                    self.assertEqual([NODE, SIBLING], host.nodes)
                    ready = self.pending()
                    self.assertEqual(("ready", [NODE, SIBLING]), (ready["status"], host.nodes))
                    self.assertEqual("pass", self.accept(NODE, ready)["status"])

    def test_budget_repeats_a_completed_check_only_for_another_content(self):
        """Each packet is sent once, also when its answers are equal or the budget returns to an earlier value."""
        for replies in self.cases(((), (answer, finds_a_defect))):
            with self.subTest(equal=not replies), self.host(*replies) as host:
                self.submit(self.work())
                sent = set()
                default, *others = self.budgets()
                for budget in (default, *others, *others, default):
                    packet = canonical_sha256(self.packet(budget))
                    sent.add(packet)
                    check = self.pending("--context-bytes", budget)
                    self.assertEqual(("ready", packet), (check["status"], check["model_run"]["stage_context_sha256"]))
                    self.assertEqual(len(sent), len(host.sent), f"another request with budget {budget}")
                self.assertEqual([2, 2], [len(sent), len({prompt for _, prompt in host.sent})])

    def test_budget_never_releases_a_refused_check(self):
        """Neither another budget nor another content does. One approval sends one request, whatever its budget."""
        self.implement("approval denied")
        for used in self.cases(self.budgets()):
            with self.subTest(budget=used), self.host() as host:
                for budget, entry in product(self.budgets(), ENTRIES):
                    self.assertTrue(self.attempt(entry, "--context-bytes", budget)["interruption"]["denied"])
                self.assertEqual([], host.nodes)
                approval = self.approval(self.hold())
                self.assertEqual("ready", self.attempt("automatic", *approval, "--context-bytes", used)["status"])
                for budget, entry in product(self.budgets(), ENTRIES):
                    self.attempt(entry, *approval, "--context-bytes", budget)
                    self.assertEqual("ready", self.pending("--context-bytes", budget)["status"])
                self.assertEqual([NODE], host.nodes)

    def test_refusal_of_another_packet_leaves_the_completed_check_usable(self):
        """The refused packet stays stopped. The one that was answered needs no request."""
        self.implement(answer)
        *same, other = self.budgets()
        with self.host("approval denied"):
            self.assertTrue(self.pending("--context-bytes", other)["interruption"]["denied"])
        with self.host() as host:
            for _ in range(2):
                for budget in same:
                    check = self.pending("--context-bytes", budget)
                    self.assertEqual(("ready", True), (check["status"], check["interruption"]["denied"]))
                self.assertEqual("waiting", self.pending("--context-bytes", other)["status"])
            self.assertEqual([], host.nodes)
            self.attempt("automatic", *self.approval(self.hold()), "--context-bytes", other)
            self.assertEqual([NODE], host.nodes)

    def enough(self):
        """The smallest budget that holds an added record. With less the first packet still fits and stays the same."""
        size = budget_report(self.packet(DEFAULT_CONTEXT_BYTES), 0)["minimum"]
        omitted = next(entry for entry in self.packet(size)["background"] if "value" not in entry)
        with self.assertRaisesRegex(PyramidError, "requires at least") as error:
            self.packet(size, {"status": "needs_context", **omitted, "key": "claim"})
        enough = int(re.search(r"at least (\d+)", str(error.exception))[1])
        self.assertEqual(self.packet(enough), self.packet(enough - 1))
        return enough

    def test_added_record_that_no_longer_fits_repeats_no_request(self):
        """The host would get the same packet and ask for the same record. The report names the budget instead."""
        self.implement()
        enough = self.enough()
        with self.host(*[wants_context] * 9) as host:
            first = self.pending("--context-bytes", enough)
            self.assertEqual(("ready", 2), (first["status"], len(host.sent)))
            self.assertIn("resolved_context", sections(host.sent[1][1]))
        for refused in self.cases((False, True)):
            if refused:
                with self.host("approval denied"):
                    self.direct("--context-bytes", enough)
            before = self.ledger()
            with self.subTest(refused=refused), self.host(*[wants_context] * 9) as host:
                for budget in (enough, enough - 1, enough - 2, enough):
                    check = self.pending("--context-bytes", budget)
                    self.assertEqual(refused, check.get("interruption", {}).get("denied", False))
                    if budget == enough:
                        self.assertEqual(("ready", first["model_run"]), (check["status"], check["model_run"]))
                    else:
                        self.assertEqual("waiting" if refused else "retryable", check["status"])
                        self.assertIn(f"requires at least {enough} ", str(check))
                self.assertEqual([], host.sent)
                self.assertEqual(before, self.ledger())
                self.assertEqual("pass", self.accept(NODE, check)["status"])

    def test_approval_is_not_spent_on_a_budget_that_cannot_hold_the_added_record(self):
        """The packet is built first. The same approval still sends one request, with a budget that holds it."""
        self.implement()
        enough = self.enough()

        def asked_by_a_completed_check():
            with self.host(wants_context, wants_context, "approval denied"):
                self.pending("--context-bytes", enough)
                self.direct("--context-bytes", enough - 1)

        def asked_after_the_first_approval():
            with self.host("approval denied", wants_context):
                self.pending("--context-bytes", enough)
                self.direct(*self.approval(self.hold()), "--context-bytes", enough)

        cases = (asked_by_a_completed_check, "automatic"), *product((asked_after_the_first_approval,), ENTRIES)
        for origin, entry in self.cases(cases):
            with self.subTest(origin=origin.__name__, entry=entry):
                origin()
                held, before = self.hold(), self.records()
                with self.host(wants_context, wants_context) as host:
                    for flags in (self.approval(held), (), self.approval(held)):
                        report = self.attempt(entry, *flags, "--context-bytes", enough - 1)
                        self.assertIn(f"requires at least {enough} ", json.dumps(report))
                        self.assertEqual(held["hold_sha256"], report["hold_sha256"])
                    self.assertEqual(([], before), (host.sent, self.records()))
                with self.host() as host:
                    for _ in range(2):
                        self.attempt(entry, *self.approval(held), "--context-bytes", enough)
                    (_, prompt), = host.sent
                    self.assertIn("resolved_context", sections(prompt))
                    self.assertEqual("ready", self.pending("--context-bytes", enough - 1)["status"])

    def test_equal_answer_to_an_earlier_packet_needs_its_receipt(self):
        """The receipt of the later packet replaced it. A damaged copy costs one request and stops nothing."""
        with self.host():
            self.submit(self.work())
            default, *_, other = self.budgets()
            run = self.pending("--context-bytes", other)["model_run"]
        for damage in self.cases((None, "text", "folder")):
            with self.subTest(damage=damage), self.host() as host:
                kept, = self.receipt(run).parent.glob("*.*.json")
                if damage == "text":
                    kept.write_text("{")
                elif damage:  # Reading it fails with an error of the system.
                    kept.unlink()
                    kept.mkdir()
                check = self.pending("--context-bytes", default)
                self.assertEqual(("ready", 1 if damage else 0), (check["status"], len(host.sent)))
                self.assertEqual(bool(damage), kept.name in check.get("reason", ""))
                self.assertEqual(canonical_sha256(self.packet(default)), check["model_run"]["stage_context_sha256"])

    def test_older_result_of_a_gate_names_the_packet_that_was_sent_first(self):
        """That proves its version. A damaged record of the added excerpt proves nothing, and the audit says so."""
        self.cover()
        with self.host(wants_context, wants_context):
            check = self.implemented(GATE)
        self.as_5_3_receipt(check["model_run"])
        path = self.receipt(check["model_run"]).relative_to(self.t.root)
        run = load_json(self.t.root / path)
        damaged = None, {}, 5, "text", ["x"], {**run["context_recovery"], "base_context_sha256": ["x"]}
        for shape in self.cases((run["context_recovery"], *damaged)):
            with self.subTest(shape=str(shape)[:60]):
                write_json(self.t.root / path, {**run, "context_recovery": shape})
                if shape in damaged:
                    with self.assertRaisesRegex(PyramidError, OUTDATED):
                        self.accept(GATE, check)
                else:
                    self.assertEqual("pass", self.accept(GATE, check)["status"])

    def test_damaged_record_of_added_context_is_checked_again(self):
        """Valid JSON can still be damaged. Then nobody can tell which packet the result answered."""
        with self.host(wants_context):
            self.submit(self.work())
            run = self.pending()["model_run"]
        path = receipt_path(self.paths, run["binding"], run["output_sha256"]).relative_to(self.t.root)
        for refused, shape in self.cases(product((False, True), damaged_requests(run["context_recovery"]))):
            with self.subTest(refused=refused, shape=str(shape)[:60]):
                if refused:
                    with self.host("approval denied"):
                        self.direct()
                write_json(self.t.root / path, {**run, "context_recovery": shape})
                with self.host() as host:
                    self.assertEqual("waiting" if refused else "ready", self.pending()["status"])
                    self.assertEqual([] if refused else [NODE], host.nodes)

    def test_damaged_request_in_a_stop_starts_the_check_again(self):
        """Each decision sends the packet that the preview shows. No decision is spent on a record nobody can name."""
        self.refuse()
        with self.host(wants_context):
            self.direct(*self.approval(self.pending()))
        (name, stop), = self.records().items()
        for shape, entry in self.cases(product(damaged_requests(stop["context_recovery"]), ENTRIES)):
            with self.subTest(shape=str(shape)[:60], entry=entry), self.host(wants_context) as host:
                write_json(self.folder / name, {**stop, "context_recovery": shape})
                for sent, added in ((1, False), (2, True)):
                    size = self.preflight()["context_bytes"]
                    self.attempt(entry, *self.approval(self.pending()))
                    self.assertEqual(sent, len(host.sent))
                    packet = sections(host.sent[-1][1])
                    self.assertEqual((added, size), ("resolved_context" in packet, len(encode_context(packet).encode())))
                self.assertEqual("ready", self.pending()["status"])

    def test_saved_request_counts_only_for_its_packet_and_model(self):
        """Another packet or model starts from the beginning. The preview shows what the next decision sends."""
        self.refuse()
        with self.host(wants_context):
            self.direct(*self.approval(self.pending()))
        default, *_, other = self.budgets()
        cases = ("abcd", default, True), ("ebcd", default, True), ("abcd", other, False), ("abed", default, False)
        for (roles, budget, added), entry in self.cases(product(cases, ENTRIES)):
            with self.subTest(roles=roles, budget=budget, entry=entry), self.host() as host:
                if roles != "abcd":
                    self.change(roles)
                size = self.preflight("--context-bytes", budget)["context_bytes"]
                self.attempt(entry, *self.approval(self.hold()), "--context-bytes", budget)
                packet, = (sections(prompt) for _, prompt in host.sent)
                self.assertEqual((added, size), ("resolved_context" in packet, len(encode_context(packet).encode())))

    def test_one_decision_covers_one_request_when_context_is_added(self):
        self.refuse()
        for entry in self.cases(ENTRIES):
            with self.subTest(entry=entry), self.host(wants_context, wants_context) as host:
                first = self.approval(self.pending(), "first")
                self.attempt(entry, *first)
                self.assertEqual(1, len(host.sent), "one decision sent more than one request")
                for other in ENTRIES:
                    self.attempt(other, *first)
                    waiting = self.attempt(other)
                    self.assertEqual(1, len(host.sent))
                request = waiting["interruption"]["context_recovery"]["request"]
                omitted = next(e for e in sections(host.sent[0][1])["background"] if e["source"] == request["source"])
                self.assertNotIn("value", omitted)
                self.attempt(entry, *self.approval(waiting, "second"))
                self.assertEqual(2, len(host.sent))
                base, added = (sections(prompt) for _, prompt in host.sent)
                self.assertNotIn("resolved_context", base)
                self.assertEqual({**omitted, "key": "claim"},
                                 {k: v for k, v in added["resolved_context"].items() if k != "value"})
                ready = self.pending()
                self.assertEqual(("ready", 2), (ready["status"], len(host.sent)))
                self.assertEqual("first", ready["model_run"]["context_recovery"]["observation"]["session"])

    def test_added_record_is_previewed_before_it_is_sent(self):
        self.refuse()
        with self.host(wants_context):
            self.attempt("direct", *self.approval(self.pending()))
        for pinned in self.cases(("consent", "digest")):
            with self.subTest(pinned=pinned), self.host() as host:
                preview, flags = self.consent()
                if pinned == "digest":
                    flags = ("--expected-prompt-sha256", preview["prompt_sha256"])
                self.assertTrue(self.direct(*self.approval(self.pending()), *flags).get("output"))
                (_, prompt), = host.sent
                self.assertEqual(preview["prompt_sha256"], canonical_sha256(prompt))
                self.assertIn("resolved_context", sections(prompt))

    def test_review_timeout_does_not_release_an_added_record(self):
        self.implement("approval request timed out")
        with self.host(wants_context, "approval request timed out") as host:
            for sent in (1, 2):
                self.attempt("direct", *self.approval(self.pending()))
                self.assertEqual(sent, len(host.sent))
        self.assertEqual(["approval-timeout"], self.hold()["categories"])
        self.assert_blocked()


class SharedPacket(CheckCase):
    """One record is too large for the first packet, so many budgets share that packet. A part of the record can be
    added later, and with a small budget it takes the place of another record."""

    def prepare(self, plan):
        plan["evidence"].append({"id": "EV-100", "claim": "detail " * 430, "source": "log " * 150, "confidence": "high",
                                 "freshness": "Repository observation", "supports": [NODE], "contradicts": []})

    def packet(self, budget, key=None):
        def build(recovery=None):
            return routing.runner.active_binding(self.t.root, "audit", NODE, budget, recovery=recovery)[1]

        if key is None:
            return build()
        omitted, = (entry for entry in build()["background"] if "value" not in entry)
        return build({"status": "needs_context", **omitted, "key": key})

    def budgets(self):
        """The largest that shares the packet, then the largest at which each field takes the place of another record."""
        most = len(encode_context(self.packet(DEFAULT_CONTEXT_BYTES))) - 1
        return most, *(len(encode_context(self.packet(most, key))) - 1 for key in ("claim", "source"))

    def walk(self):
        """A budget that just holds the packet with the claim, and what the owner switches to after it."""
        _, claim, _ = self.budgets()
        return claim + 1, claim, claim - 1, claim + 1, claim, claim + 1

    def digest(self, *args):
        return canonical_sha256(self.packet(*args))

    def digests(self, host):
        return [canonical_sha256(sections(prompt)) for _, prompt in host.sent]

    def test_first_packet_is_sent_only_once(self):
        """The packet with the added record differs. Only that one is sent again, and each keeps its own result."""
        self.implement()
        walk = self.walk()
        first, = {self.digest(budget) for budget in walk}
        full, less, still_less = (self.digest(budget, "claim") for budget in walk[:3])
        self.assertEqual([2, less], [len({full, less}), still_less])
        for replies in self.cases(((answer, answer), (needs_proof, answer), (answer, finds_a_defect))):
            with self.subTest(equal=replies[0] is replies[1]), \
                    self.host(wants_context, *(asks_for("claim", reply) for reply in replies)) as host:
                saved, sent = {}, [first]
                for budget in walk:
                    packet = full if budget == walk[0] else less
                    sent += [packet] if packet not in sent else []
                    check = self.pending("--context-bytes", budget)
                    run = saved.setdefault(packet, check["model_run"])
                    self.assertEqual(("ready", run, sent), (check["status"], check["model_run"], self.digests(host)))
                    self.assertEqual([packet, "first"], [run["stage_context_sha256"],
                                                         run["context_recovery"]["observation"]["session"]])
                    self.assertEqual(run["output_sha256"], canonical_sha256(load_json(Path(check["output"]))))
                verdict = load_json(Path(check["output"]))["result"]
                self.assertEqual("pass" if verdict == "pass" else "pending", self.accept(NODE, check, verdict)["status"])

    def test_stopped_packet_with_the_record_is_all_that_follows(self):
        """A worker already answered the first packet. A direct audit has its own instructions, so it starts there."""
        self.implement()
        enough, other, *_ = self.walk()
        first, less = self.digest(other), self.digest(other, "claim")
        with self.host(wants_context, wants_context):
            done = self.pending("--context-bytes", enough)["model_run"]
        follow_up = {"offline": (), "approval request timed out": ("--node", NODE), "approval denied": None}
        for (stop, flags), entry in self.cases(product(follow_up.items(), ENTRIES)):
            with self.subTest(stop=stop, entry=entry), self.host(stop) as host:
                self.pending("--context-bytes", other)
                self.assertEqual([less], self.digests(host))
                if stop != "offline":
                    self.assertEqual("waiting", self.pending("--context-bytes", other)["status"])
                ready = self.pending("--context-bytes", enough)
                self.assertEqual(("ready", done, 1), (ready["status"], ready["model_run"], len(host.sent)))
                if flags is None:
                    flags = "--node", NODE, *self.approval(self.hold())
                if entry == "direct":
                    self.assertEqual(self.preflight("--context-bytes", other)["context_bytes"],
                                     len(encode_context(self.packet(other)).encode()))
                    self.direct(*flags[2:], "--context-bytes", other)
                else:
                    self.pending(*flags, "--context-bytes", other)
                self.assertEqual([less, first if entry == "direct" else less], self.digests(host))
                self.assertEqual("ready", self.pending("--context-bytes", other)["status"])
                self.assertEqual(2, len(host.sent))

    def test_report_of_a_stop_names_the_record_that_another_check_asked_for(self):
        """The stop names only what its own worker asked for. An approved scan starts where the completed Check ended."""
        self.implement()
        enough, other, *_ = self.walk()
        with self.host(wants_context, wants_context, "approval denied"):
            self.pending("--context-bytes", enough)
            self.direct("--context-bytes", other)
        with self.host() as host:
            report, direct = self.pending("--context-bytes", other), self.direct("--context-bytes", other)
            for stopped, named in (report["blockers"][0], True), (direct["error"], False):
                self.assertEqual(named, "contains the key claim of .pyramid/plan.json#/evidence/1," in stopped)
                self.assertIn(report["hold_sha256"], stopped)
            self.assertNotIn("context_recovery", report["interruption"])
            self.pending("--node", NODE, *self.approval(report), "--context-bytes", other)
            self.assertEqual([self.digest(other, "claim")], self.digests(host))

    def test_decision_sends_the_record_under_review(self):
        """A direct audit asked for another record than the completed Check, and the preview shows that one."""
        self.implement()
        enough, other, *_ = self.walk()
        with self.host(wants_context, wants_context, "approval denied", asks_for("source")):
            self.pending("--context-bytes", enough)
            self.direct("--context-bytes", other)
            self.direct(*self.approval(self.hold()), "--context-bytes", other)
        for entry in self.cases(ENTRIES):
            with self.subTest(entry=entry), self.host() as host:
                report = self.pending("--context-bytes", other)
                self.assertEqual("source", report["interruption"]["context_recovery"]["request"]["key"])
                self.assertNotIn("The next request", json.dumps(report))
                self.attempt(entry, *self.approval(report), "--context-bytes", other)
                self.assertEqual([self.digest(other, "source")], self.digests(host))

    def test_any_saved_result_names_the_record(self):
        """One damaged receipt costs the packet that it proved. Only without any other the first one is sent again."""
        self.implement()
        enough, other, *_ = self.walk()
        first, full, less = self.digest(other), self.digest(enough, "claim"), self.digest(other, "claim")
        with self.host(wants_context, wants_context, asks_for("claim", finds_a_defect)):
            runs = [self.pending("--context-bytes", budget)["model_run"] for budget in (enough, other)]
        cases = ((runs[:1], enough, [full]), (runs[1:], other, [less]), (runs, enough, [first, full]),
                 (runs, other, [first, less]))
        for damaged, budget, expected in self.cases(cases):
            with self.subTest(damaged=len(damaged), budget=budget), self.host(*[wants_context] * 2) as host:
                for run in damaged:
                    write_json(self.receipt(run), {**run, "context_recovery": {**run["context_recovery"], "request": {}}})
                self.assertEqual("ready", self.pending("--context-bytes", budget)["status"])
                self.assertEqual(expected, self.digests(host))

    def test_damaged_earlier_result_costs_only_its_own_packet(self):
        """The report names the file. The result that took its place still counts."""
        self.implement()
        enough, other, *_ = self.walk()
        with self.host(wants_context, wants_context, asks_for("claim", finds_a_defect)):
            for budget in (enough, other):
                later = self.pending("--context-bytes", budget)["model_run"]
        kept, = self.folder.glob("*.*.json")
        kept.write_text("{")
        with self.host(wants_context) as host:
            check = self.pending("--context-bytes", enough)
            self.assertEqual(("ready", True), (check["status"], kept.name in check["reason"]))
            check = self.pending("--context-bytes", other)
            self.assertEqual(("ready", later), (check["status"], check["model_run"]))
            self.assertEqual([self.digest(enough, "claim")], self.digests(host))

    def test_result_of_another_packet_stays_when_nothing_is_sent(self):
        """The result is saved again before its file gets a new one. Without that nothing is sent."""
        self.implement()
        most, claim, _ = self.budgets()
        with self.host(wants_context, wants_context):
            done = self.pending("--context-bytes", most)
        keep = Path(done["output"]).stem + "."
        write = pyramid_files.write_json

        def full(path, data):
            if path.name.startswith(keep) and path.name != keep + "json":
                raise OSError("No space left on device")
            return write(path, data)

        with patch.object(pyramid_model_receipts, "write_json", full), self.host() as host:
            self.assertIn("No space left", str(self.pending("--context-bytes", claim)))
            self.assertEqual([], host.sent)
        with self.host("offline") as host:
            for budget, status in ((most, "ready"), (claim, "retryable"), (most, "ready")):
                check = self.pending("--context-bytes", budget)
                self.assertEqual(status, check["status"])
            self.assertEqual((1, done["model_run"]), (len(host.sent), check["model_run"]))


class OlderRecords(CheckCase):
    """Records written by 5.3 name neither the task nor its implementation."""

    def test_older_record_stays_where_5_3_looks_for_it(self):
        """A pinned 5.3 session can share the project. Only this file stops its scans."""
        self.refuse()
        older = self.as_older_record()
        saved = older.read_bytes(), older.stat().st_mtime_ns

        def approve():
            with self.host() as host:
                self.direct(*self.approval(self.hold()))
                self.assertEqual([NODE], host.nodes)

        changes = {"scan": self.pending, "claim": lambda: self.cli("take", "--node", SIBLING, "--actor", "worker"),
                   "replan": self.replan, "restore": lambda: self.restore(self.archive()), "switch": self.move,
                   "approved audit": approve}
        for name in self.cases(changes):
            with self.subTest(change=name):
                changes[name]()
                kept = self.folder / older.name
                self.assertEqual(saved, (kept.read_bytes(), kept.stat().st_mtime_ns))
                self.assertEqual(1, self.held())

    def test_spent_decision_stays_spent_while_an_older_record_remains(self):
        self.implement("approval request timed out")
        older = self.as_older_record().name
        for explained, entry in self.cases(product((True, False), ENTRIES)):
            with self.subTest(explained=explained, entry=entry), self.host() as host, self.in_use(older):
                if not explained:
                    (self.folder / older).rename(self.folder / ("0" * 64 + ".hold.json"))
                flags = self.approval(self.hold())
                self.attempt(entry, *flags)
                for again in ENTRIES:
                    self.attempt(again, *flags)
                self.assertEqual([NODE], host.nodes)

    def test_completed_check_releases_an_older_timeout_but_no_refusal(self):
        """A 5.3 session can save another stop while this Check is running."""
        self.implement("approval request timed out")
        older = self.as_older_record().name
        for refused, entry in self.cases(product((False, True), ENTRIES)):
            with self.subTest(refused=refused, entry=entry):

                def meanwhile(*request):
                    if refused:
                        refusal = interruption("denied")
                        refusal.pop("denied")  # 5.3 has no such field.
                        write_json(self.folder / older, refusal)
                    return answer(*request)

                with self.host(meanwhile) as host:
                    self.attempt(entry)
                    self.assertEqual([NODE], host.nodes)
                    self.assertEqual("ready", self.pending()["status"])
                self.assertEqual(refused, (self.folder / older).exists())
                self.assertEqual(int(refused), self.held())
                if refused:
                    self.replan()
                    self.assert_blocked()

    def test_followed_up_timeout_leaves_its_candidate_where_5_3_looks(self):
        """Otherwise the next 5.3 scan would send the completed Check again."""
        self.implement("approval request timed out")
        self.as_older_record()
        packet = routing.runner.active_binding(self.t.root, "audit", NODE, 49152)
        with self.host() as host:
            ready = self.pending("--node", NODE)
            self.assertEqual(canonical_sha256(packet) + ".json", Path(ready["output"]).name)
            self.assertEqual(ready["output"], self.pending()["output"])
            self.assertEqual([NODE], host.nodes)

    def test_history_is_read_once_for_an_unexplained_record(self):
        """The answer is kept. Only another archive can change it, or one that is repaired."""
        self.refuse()
        self.as_older_record().rename(self.folder / ("0" * 64 + ".hold.json"))
        archive = self.archive()
        self.restore(archive)
        state = self.paths["archives"] / archive / ".pyramid/state.json"
        saved = state.read_bytes()
        for readable in self.cases((True, False)):
            state = self.paths["archives"] / archive / ".pyramid/state.json"
            if not readable:
                (self.folder / pyramid_check_holds.OWNERS).unlink()
                state.write_text("{")
                self.pending()
            with self.subTest(readable=readable), \
                    patch.object(pyramid_check_legacy, "recorded", wraps=pyramid_check_legacy.recorded) as ledgers:
                self.replan()
                self.assertEqual("waiting", self.pending()["status"])
                self.assertEqual(0, ledgers.call_count)
                if readable:
                    self.restore(self.archive())
                else:
                    state.write_bytes(saved)
                    self.pending()
                self.assertGreater(ledgers.call_count, 0)
                self.assert_blocked()

    def unexplained_refusal(self):
        """A 5.3 refusal that neither the ledger nor the only archive explains. Return the folder of the archive."""
        self.refuse()
        self.as_older_record().rename(self.folder / ("0" * 64 + ".hold.json"))
        self.restore(self.archive())
        self.lose_owners("lost")
        return next(self.paths["archives"].iterdir())

    def test_unreadable_archive_is_examined_only_where_it_can_be_repaired(self):
        """Every command looks at it again. The rest of an archive can be large and explains no stop."""
        archive = self.unexplained_refusal()
        ledger = archive / ".pyramid"
        (ledger / "state.json").write_text("{")
        self.pending()
        seen, stat = set(), Path.stat
        with patch.object(pyramid_check_legacy, "recorded", wraps=pyramid_check_legacy.recorded) as read, \
                patch.object(Path, "stat", lambda path, **flags: seen.add(path.name) or stat(path, **flags)):
            (archive / "extra").mkdir()
            (archive / "extra/report.txt").write_text("large")
            self.assertEqual("waiting", self.pending()["status"])
            self.assertEqual(0, read.call_count)
            self.assertNotIn("report.txt", seen)
            files = [ledger / f"{name}.json" for name in ("plan", "state", "project", "baseline", "assurance")]
            for path in (*files, min((ledger / "events").iterdir())):
                with self.subTest(changed=path.name):
                    read.reset_mock()
                    with path.open("a") as file:
                        file.write("\n")
                    self.pending()
                    self.assertGreater(read.call_count, 0)

    def test_archive_whose_events_cannot_be_listed_is_read_again(self):
        """`Path.glob` finds nothing in such a folder. The archive is unreadable, not empty."""
        events = self.unexplained_refusal() / ".pyramid/events"
        self.addCleanup(events.chmod, 0o700)
        events.chmod(0o300)
        self.pending()
        events.chmod(0o700)
        with patch.object(pyramid_check_legacy, "recorded", wraps=pyramid_check_legacy.recorded) as read:
            self.pending()
            self.assertGreater(read.call_count, 0)

    def test_older_denial_survives_an_unrelated_replan(self):
        self.refuse()
        self.as_older_record()
        for archived in self.cases((True, False)):
            with self.subTest(archived=archived):
                if archived:
                    self.restore(self.archive())
                self.assertEqual(1, self.held())
                self.replan()
                self.assertEqual(1, self.held())
                self.assert_blocked()
                self.move()
                self.assert_blocked("claude")

    def test_older_denial_survives_restoring_an_earlier_archive(self):
        self.implement()
        with self.older_runtime():
            first = self.archive()
            self.restore(first)
            self.restore(self.archive())
            with self.host("approval denied"):
                self.pending()
            self.as_older_record()
        for archived in self.cases((False, True)):
            with self.subTest(archived=archived):
                if archived:
                    with self.older_runtime():
                        self.archive()
                self.restore(first)
                self.assertEqual(1, self.held())
                self.assert_blocked()
                self.move()
                self.assert_blocked("claude")

    def test_every_plan_or_task_change_keeps_an_older_denial(self):
        self.refuse()
        self.as_older_record()

        def claim():
            return self.cli("take", "--node", SIBLING, "--actor", "worker")["packet"]

        def pause():
            claim()
            self.cli("pause", "--node", SIBLING, "--actor", "worker", "--reason", "break", "--handoff",
                     routing.PLUGIN / "assets/example-handoff-draft.json")
            self.cli("resume", "--node", SIBLING, "--actor", "worker", "--accept-stale")

        def expand():
            proposal = load_json(routing.PLUGIN / "assets/example-expansion.json")
            proposal["base_graph_version"] = load_json(self.paths["state"])["graph_version"]
            out = self.t.worker(proposal, "expand", proposal["target"])[0]
            digest = self.cli("expand", "--proposal", out, "--actor", "planner", "--preview")["proposal_sha256"]
            self.cli("expand", "--proposal", out, "--actor", "planner", "--apply", "--approved-by", "owner",
                     "--approval-reference", "review", "--approved-proposal-sha256", digest)

        def reopen():
            with self.host() as host:
                self.pass_sibling()
                self.assertEqual([SIBLING], host.nodes)
            self.reopen(SIBLING)

        changes = {"claim": claim, "pause": pause, "amend": self.amend, "expand": expand, "reopen": reopen,
                   "replan twice": lambda: (self.replan(), self.replan()), "restore": lambda: self.restore(self.archive()),
                   "next intent": lambda: self.restore(self.next_intent()), "reselect": lambda: (self.move(), self.change("abcd"))}
        for name in self.cases(changes):
            with self.subTest(change=name):
                changes[name]()
                self.assertEqual(1, self.held())
                self.assert_blocked()

    def test_older_denial_stops_only_the_task_it_names(self):
        with self.host("offline"):
            self.submit(self.work(SIBLING), SIBLING)
        self.implement()

        def refuse():
            with self.host("approval denied"):
                self.attempt("automatic")
            self.as_older_record()

        def older_replan():
            with self.older_runtime():
                self.replan(OUTCOME)

        def older_restore():
            with self.older_runtime():
                first = self.archive()
                self.restore(first)
                self.restore(self.archive())
                refuse()
                self.restore(first)

        # Nothing records the task as it was between two 5.3 replans. That refusal stops both tasks.
        histories = {"replanned later": ((refuse, older_replan), [NODE]),
                     "restored later": ((older_restore,), [NODE]),
                     "replanned after the upgrade": ((older_replan, refuse, lambda: self.replan(OUTCOME)), [NODE]),
                     "between two replans": ((older_replan, refuse, older_replan), [SIBLING, NODE])}
        for name in self.cases(histories):
            with self.subTest(history=name):
                steps, held = histories[name]
                for step in steps:
                    step()
                self.assertEqual(held, [hold["node"] for hold in self.cli(*self.args())["holds"]])
                with self.host() as host:
                    self.cli("models", "pending-checks", "--host", "codex")
                    self.assertEqual({NODE, SIBLING} - set(held), set(host.nodes))
                self.assert_blocked()

    def test_older_denial_stays_with_the_implementation_it_stopped(self):
        """A reworked task has several implementations. A 5.3 name belongs to exactly one."""
        for refused in self.cases((1, 2, 3)):
            with self.subTest(refused=refused):
                for implementation in (1, 2, 3):
                    if implementation > 1:
                        with self.older_runtime():
                            self.reopen()
                    self.implement("approval denied" if implementation == refused else "offline")
                    if implementation == refused:
                        self.as_older_record()
                names = [names for _, entries in pyramid_check_legacy.implementations(self.paths)
                         for _, node, *_, names in entries if node == NODE]
                self.assertEqual(sum(map(len, names)), len(set().union(*names)))
                self.assertEqual(int(refused == 3), self.held())
                if refused == 3:
                    self.assert_blocked()

    def refuse_older_gate(self, branches=False):
        """5.3 checks two versions of one gate and refuses the second. The names of both stops would be the same."""
        with last_week():
            self.cover()
        with self.older_runtime():
            covered = self.archive()
            self.restore(covered)
            with self.host("offline"):
                self.implemented(GATE)
            first = self.archive()
            self.restore(covered if branches else first)
            if not branches:
                self.reopen(GATE)
            with self.host("approval denied") as host:
                self.implemented(GATE)
                self.assertEqual([GATE], host.nodes)
            self.as_older_record(GATE)
        return first

    def test_older_gate_refusal_stops_every_version_it_may_name(self):
        """5.3 names it by the work below the gate. History can explain the name by a version that nobody refused."""
        first = self.refuse_older_gate(branches=True)

        def older_replan():
            with self.older_runtime():
                self.replan(OUTCOME)

        def replan():
            self.replan(OUTCOME)
            self.pending()

        def rework_below():
            self.reopen("TASK-201")
            with self.host() as host:
                self.accept("TASK-201", self.implemented("TASK-201"))
                self.assertEqual(["TASK-201"], host.nodes)

        changes = {"none": self.pending, "5.3 replan": older_replan, "replan": replan, "work below": rework_below,
                   "restore": lambda: self.restore(first), "model change": self.move}
        for name, how in self.cases(product(changes, ("kept", "lost", "damaged"))):
            with self.subTest(change=name, owners=how):
                changes[name]()
                self.lose_owners(how)
                self.assert_blocked("claude" if name == "model change" else "codex", GATE)

    def test_used_decision_never_covers_the_next_version_of_a_gate(self):
        self.refuse_older_gate()
        spent = self.approval(self.attempt("automatic", node=GATE))
        with self.host("offline", "offline") as host:
            self.direct(*spent, node=GATE)
            self.reopen(GATE)
            self.implemented(GATE)
            self.assertEqual([GATE] * 2, host.nodes, "a new version inherited the earlier refusal")
        for how, entry in self.cases(product(("kept", "lost", "damaged"), ENTRIES)):
            with self.subTest(owners=how, entry=entry), self.host() as host:
                self.lose_owners(how)
                self.attempt(entry, *spent, node=GATE)
                self.assertEqual([], host.nodes)

    def test_gate_refused_again_under_the_same_older_name_stays_stopped(self):
        """5.3 can overwrite a record whose owner is already known. That is another stop."""
        self.cover()
        files = []
        for reply in ("approval request timed out", "approval denied"):
            if files:
                files[0].unlink()
                with self.older_runtime():
                    self.reopen(GATE)
            with self.host(reply) as host:
                self.submit(self.work(GATE), GATE)
                self.assertEqual([GATE], host.nodes)
            files.append(self.as_older_record(GATE))
            # 5.3 also stops a version made days after this file.
            os.utime(files[-1], (time.time() - 3 * 24 * 3600,) * 2)
            self.pending()
        self.assertEqual(files[0], files[1])
        with self.host() as host:
            for entry in ENTRIES:
                self.attempt(entry, node=GATE)
            self.assertEqual([], host.nodes)

    def test_owner_is_found_after_a_damaged_ledger_is_repaired(self):
        with self.host("offline"):
            self.submit(self.work(SIBLING), SIBLING)
        self.refuse()
        self.as_older_record()
        saved = self.paths["state"].read_bytes()
        self.paths["state"].write_text("{")
        with self.assertRaises(PyramidError):
            self.reopen()
        self.paths["state"].write_bytes(saved)
        self.assertEqual([NODE], [hold["node"] for hold in self.cli(*self.args())["holds"]])
        self.assert_blocked()

    def older_refusal(self, node):
        """The file that keeps the 5.3 refusal of this node, after `refuse_older_gate`."""
        older, = self.folder.glob("*.hold.json")
        if node == GATE:
            return older
        older.unlink()
        self.reopen()
        self.refuse()
        return self.as_older_record()

    def test_older_refusal_holds_whatever_the_time_of_its_file(self):
        """5.3 stops a task or gate by the name of this file, even a version made days later."""
        self.refuse_older_gate()
        for node, days in self.cases(product((NODE, GATE), (3, 30))):
            with self.subTest(node=node, days=days):
                os.utime(self.older_refusal(node), (time.time() - days * 24 * 3600,) * 2)
                self.assert_blocked(node=node)
                self.replan(OUTCOME)
                self.assert_blocked(node=node)

    def test_older_refusal_survives_a_copy_with_other_file_times(self):
        """After a model change only the owner list explains this file. Copies can lose the time it was saved."""
        self.refuse_older_gate()
        times = 0, time.time() - 3 * 24 * 3600, time.time() + 60
        for node, explained, at in self.cases(product((NODE, GATE), (True, False), times)):
            with self.subTest(node=node, explained=explained, at=at):
                older = self.older_refusal(node)
                if not explained:
                    older.rename(self.folder / ("0" * 64 + ".hold.json"))
                self.move()
                for path in self.folder.iterdir():
                    os.utime(path, (at, at))
                self.assertIsNotNone(self.hold("claude", node))
                self.assert_blocked("claude", node)
                self.replan(host="claude")
                self.assert_blocked("claude", node)

    def test_copied_record_still_stops_only_its_task(self):
        """After a model change only the owner list explains it. Other file times are no reason to forget the answer."""
        with self.host("offline"):
            self.submit(self.work(SIBLING), SIBLING)
        self.refuse()
        self.as_older_record()
        self.move()
        for path in self.folder.iterdir():
            os.utime(path, (0, 0))
        with self.host() as host:
            self.main("models", "pending-checks", "--host", "claude")
            self.assertEqual([SIBLING], host.nodes)
        self.assert_blocked("claude")

    def test_unexplained_record_concerns_work_made_before_it_was_noticed(self):
        """Clocks and file systems disagree. A day covers that. An older file belongs to earlier work."""
        with last_week(), self.host("offline"):
            self.submit(self.work(SIBLING), SIBLING)
        self.refuse()
        older = self.as_older_record()
        # Nothing was implemented eight days ago, so that file has lost its time.
        for hours, stopped in self.cases(((1, True), (-1, True), (-23, True), (-25, False), (-24 * 8 - 1, True))):
            with self.subTest(hours=hours):
                record = (self.folder / older.name).rename(self.folder / ("0" * 64 + ".hold.json"))
                os.utime(record, (time.time() + 3600 * hours,) * 2)
                if stopped:
                    self.assert_blocked()
                    self.reopen()
                with self.host() as host:
                    check = self.implemented(NODE) if stopped else self.attempt("automatic")
                    self.assertEqual(("ready", [NODE]), (check["status"], host.nodes))

    def test_damaged_owner_list_is_looked_up_again(self):
        self.refuse()
        self.as_older_record()
        self.pending()
        saved = load_json(self.folder / pyramid_check_holds.OWNERS)
        (name, stop), = saved["stops"].items()
        contents = ["", "[]", "null", *({**saved, "archives": archives} for archives in (None, [], ["other"], {"other": 5})),
                    *({**saved, "stops": stops} for stops in (
                        None, [], {name: None}, {name: [stop]}, {name: {}}, *({name: {**stop, key: value}} for key in stop
                                                                              for value in ([], "text", {}, True))))]
        for content in self.cases(contents):
            with self.subTest(content=content):
                owners = self.folder / pyramid_check_holds.OWNERS
                owners.write_text(content if isinstance(content, str) else json.dumps(content))
                self.assertEqual(1, self.held())
                self.assert_blocked()

    def test_older_refusal_with_a_reason_blocks_both_entries(self):
        self.implement()
        for message in self.cases(REFUSALS):
            with self.subTest(message=message):
                with self.host(message):
                    self.attempt("automatic")
                self.as_older_record()
                self.replan()
                self.assert_blocked()

    def test_older_record_keeps_one_decision_while_its_owner_is_recorded(self):
        self.refuse()
        self.as_older_record()
        before = self.ledger()
        preview = self.cli(*self.args())
        self.preflight()
        self.assertEqual(before, self.ledger())
        replace = os.replace

        def read_only(src, dst):
            if Path(dst).name == pyramid_check_holds.OWNERS:
                raise PermissionError("read only")
            replace(src, dst)

        for writable in self.cases((True, False)):
            with self.subTest(writable=writable), self.host() as host, \
                    patch("os.replace", replace if writable else read_only):
                tokens = [self.attempt(entry)["hold_sha256"] for entry in ENTRIES * 2]
                self.assertEqual({preview["holds"][0]["hold_sha256"]}, set(tokens))
                owners = self.folder / pyramid_check_holds.OWNERS
                self.assertEqual(writable, owners.exists())
                if writable:
                    jsonschema.validate(load_json(owners), self.schema("older-stops"))
                self.assertEqual(preview["preview_sha256"], self.cli(*self.args())["preview_sha256"])
                self.cli(*self.args(preview=preview))
                self.replan()
                self.assert_blocked()
                self.assertEqual([], host.nodes)

    def test_unreadable_archive_neither_releases_a_refusal_nor_fails_a_committed_update(self):
        self.refuse()
        self.as_older_record()
        with self.older_runtime():
            self.restore(self.archive())
        damaged = product(("manifest.json", ".pyramid/state.json"), (b"\xff", b"{}"))
        for name, content in self.cases((*damaged, (".pyramid", None))):
            with self.subTest(name=name, content=content), self.host() as host:
                for archive in self.paths["archives"].iterdir():
                    if content is None:  # Its files can be listed, but not opened or examined.
                        (archive / name).chmod(0o600)
                        self.addCleanup((archive / name).chmod, 0o700)
                    else:
                        (archive / name).write_bytes(content)
                check, = self.submit(self.work(SIBLING), SIBLING)["stage_checks"]
                self.assertEqual("ready", check["status"])
                for entry in ENTRIES:
                    self.assertTrue(self.attempt(entry)["interruption"]["denied"])
                self.assertEqual([SIBLING], host.nodes)
                self.attempt(entry, *self.approval(self.hold()))
                self.assertEqual([SIBLING, NODE], host.nodes)

    def test_unexplained_or_damaged_record_blocks_what_it_may_concern(self):
        self.refuse()
        older = self.as_older_record()
        content = older.read_text()
        older.unlink()
        name = "0" * 64 + ".hold.json"
        for text in self.cases((content, "{", "[]", '{"category": "denied"}', "[" * 100_000)):
            with self.subTest(text=text[:20]), self.host() as host:
                record = self.folder / name
                record.write_text(text)
                for entry in ENTRIES:
                    self.assertIn(name, json.dumps(self.attempt(entry)))
                self.assertEqual([], host.nodes)
                self.assert_blocked()


class Histories(CheckCase):
    def test_no_sequence_of_changes_and_failures_bypasses_a_decision(self):
        """Fixed seeds. A refusal stays, one decision covers one request, and work can finish."""
        # Every gate seed failed while the versions of a gate shared one result and one decision.
        for node, seeds in ((NODE, range(8)), (GATE, (2, 6, 19, 38, 40, 52, 58, 62, 65, 79))):
            if node == GATE:
                self.cover()
            for seed in self.cases(seeds):
                with self.subTest(node=node, seed=seed):
                    self.follow(random.Random(seed), node)

    def follow(self, chance, node):
        replies = (*(answer,) * 4, "offline", "approval request timed out", *REFUSALS)
        reply, host, refused, lost, spent = chance.choice(replies), "codex", False, False, []
        with self.host(reply):
            finished = "output" in self.implemented(node)
        if self.records() and chance.random() < .7:
            self.as_older_record(node)  # As if 5.3 had made the first Check.
        for step in range(10):
            refused |= reply in REFUSALS
            held = self.hold(host, node)
            needs_decision = held and {"denied", "unconfirmed"} & set(held["categories"])
            self.assertTrue(not refused or "denied" in held["categories"], f"refusal lost before step {step}")
            action = chance.choice(["attempt"] * 4 + ["rework"] * 2 + ["replan", "restore", "switch", "lost", "damaged"])
            reply = chance.choice(replies) if action in ("attempt", "rework") else None
            with self.host(reply or answer) as provider:
                if action == "replan":
                    self.replan(OUTCOME, host)
                elif action == "restore":
                    self.restore(self.archive())
                elif action == "switch":
                    self.move() if host == "codex" else self.change("abcd")
                    host = "claude" if host == "codex" else "codex"
                elif action == "rework":
                    self.reopen(node)
                    finished, refused = "output" in self.implemented(node, host), False
                    if not lost:
                        self.assertEqual([node], provider.nodes, "a new version needs its own Check")
                elif action == "attempt":
                    approved = bool(held) and chance.random() < .6
                    flags = self.approval(held, f"decision {step}") if approved else ()
                    finished |= "output" in self.attempt(chance.choice(ENTRIES), *flags, host=host, node=node)
                    if approved:
                        self.assertEqual([node], provider.nodes)
                        spent.append(flags)
                    elif needs_decision:
                        self.assertEqual([], provider.nodes, "sent without a decision")
                else:
                    self.lose_owners(action)
                    lost = True
                if not provider.sent:
                    reply = None
                if held and action not in ("attempt", "rework"):
                    self.assertEqual([], provider.nodes, f"{action} resumed a stopped Check")
            finished &= action not in ("replan", "restore", "switch")
            with self.host() as provider:
                for flags in spent:
                    self.attempt(chance.choice(ENTRIES), *flags, host=host, node=node)
                if finished:
                    self.assertEqual("ready", self.attempt("automatic", host=host, node=node)["status"])
                self.assertEqual([], provider.nodes, "replayed a decision or a finished Check")
        held = self.hold(host, node)
        with self.host() as provider:
            self.attempt(chance.choice(ENTRIES), *(self.approval(held) if held else ()), host=host, node=node)
            sent = len(provider.sent)
            self.assertEqual(("ready", sent), (self.pending("--node", node, host=host)["status"], len(provider.sent)))


HOST = """
import json, os, sys, time
from pathlib import Path
scripts, log, boundary, reply = sys.argv[1:5]
sys.path.insert(0, scripts)
import pyramid, pyramid_cli_models, pyramid_stage_runner
from pyramid_errors import PyramidError

def worker(binding, prompt, project):
    if boundary == 'before host':
        os._exit(75)
    with open(log, 'a') as out:
        out.write(binding['node'] + '\\n')
        out.flush()
        os.fsync(out.fileno())
    if boundary == 'in host':
        os._exit(75)
    if boundary == 'slow':
        time.sleep(1)
    if reply != 'pass':
        raise PyramidError(reply)
    artifact = {'schema': 'audit-result-v1', 'target': binding['node'], 'result': 'pass',
                'checks': [{'id': 'check', 'result': 'passed', 'evidence': ['fixture']}],
                'affected_claims': [binding['node']], 'recommended_action': 'advance'}
    return json.dumps(artifact), {'requested': binding['model'], 'session': str(os.getpid()), 'turn': '1',
                                  'effective': binding.get('resolved', binding['model'])}

replace, unlink = os.replace, Path.unlink

def exiting_replace(src, dst):
    outcome = str(dst).endswith('.hold.json') and Path(log).exists()
    if boundary == 'after decision' and str(dst).endswith('.hold.json'):
        replace(src, dst)
        os._exit(75)
    if outcome and boundary == 'before outcome':
        os._exit(75)
    replace(src, dst)
    if outcome and boundary == 'after outcome':
        os._exit(75)

def exiting_unlink(path, *args, **kwargs):
    if boundary == 'before cleanup' and path.name.endswith('.hold.pending'):
        os._exit(75)
    return unlink(path, *args, **kwargs)

os.replace, Path.unlink = exiting_replace, exiting_unlink
pyramid_cli_models.run_worker = pyramid_stage_runner.run_worker = worker
sys.argv = ['pyramid', *sys.argv[5:]]
raise SystemExit(pyramid.main())
"""


class ProcessExits(CheckCase):
    """Real processes exit or race. They share one append-only call log."""

    def command(self, entry, *flags, boundary="", reply="pass"):
        self.t.count += 1
        args = (["pending-checks"] if entry == "automatic" else
                ["run", "--operation", "audit", "--input", self.t.input,
                 "--output", self.t.files / f"process-{self.t.count}.json"])
        return subprocess.Popen(
            [sys.executable, "-B", "-c", HOST, *map(str, (
                routing.PLUGIN / "scripts", self.log, boundary, reply, "models", *args, "--host", "codex",
                "--node", NODE, *flags, "--project", self.t.root, "--json"))],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=dict(os.environ, PYRAMID_USAGE="off"))

    def process(self, entry, *flags, **kwargs):
        process = self.command(entry, *flags, **kwargs)
        _, err = process.communicate(timeout=30)
        self.assertIn(process.returncode, (0, 1, 2, 75), err)

    def calls(self):
        return len(self.log.read_text().splitlines()) if self.log.exists() else 0

    @property
    def log(self):
        return self.t.files / (self.t.root.name + ".calls")

    def test_process_exit_never_repeats_a_request_without_a_decision(self):
        self.implement()
        boundaries = {"after decision": 0, "before host": 0, "in host": 1, "before outcome": 1, "after outcome": 1,
                      "before cleanup": 1}
        for (boundary, sent), entry, prior in self.cases(
                [(b, e, p) for b in boundaries.items() for e in ENTRIES for p in (False, True)
                 if p or b[0] != "after decision"]):
            with self.subTest(boundary=boundary, entry=entry, approved=prior):
                flags = ()
                if prior:
                    with self.host("approval denied"):
                        self.pending()
                    flags = self.approval(self.pending(), "first")
                self.process(entry, *flags, boundary=boundary, reply="approval denied")
                self.assertEqual(sent, self.calls())
                with self.host() as host:
                    for again in ENTRIES:
                        self.attempt(again)
                        self.attempt(again, *flags)
                    self.assertEqual([], host.nodes)
                    self.attempt(entry, *self.approval(self.hold(), "after inspection"))
                    self.assertEqual([NODE], host.nodes)

    def test_process_exit_after_a_completed_check_keeps_its_candidate(self):
        self.implement()
        for entry in self.cases(ENTRIES):
            with self.subTest(entry=entry), self.host() as host:
                self.process(entry, boundary="before cleanup")
                self.assertEqual(1, self.calls())
                check = self.pending()
                self.assertEqual(("ready", []), (check["status"], host.nodes))
                self.assertEqual("pass", self.accept(NODE, check)["status"])

    def test_two_processes_cannot_spend_the_same_decision(self):
        self.refuse()
        for entries in self.cases(combinations_with_replacement(ENTRIES, 2)):
            with self.subTest(entries=entries):
                flags = self.approval(self.pending())
                racing = [self.command(entry, *flags, boundary="slow") for entry in entries]
                results = [process.communicate(timeout=30) for process in racing]
                self.assertEqual(1, self.calls(), results)
                with self.host() as host:
                    for entry in ENTRIES:
                        self.attempt(entry, *flags)
                    self.assertEqual([], host.nodes)


if __name__ == "__main__":
    unittest.main()
