"""Check decisions across entry points, providers, plan changes and process exits.

Each simulated inference is counted where the provider would receive it.
"""
import io
import json
import os
import shutil
import subprocess
import sys
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

import jsonschema
import test_model_routing as routing
import test_reselection_workflows as flows
import pyramid_storage
from pyramid_errors import PyramidError
from pyramid_files import load_json, project_paths, write_json
from pyramid_state import canonical_sha256
from pyramid_verification import MAX_OBSERVATION_ARTIFACTS
from test_reselection_workflows import NODE, SIBLING, answer

ENTRIES = ("automatic", "direct")
REFUSALS = {"approval denied": "denied",
            "approval denied: private source disclosure": "disclosure",
            "approval denied: missing evidence proof": "proof",
            "approval denied: destructive action side-effect": "side-effect",
            "cyberPolicy": "policy"}


def sections(prompt):
    return json.loads(prompt.split("\nStage context:\n")[-1])


def wants_context(binding, prompt, project):
    """Ask for the first record the packet only references, unless it was supplied."""
    memory = sections(prompt)
    if "resolved_context" in memory:
        return answer(binding, prompt, project)
    entry = next(e for e in memory["background"] if "value" not in e and "value_from" not in e)
    _, observed = answer(binding, prompt, project)
    return json.dumps({"status": "needs_context", **entry, "key": "claim"}), dict(observed, session="first")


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


class CheckCase(flows.WorkflowCase):
    copies = 0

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

    def attempt(self, entry, *flags, host="codex"):
        """Use one entry point for the original task and return its machine-readable outcome."""
        if entry == "direct":
            return self.direct(*flags, host=host)
        data = self.main("models", "pending-checks", "--host", host, "--node", NODE, *flags)[1]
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
        packet = self.cli("take", "--node", SIBLING, "--actor", "worker")["packet"]
        out = self.t.worker(self.t.result(SIBLING, packet), "work", SIBLING, host=host)[0]
        check, = self.submit(out, SIBLING)["stage_checks"]
        return self.cli("audit", "--node", SIBLING, "--actor", "checker", "--result", "pass", "--evidence",
                        check["output"], "--expected-guard", check["model_run"]["binding"]["guard"])

    def replan(self, node=SIBLING, host="codex"):
        """Retitle one task. The other task keeps its implementation event."""
        plan = load_json(self.paths["plan"])
        plan["revision"] += 1
        task = next(n for n in plan["nodes"] if n["id"] == node)
        task["title"] += " again"
        out = self.t.worker(plan, "replan", host=host)[0]
        self.cli("replan", "--plan", out, "--actor", "planner", "--reason", "unrelated", "--apply")

    def archive(self):
        return self.cli("archive", "--actor", "owner", "--reason", "save")["archive_id"]

    def restore(self, archive):
        self.cli("restore", "--archive", archive, "--actor", "owner", "--reason", "resume")

    def held(self, host="codex", roles="ebcd"):
        return self.cli(*self.args(roles, host))["orphaned"]["held_checks"]

    def records(self):
        folder = self.paths["meta"] / "model-runs/checks"
        return {p.name: load_json(p) for p in folder.glob("*.hold.*")}

    def assert_blocked(self, host="codex"):
        """Neither entry sends without a decision. One current decision sends once."""
        for entry in self.cases(ENTRIES):
            with self.host() as provider:
                for attempt in (entry, *ENTRIES):
                    self.attempt(attempt, host=host)
                self.assertEqual([], provider.nodes, f"unapproved send from {entry}")
                self.attempt(entry, *self.approval(self.pending(host=host)), host=host)
                self.assertEqual([NODE], provider.nodes)


class Decisions(CheckCase):
    def test_completed_direct_audit_is_not_repeated_by_a_sweep(self):
        for first, budget in self.cases([(r, b) for r in ("approval denied", "offline")
                                         for b in ((), ("--context-bytes", 40000))]):
            with self.subTest(first=first, budget=budget):
                with self.host(first):
                    self.submit(self.work())
                flags = self.approval(self.pending()) if first == "approval denied" else ()
                with self.host() as host:
                    self.direct(*flags, *budget)
                    self.assertEqual([NODE], host.nodes)
                    self.pass_sibling()
                    self.assertEqual([NODE, SIBLING], host.nodes)
                    ready = self.pending()
                    self.assertEqual(("ready", [NODE, SIBLING]), (ready["status"], host.nodes))
                    self.assertEqual("pass", self.cli(
                        "audit", "--node", NODE, "--actor", "checker", "--result", "pass", "--evidence",
                        ready["output"], "--expected-guard", ready["model_run"]["binding"]["guard"])["status"])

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
        declared = ("--recipient", "fixture", "--data-class", "synthetic")
        oversized = self.t.files / "oversized.json"
        write_json(oversized, {"proofs": [{"run": {"observations": [
            {"artifacts": ["file"] * (MAX_OBSERVATION_ARTIFACTS + 1)}]}}]})
        for category in self.cases(("disclosure", "proof")):
            with self.subTest(category=category), self.host() as host:
                consent = self.t.files / f"consent-{category}.json"

                def record_consent():
                    preview = self.t.files / f"preview-{category}.json"
                    write_json(preview, self.cli("models", "preflight", "--host", "codex", "--operation", "audit",
                                                 "--node", NODE, "--input", self.t.input, *declared))
                    self.cli("models", "consent", "--host", "codex", "--preview", preview, "--decision",
                             "allow-prompt", "--reference", "owner", "--consent-file", consent)

                record_consent()
                flags = (*declared, "--consent-file", consent)
                if category == "disclosure":
                    self.restore(self.archive())
                spent = self.approval(self.pending())
                wrong = {"instructions": oversized} if category == "proof" else {}
                stopped = self.direct(*spent, *(() if wrong else flags), **wrong)
                self.assertEqual((category, []), (stopped["interruption"]["category"], host.nodes))
                consent.unlink()
                record_consent()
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
            jsonschema.validate(report["interruption"],
                                load_json(routing.PLUGIN / "schemas/interruption.schema.json"))

    def test_denied_outcome_audit_survives_an_unrelated_replan(self):
        self.implement()
        with self.host("approval denied") as host:
            self.direct(node="OUTCOME-010")
            self.assertEqual(["OUTCOME-010"], host.nodes)
        with self.host() as host:
            self.replan()
            self.assertFalse(self.direct(node="OUTCOME-010").get("output"))
            self.assertEqual([], [n for n in host.nodes if n == "OUTCOME-010"])


class AddedContext(CheckCase):
    def prepare(self, plan):
        # These notes exceed the default packet. The last ones are only referenced.
        plan["evidence"] += [
            {"id": f"EV-1{i:02}", "claim": f"Observation {i}. " + "detail " * 400, "source": "log",
             "confidence": "high", "freshness": "Repository observation", "supports": [NODE], "contradicts": []}
            for i in range(24)]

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


class OlderRecords(CheckCase):
    """Records written by 5.3 name neither the task nor its implementation."""

    @contextmanager
    def older_runtime(self):
        """5.3 restores a routed archive without starting a selection generation."""
        identity = pyramid_storage.canonical_context_id

        def without_generation(plan, state):
            state.pop("selection_generation", None)
            return identity(plan, state)

        with patch.object(pyramid_storage, "canonical_context_id", without_generation):
            yield

    def as_older_record(self, category=None):
        """Store the current stop as 5.3 does, under the digest of its whole binding."""
        binding, _ = routing.runner.active_binding(self.t.root, "audit", NODE, 49152)
        binding.pop("selection_generation", None)
        record, = self.records().values()
        folder = self.paths["meta"] / "model-runs/checks"
        for path in folder.glob("*.hold.*"):
            path.unlink()
        older = folder / (canonical_sha256(binding) + ".hold.json")
        write_json(older, {k: record[k] for k in ("schema", "category", "next_action", "automatic_retry",
                                                  "authorizes_action")})
        return older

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

        def amend():
            claim()
            target = self.t.root / "notes.txt"
            target.write_text("context")
            proposal = self.t.files / "amendment.json"
            write_json(proposal, {"schema": "pyramid-amendment-v1", "task": SIBLING, "reason": "needed context",
                                  "add_write_paths": [], "add_context_paths": ["notes.txt"],
                                  "boundary_review": "No change of authority."})
            token = self.cli("amend", "--proposal", proposal, "--actor", "worker", "--preview")["amendment_id"]
            self.cli("amend", "--proposal", proposal, "--actor", "worker", "--apply", "--expected-amendment", token)

        def expand():
            proposal = load_json(routing.PLUGIN / "assets/example-expansion.json")
            proposal["base_graph_version"] = load_json(self.paths["state"])["graph_version"]
            out = self.t.worker(proposal, "expand", proposal["target"])[0]
            digest = self.cli("expand", "--proposal", out, "--actor", "planner", "--preview")["proposal_sha256"]
            self.cli("expand", "--proposal", out, "--actor", "planner", "--apply", "--approved-by", "owner",
                     "--approval-reference", "review", "--approved-proposal-sha256", digest)

        def next_intent():
            archive = self.archive()
            plan = dict(self.t.plan, plan_id="PLAN-002")
            out = self.t.worker(plan, "plan")[0]
            command = ("new-intent", "--plan", out, "--actor", "owner", "--reason", "next")
            preview = self.cli(*command, "--preview")
            self.cli(*command, "--apply", "--approved-by", "owner", "--approval-reference", "review",
                     "--approved-new-intent-sha256", preview["new_intent_sha256"])
            self.restore(archive)

        def reopen():
            with self.host() as host:
                self.pass_sibling()
                self.assertEqual([SIBLING], host.nodes)
            self.cli("reopen", "--node", SIBLING, "--actor", "owner", "--reason", "regression")

        changes = {"claim": claim, "pause": pause, "amend": amend, "expand": expand, "reopen": reopen,
                   "replan twice": lambda: (self.replan(), self.replan()), "restore": lambda: self.restore(self.archive()),
                   "next intent": next_intent, "reselect": lambda: (self.move(), self.change("abcd"))}
        for name in self.cases(changes):
            with self.subTest(change=name):
                changes[name]()
                self.assertEqual(1, self.held())
                self.assert_blocked()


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
    """Separate processes share one append-only call log."""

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
        out, err = process.communicate(timeout=30)
        self.assertIn(process.returncode, (0, 1, 2, 75), err)
        return out

    def calls(self):
        return len(self.log.read_text().splitlines()) if self.log.exists() else 0

    @property
    def log(self):
        return self.t.files / (self.t.root.name + ".calls")

    def test_process_exit_never_repeats_a_request_without_a_decision(self):
        self.implement()
        boundaries = {"before host": 0, "in host": 1, "before outcome": 1, "after outcome": 1, "before cleanup": 1}
        for (boundary, sent), entry, prior in self.cases(
                [(b, e, p) for b in boundaries.items() for e in ENTRIES for p in (False, True)]):
            with self.subTest(boundary=boundary, entry=entry, approved=prior):
                flags = ()
                if prior:
                    with self.host("approval denied"):
                        self.pending()
                    flags = self.approval(self.pending(), "first")
                self.process(entry, *flags, boundary=boundary, reply="approval denied")
                self.assertEqual(sent, self.calls())
                for again in ENTRIES:
                    self.process(again)
                    self.process(again, *flags)
                self.assertEqual(sent, self.calls())
                self.process(entry, *self.approval(self.pending(), "after inspection"))
                self.assertEqual(sent + 1, self.calls())

    def test_two_processes_cannot_spend_the_same_decision(self):
        self.refuse()
        for entries in self.cases([(a, b) for a in ENTRIES for b in ENTRIES]):
            with self.subTest(entries=entries):
                flags = self.approval(self.pending())
                racing = [self.command(entry, *flags, boundary="slow") for entry in entries]
                results = [process.communicate(timeout=30) for process in racing]
                self.assertEqual(1, self.calls(), results)
                for entry in ENTRIES:
                    self.process(entry, *flags)
                self.assertEqual(1, self.calls())


if __name__ == "__main__":
    unittest.main()
