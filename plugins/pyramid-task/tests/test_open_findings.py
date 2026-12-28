"""The findings that the preview of a model change lists. The owner decides with all of them in view."""
import hashlib
import json
import os
import shutil
import subprocess
import unittest
from itertools import product
from pathlib import Path
from unittest.mock import Mock, patch

import jsonschema
import test_check_authorization as checks
import pyramid_audit_rules
import pyramid_check_legacy
import pyramid_open_findings
import pyramid_storage
import pyramid_task_commands
from pyramid_errors import PyramidError
from pyramid_files import load_json, utc_now, write_json
from pyramid_state import canonical_sha256, invalidate_dependent_claims
from test_check_authorization import (ENTRIES, GATE, NODE, OUTCOME, OUTDATED, SIBLING, answer, asks_for, finds_a_defect,
                                      needs_proof, routing, supplies_proof)

INTENT = "INTENT-001"


def with_note(text, reply=answer):
    """The same answer with one finding for the next worker."""
    def replied(*request):
        artifact, observed = reply(*request)
        return json.dumps({**json.loads(artifact), "continuation_notes": [text]}), observed
    return replied


class FindingCase(checks.CheckCase):
    def dropped(self, roles=None):
        """What a change to other models would retire."""
        changed = load_json(self.paths["plan"])["model_policy"]["roles"]["plan"] == "e"
        return self.cli(*self.args(roles or ("abcd" if changed else "ebcd")))["dropped_notes"]

    def listed(self, *roles):
        """Where each readable finding comes from and what it says."""
        return [(entry["node"], entry["operation"], *entry["notes"], *(c["id"] for c in entry.get("failed_checks", ())))
                for entry in self.dropped(*roles) if "notes" in entry]

    def problems(self, *roles):
        return [(entry["node"], entry["unreadable"]) for entry in self.dropped(*roles) if "unreadable" in entry]

    def report(self, operation, node, *notes):
        return self.t.worker({"continuation_notes": notes}, operation, node)[1]

    def reach(self, node):
        """Pass everything that an audit of this node needs."""
        if node in (GATE, OUTCOME, INTENT):
            self.cover()
        if node in (OUTCOME, INTENT):
            self.accept(GATE, self.check(GATE))
        if node == INTENT:
            self.accept(OUTCOME, self.check(OUTCOME))

    def check(self, node, reply=answer):
        """The automatic Check of a new implementation. Nobody implements an outcome or an intent."""
        with self.host(reply) as host:
            check = self.direct(node=node) if node in (OUTCOME, INTENT) else self.implemented(node)
            self.assertEqual([node], host.nodes)
        return check

    def direct(self, *flags, node=NODE, **options):
        report = super().direct(*flags, node=node, **options)
        if "output" in report:
            self.assert_names_every_finding(node, report)
        return report

    def scans(self, node, *flags):
        entries = self.main("models", "pending-checks", "--host", "codex", *flags)[1]["stage_checks"]
        jsonschema.validate(entries, self.schema("stage-checks"))
        for entry in entries:
            self.assert_names_every_finding(entry["node"], entry)
        return [entry for entry in entries if entry["node"] == node]

    def assert_names_every_finding(self, node, report):
        """Beside its own result it tells what the preview lists for the node, and where to read that."""
        files = [*self.folder.glob("*.json"), *(self.paths["meta"] / "model-runs").glob("*.json")]
        reason = report.get("reason", "")
        described = ("Another result of this version", "Refused 5.3.0 Check", "A saved Check file cannot be verified")
        self.assertEqual(any(text in reason for text in described), "Inspect them before you submit a result" in reason)
        text = " ".join([*report.get("blockers", ()), reason])
        for entry in self.dropped():
            digest = entry.get("output_sha256") or entry.get("refused", {}).get("output_sha256")
            if (entry["node"], entry.get("operation")) != (node, "audit") or \
                    digest and digest == report.get("model_run", {}).get("output_sha256"):
                continue
            self.assertIn(entry.get("unreadable", ""), text)
            self.assertIn(entry.get("refused", {}).get("reason", ""), text)
            if digest:
                named = [load_json(path) for path in files if str(path) in text and str(path) not in entry.get("unreadable", "")]
                self.assertIn(digest, [value for saved in named for value in (canonical_sha256(saved),
                                                                              saved.get("output_sha256"))])

    def assert_refused(self, node, check, verdict="pass"):
        """No model is asked again while the packet stays the same, and the owner still sees what the result found."""
        before, digest = self.ledger(), check["model_run"]["output_sha256"]
        with self.assertRaises((PyramidError, OSError)) as refused:
            self.accept(node, check, verdict)
        self.assertEqual(before, self.ledger())
        reason, result = str(refused.exception), load_json(Path(check["output"]))
        with self.host() as host:
            for flags in ((), ("--node", node), ("--node", node, "--context-bytes", 100_000)):
                reports = [(entry["status"], any(reason in text for text in entry["blockers"]))
                           for entry in self.scans(node, *flags)]
                self.assertEqual([("waiting", True)] * (node in (NODE, GATE)), reports)  # Others have no automatic Check.
            self.assertNotIn(node, host.nodes)
        entry, = (entry for entry in self.dropped() if digest in json.dumps(entry))
        failed = [c for c in result["checks"] if c["result"] == "failed"]
        self.assertEqual({"node": node, "operation": "audit", "notes": result["continuation_notes"],
                          "refused": {"output_sha256": digest, "reason": reason},
                          **({"failed_checks": failed} if failed else {})}, entry)
        return reason

    def assert_offered(self, node, check, verdict="pass", status="pass"):
        """Only its digest at the top of an entry says that a result can be submitted."""
        digest = check["model_run"]["output_sha256"]
        self.assertEqual([digest] * (node in (NODE, GATE)),
                         [entry["model_run"]["output_sha256"] for entry in self.scans(node, "--node", node)])
        self.assertIn(digest, [entry.get("output_sha256") for entry in self.dropped()])
        self.assertEqual(status, self.accept(node, check, verdict)["status"])


class WorkerNotes(FindingCase):
    def test_every_open_note_is_listed_with_its_node(self):
        self.assertEqual([], self.dropped())
        self.report("advise", NODE, "The legacy format breaks", "Is version 2 still in use?")
        self.cli("take", "--node", NODE, "--actor", "worker")  # A claim keeps the advice from before it.
        self.report("review", SIBLING, "Two contracts disagree")
        self.report("advise", "TASK-201", "Settled by the next answer")
        self.report("advise", "TASK-201")
        self.report("advise", None, "The goal needs a date")
        preview = self.cli(*self.args())
        self.assertEqual([(None, "advise", "The goal needs a date"), (SIBLING, "review", "Two contracts disagree"),
                          (NODE, "advise", "The legacy format breaks", "Is version 2 still in use?")], self.listed())
        self.report("review", NODE, "It also loses dates")
        with self.assertRaisesRegex(PyramidError, "Review changes again"):
            self.cli(*self.args(preview=preview))
        self.change()
        for node in (NODE, SIBLING, None):
            self.assertEqual([], self.t.context("review", node)["worker_notes"])
        self.assertEqual([], self.dropped("abcd"))

    def test_damaged_note_hides_no_other_finding(self):
        """The next worker must not start without it. The preview names the file and lists what the others prove."""
        run = self.report("advise", NODE, "damaged later")
        index, = (self.folder.parent / "notes").iterdir()
        files = [path.relative_to(self.t.root) for path in (index, self.receipt(run))]
        for path, claimed in self.cases(product(files, (False, True))):
            with self.subTest(path=path.parent.name, claimed=claimed):
                if claimed:  # Then the advice comes from before the claim.
                    self.cli("take", "--node", NODE, "--actor", "worker")
                self.report("review", NODE, "same task")
                self.report("review", SIBLING, "another task")
                (self.t.root / path).write_text("{")
                proven = [(NODE, "advise", "damaged later")] if path.parent.name == "notes" else []
                self.assertEqual([(SIBLING, "review", "another task"), *proven, (NODE, "review", "same task")],
                                 self.listed())
                (node, problem), = self.problems()
                self.assertEqual(NODE, node)
                self.assertIn(path.name, problem)
                with self.assertRaises(PyramidError):
                    self.t.context("review", NODE)
                self.assertEqual("applied", self.change()["status"])

    def test_damaged_file_hides_no_parallel_finding(self):
        """Two reviewers who could not see each other share one index."""
        runs = []
        runs.append(self.t.worker({"continuation_notes": ["first"]}, "review", NODE,
                                  changed=lambda: runs.append(self.report("review", NODE, "second")))[1])
        for run in self.cases((*runs, None)):
            path = self.receipt(run) if run else next((self.folder.parent / "notes").iterdir())
            left = {"first", "second"} - set(run["continuation_notes"] if run else ())
            with self.subTest(left=left):
                path.unlink() if run else path.write_text("{")
                self.assertCountEqual([(NODE, "review", text) for text in left], self.listed())
                (node, problem), = self.problems()
                self.assertEqual(NODE, node)
                self.assertIn(path.name, problem)

    def test_damaged_index_also_lists_what_a_later_answer_settled(self):
        """Nobody else can tell which findings are still open."""
        self.report("advise", NODE, "settled by the next answer")
        self.report("advise", NODE)
        self.report("advise", SIBLING, "of another node")
        self.assertEqual([(SIBLING, "advise", "of another node")], self.listed())
        for path in (self.folder.parent / "notes").iterdir():
            path.write_text("{")
        self.assertEqual([(SIBLING, "advise", "of another node"), (NODE, "advise", "settled by the next answer")],
                         self.listed())
        self.assertEqual([SIBLING, NODE], [node for node, _ in self.problems()])

    def test_missing_index_hides_no_finding(self):
        """The next worker gets none of the findings then, but the receipts still prove them."""
        self.report("advise", NODE, "from before the claim")
        self.cli("take", "--node", NODE, "--actor", "worker")
        self.report("review", SIBLING, "of another node")
        self.report("advise", None, "of the whole intent")
        expected, names = self.listed(), sorted(path.name for path in (self.folder.parent / "notes").iterdir())
        self.assertEqual((3, 3), (len(expected), len(names)))
        for missing in self.cases((*names, None)):
            folder = self.folder.parent / "notes"
            with self.subTest(missing=missing):
                (folder / missing).unlink() if missing else shutil.rmtree(folder)
                self.assertEqual(expected, self.listed())
                self.assertCountEqual([missing] if missing else names,
                                      [Path(problem).name for _, problem in self.problems()])

    def test_unreadable_folder_is_reported_once(self):
        """Since Python 3.14 a file that nobody may look up does not exist for `Path.exists`."""
        self.report("advise", NODE, "cannot be opened")
        self.report("review", SIBLING, "cannot be opened either")
        folder = self.folder.parent / "notes"
        self.addCleanup(folder.chmod, 0o700)
        for mode in (0, 0o600):
            folder.chmod(mode)
            with self.subTest(mode=oct(mode)), \
                    patch.object(Path, "exists", lambda path, **_: os.path.exists(path)), \
                    patch.object(Path, "is_file", lambda path, **_: os.path.isfile(path)):
                self.assertEqual([(SIBLING, "review", "cannot be opened either"), (NODE, "advise", "cannot be opened")],
                                 self.listed())
                (node, problem), = self.problems()
                self.assertIsNone(node)
                self.assertIn(str(folder), problem)
                with self.assertRaises((PyramidError, OSError)):
                    self.t.context("review", NODE)


class CheckResults(FindingCase):
    def test_finding_of_an_unsubmitted_check_is_listed(self):
        """A task, a gate, an outcome and the intent. Nothing of it reaches the new models."""
        replies = (answer, ()), (answer, ("rollback is untested",)), (finds_a_defect, ()), (finds_a_defect, ("it loses dates",))
        for node, (reply, notes) in self.cases(product((NODE, GATE, OUTCOME, INTENT), replies)):
            with self.subTest(node=node, reply=reply.__name__, notes=notes):
                self.reach(node)
                check = self.check(node, with_note(*notes, reply=reply) if notes else reply)
                failed = [c for c in load_json(Path(check["output"]))["checks"] if c["result"] == "failed"]
                self.assertEqual(reply is finds_a_defect, bool(failed))
                finding = {"node": node, "operation": "audit", "notes": [*notes],
                           "output_sha256": check["model_run"]["output_sha256"],
                           **({"failed_checks": failed} if failed else {})}
                self.assertEqual([finding] if notes or failed else [], self.dropped())
                jsonschema.validate(load_json(self.receipt(check["model_run"])), self.schema("model-run"))
                self.change()
                self.assertEqual([], self.dropped("abcd"))
                with self.assertRaisesRegex(PyramidError, "Missing verified"):
                    self.accept(node, check, "fail" if failed else "pass")
                with self.host() as host:
                    self.direct(node=node)
                    (_, prompt), = host.sent
                    for note in notes:
                        self.assertNotIn(note, prompt)

    def test_submitted_result_is_closed(self):
        """The ledger keeps what it said, whichever version saved its receipt."""
        for node, reply, older in self.cases(product((NODE, GATE, OUTCOME), (answer, finds_a_defect), (False, True))):
            with self.subTest(node=node, reply=reply.__name__, older=older):
                self.reach(node)
                check = self.check(node, with_note("rollback is untested", reply))
                if older:
                    self.as_5_3_receipt(check["model_run"])
                self.assertEqual(1, len(self.listed()))
                submit = self.submit_before_upgrade if older else self.accept
                submit(node, check, "pass" if reply is answer else "fail")
                self.assertEqual([], self.dropped())
                self.receipt(check["model_run"]).write_text("{")
                self.assertEqual([], self.dropped())

    def test_submitted_result_retires_the_others_of_its_node(self):
        """An unsubmitted 5.3 finding stays visible as refused while its binding still matches."""
        verdicts = (answer, "pass"), (finds_a_defect, "fail"), (needs_proof, "fail")
        cases = (case for case in product((NODE, GATE, OUTCOME), verdicts, (False, True))
                 if case[:2] != (OUTCOME, verdicts[2]))  # Only executable work can wait for proof.
        for node, (reply, verdict), older in self.cases(cases):
            with self.subTest(node=node, first=reply.__name__, older=older):
                self.reach(node)
                if node != OUTCOME:
                    with self.host("offline"):
                        self.implemented(node)
                with self.host(with_note("first", reply), with_note("second", finds_a_defect)):
                    first, second = self.direct(node=node), self.direct(node=node)
                if older:
                    self.as_5_3_receipt(second["model_run"])
                waiting = node, "audit", "second", "link"
                self.assertIn(waiting, self.listed())
                self.assertEqual(2, len(self.listed()))
                legacy = older and node == GATE
                self.assertEqual(legacy, any("refused" in e for e in self.dropped()))
                self.accept(node, first, verdict)
                before = self.ledger()
                # Passing an outcome leaves its contributors unchanged. Its other 5.3 result
                # still matches the guard, but the ledger no longer proves it.
                refused = legacy or older and node == OUTCOME and verdict == "pass"
                self.assertEqual([waiting] if refused else [], self.listed())
                with self.assertRaisesRegex(PyramidError, f"Stale audit guard|{OUTDATED}") as error:
                    self.accept(node, second, "fail")
                if refused:
                    entry, = self.dropped()
                    self.assertEqual(str(error.exception), entry["refused"]["reason"])
                self.assertEqual(before, self.ledger())

    def test_result_stays_valid_while_nothing_changes_its_node(self):
        """Notes, further Checks and a failed audit of the whole intent concern neither a gate nor an outcome."""
        for node in self.cases((GATE, OUTCOME)):
            with self.subTest(node=node):
                self.reach(node)
                check = self.check(node, with_note("rollback is untested"))
                self.report("review", node, "another opinion")
                with self.host(finds_a_defect, finds_a_defect, "approval denied") as host:
                    self.direct(node=node)
                    self.accept(INTENT, self.direct(node=INTENT), "fail")
                    self.assertTrue(self.direct(node=node)["interruption"]["denied"])
                    self.cli("models", "pending-checks", "--host", "codex")
                    self.assertEqual([node, INTENT, node], host.nodes)
                self.cli("compile")
                self.assertIn((node, "audit", "rollback is untested"), self.listed())
                self.assertEqual("pass", self.accept(node, check)["status"])

    def test_result_of_an_earlier_version_is_closed(self):
        """The versions of a gate share one binding. Only a versioned receipt distinguishes them."""
        for node, older in self.cases(product((NODE, GATE), (False, True))):
            with self.subTest(node=node, older=older):
                self.reach(node)
                check = self.check(node, with_note("first version"))
                if older:
                    self.as_5_3_receipt(check["model_run"])
                self.reopen(node)
                expected = [(node, "audit", "first version")] if older and node == GATE else []
                self.assertEqual(expected, self.listed())
                self.check(node, with_note("second version"))
                self.assertCountEqual([*expected, (node, "audit", "second version")], self.listed())

    def test_replaced_result_keeps_its_finding(self):
        """Both results can still be submitted, so both files stay. Without a file the receipt keeps what it said."""
        self.implement()
        with self.host(with_note("first", finds_a_defect), with_note("second")) as host:
            self.direct()
            self.direct()
            self.assertEqual([NODE] * 2, host.nodes)
        findings = [(NODE, "audit", "first", "link"), (NODE, "audit", "second")]
        self.assertCountEqual(findings, self.listed())
        saved = [path for path in self.folder.glob("*.json") if "continuation_notes" in load_json(path)]
        self.assertEqual(2, len(saved))
        for path in saved:
            path.write_text("{")
        self.assertCountEqual(findings, self.listed())
        self.assertEqual([NODE] * 2, [node for node, _ in self.problems()])
        for path in saved:
            path.unlink()
        self.assertCountEqual(findings, self.listed())

    def test_result_without_a_receipt_ends_with_the_next_check(self):
        """Nobody can submit it. The preview names the file until another Check replaces it."""
        self.implement()
        for entry in self.cases(checks.ENTRIES):
            with self.subTest(entry=entry), self.host(with_note("unproven"), with_note("proven")):
                self.receipt(self.attempt(entry)["model_run"]).unlink()
                (node, problem), = self.problems()
                self.assertEqual((NODE, []), (node, self.listed()))
                self.assertIn("No receipt proves", problem)
                self.attempt(entry)
                self.assertEqual(([(NODE, "audit", "proven")], []), (self.listed(), self.problems()))

    def test_unlistable_receipts_change_no_report(self):
        """The saved result still counts. Its report says that it may not name everything."""
        self.implement()
        with self.host(with_note("first", finds_a_defect), answer):
            self.direct()
            check = self.direct()
        folder = self.paths["meta"] / "model-runs"
        self.addCleanup(folder.chmod, 0o700)
        folder.chmod(0o300)
        with self.host() as host:
            ready = self.pending()
            self.assertEqual(("ready", check["model_run"], []), (ready["status"], ready["model_run"], host.nodes))
            self.assertRegex(ready["reason"], f"Cannot list every other result of this version.*{folder}")

    def test_report_of_a_running_check_names_nothing(self):
        """The session that runs it reports the result together with all other findings."""
        self.implement()
        reports = []

        def attempt(*request):
            reports.append(self.pending())
            return answer(*request)

        with self.host(with_note("first"), attempt):
            self.direct()
            self.direct()
        self.assertEqual([("running", None)], [(report["status"], report.get("reason")) for report in reports])

    def test_unreadable_result_is_not_called_a_finding(self):
        """Nobody knows what it says. The report names the file and the damage."""
        self.implement()
        with self.host(with_note("first"), answer):
            first, check = self.direct()["model_run"]["output_sha256"], self.direct()["model_run"]
        damaged, = (path for path in self.folder.glob("*.json") if canonical_sha256(load_json(path)) == first)
        damaged.write_text("{")
        with self.host() as host:
            report = self.pending()
            self.assertEqual(("ready", check, []), (report["status"], report["model_run"], host.nodes))
        self.assertEqual(1, report["reason"].count("Another result of this version"))
        self.assertEqual(1, report["reason"].count(str(damaged)))
        entry, = self.dropped()
        self.assertIn(str(damaged), entry["unreadable"])
        self.assertEqual(["first"], entry["notes"])

    def test_damaged_receipt_after_rework_does_not_claim_the_current_version(self):
        self.cover()
        check = self.check(GATE, with_note("previous"))
        self.receipt(check["model_run"]).write_text("{")
        self.reopen(GATE)
        new = self.check(GATE)
        self.assertIn(check["output"], new["reason"])
        self.assertNotIn("of this version", new["reason"])

    def test_automatic_check_damage_is_listed_once(self):
        for node, part in self.cases(product((NODE, GATE), ("result", "receipt"))):
            with self.subTest(node=node, damaged=part):
                self.reach(node)
                check = self.check(node, with_note("not checked", finds_a_defect))
                receipt, output = self.receipt(check["model_run"]), Path(check["output"])
                (output if part == "result" else receipt).write_text("{")
                entry, = self.dropped()
                self.assertIn(str(output), entry["unreadable"])
                if part == "receipt":
                    self.assertIn(str(receipt), entry["unreadable"])
                    self.assertNotIn("notes", entry)
                else:
                    self.assertEqual(["not checked"], entry["notes"])
                    self.assertEqual("link", entry["failed_checks"][0]["id"])

    def test_bare_candidate_does_not_identify_one_of_two_missing_outputs(self):
        self.implement()
        with self.host(with_note("first", finds_a_defect), with_note("second")):
            first, second = self.direct(), self.direct()
        kept, = self.folder.glob("*.*.json")
        candidate = kept.with_name(kept.name.split(".")[0] + ".json")
        self.assertEqual(load_json(Path(first["output"])), load_json(kept))
        self.assertEqual(load_json(Path(second["output"])), load_json(candidate))
        kept.unlink()
        candidate.write_text("{")
        normal = self.cli(*self.args())
        listed = pyramid_open_findings.listed
        with patch.object(pyramid_open_findings, "listed", lambda *a: list(reversed(listed(*a)))):
            self.assertEqual(normal, self.cli(*self.args()))
        self.assertCountEqual([["first"], ["second"]], [e["notes"] for e in normal["dropped_notes"]])
        self.assertTrue(all("unreadable" not in e for e in normal["dropped_notes"]))
        warning, = normal["unmatched_check_files"]
        self.assertEqual(NODE, warning["node"])
        self.assertIn(str(candidate), warning["unreadable"])
        candidate.unlink()
        self.assertNotEqual(normal["preview_sha256"], self.cli(*self.args())["preview_sha256"])

    def test_report_of_an_outdated_result_names_nothing_of_the_next_version(self):
        """Another session can rework the first task while the same scan checks the second one."""
        for node in (NODE, SIBLING):
            with self.host("offline"):
                self.submit(self.work(node), node)

        def meanwhile(*request):
            self.reopen()
            with self.host("offline", with_note("next version")):
                self.submit(self.work())
                self.direct()
            return answer(*request)

        with self.host(with_note("first version"), meanwhile):
            reports = self.main("models", "pending-checks", "--host", "codex")[1]["stage_checks"]
        self.assertEqual([(NODE, "ready", None), (SIBLING, "ready", None)],
                         [(entry["node"], entry["status"], entry.get("reason")) for entry in reports])
        self.assertEqual([(NODE, "audit", "next version")], self.listed())

    def test_report_of_an_outdated_gate_names_nothing_of_the_next_version(self):
        """The binding of a gate is the same after a rework. Another session can make one before the report is complete."""
        self.cover()
        with self.host("offline"):
            self.implemented(GATE)
        report = routing.runner.beside_findings

        def meanwhile(paths, reports):
            with patch.object(routing.runner, "beside_findings", report):
                self.reopen(GATE)
                self.check(GATE, with_note("next version", supplies_proof))
            return report(paths, reports)

        with self.host(with_note("first version")), patch.object(routing.runner, "beside_findings", meanwhile):
            outdated = super(FindingCase, self).direct(node=GATE)
        self.assertEqual([(GATE, "audit", "next version")], self.listed())
        self.assertNotIn("reason", outdated)

    def test_damaged_receipt_is_reported_until_its_result_is_submitted(self):
        """A later equal result takes the name of the receipt. The earlier one stays beside it and counts on its own."""
        reply = with_note("equal", supplies_proof)
        self.cover()
        first = self.check(GATE, reply)
        for submitted in self.cases((False, True)):
            if submitted:
                self.accept(GATE, first)
            self.reopen(GATE)
            second = self.check(GATE, reply)
            latest = self.receipt(second["model_run"])
            earlier, = latest.parent.glob("*.*.json")
            self.assertEqual(first["model_run"], load_json(earlier))
            for damaged, content, accepted in self.cases(product((earlier, latest), ("{", '{"a": 1}'), (False, True))):
                with self.subTest(submitted=submitted, damaged=damaged.name, content=content, accepted=accepted):
                    if accepted:
                        self.accept(GATE, second)
                    (self.paths["meta"] / "model-runs" / damaged.name).write_text(content)
                    closed = submitted if damaged == earlier else accepted
                    problems = [(node, problem) for node, problem in self.problems() if damaged.name in problem]
                    # An unproven result still names the node and identifies its damaged receipt.
                    target = GATE if damaged == latest and not submitted else None
                    self.assertEqual([target] * (not closed), [node for node, _ in problems])

    def test_check_that_finishes_after_the_preview_invalidates_the_approval(self):
        self.implement()
        preview = self.cli(*self.args())
        with self.host(with_note("found meanwhile")):
            self.assertEqual("ready", self.pending()["status"])
        before = self.ledger()
        with self.assertRaisesRegex(PyramidError, "Review changes again"):
            self.cli(*self.args(preview=preview))
        self.assertEqual(before, self.ledger())

    def test_result_saved_by_5_3_is_listed(self):
        """Its receipt has no failed checks. A direct audit of 5.3 saved them only where the coordinator chose."""
        self.implement()
        unknown = "failed checks are unknown"
        for notes in self.cases(((), ("rollback is untested",))):
            with self.subTest(notes=notes):
                with self.host(with_note(*notes, reply=finds_a_defect) if notes else finds_a_defect):
                    self.as_5_3_receipt(self.direct()["model_run"])
                self.assertEqual([(NODE, "audit", *notes, "link")], self.listed())
                self.assertEqual([], self.problems())
                result, = (path for path in self.folder.glob("*.json") if ".hold." not in path.name)
                for damage, texts in ((lambda: result.write_text("{"), (result.name, unknown)), (result.unlink, (unknown,))):
                    damage()
                    self.assertEqual([(NODE, "audit", *notes)], self.listed())
                    problems = self.problems()
                    self.assertEqual([NODE], [node for node, _ in problems])
                    for text in texts:
                        self.assertIn(text, str(problems))

    def test_damaged_file_of_a_check_hides_no_other_finding(self):
        """The preview names the damaged file and lists what another file still proves."""
        self.check(SIBLING, with_note("another task"))
        check = self.check(NODE, with_note("rollback is untested"))
        receipt = self.receipt(check["model_run"]).relative_to(self.t.root)
        result = Path(check["output"]).relative_to(self.t.root)

        def altered(path, **values):
            write_json(self.t.root / path, {**load_json(self.t.root / path), **values})

        def half(path):
            """Half a character is valid JSON, but nobody can hash or save it."""
            saved = self.t.root / path
            saved.write_text(saved.read_text().replace("rollback", "\\ud800"))

        proven, damages = (NODE, "audit", "rollback is untested"), {
            "result": (result, True, lambda: (self.t.root / result).write_text("{")),
            "altered result": (result, True, lambda: altered(result, recommended_action="block")),
            "result with half a character": (result, True, lambda: half(result)),
            "receipt with half a character": (receipt, False, lambda: half(receipt)),
            "receipt without its finding": (None, True, lambda: altered(receipt, continuation_notes=[])),
            "receipt": (receipt, False, lambda: (self.t.root / receipt).write_text("{")),
            "missing receipt": (result, False, lambda: (self.t.root / receipt).unlink()),
            "receipt of another output": (receipt, False, lambda: altered(receipt, output_sha256="0" * 64)),
            **{f"receipt with {key}": (receipt, False, lambda key=key: altered(receipt, **{key: 5}))
               for key in ("schema", "observation", "continuation_notes", "failed_checks", "audited_sha256")},
            "receipt of a replaced result": (receipt, False, lambda: (
                (self.t.root / result).unlink(), (self.t.root / receipt).write_text("{")))}
        for name in self.cases(damages):
            with self.subTest(damaged=name):
                path, listed, damage = damages[name]
                damage()
                self.assertEqual([(SIBLING, "audit", "another task"), *([proven] if listed else ())], self.listed())
                problems = " ".join(problem for _, problem in self.problems())
                self.assertIn(path.name, problems) if path else self.assertEqual("", problems)
                self.assertEqual("applied", self.change()["status"])

    def test_damaged_result_of_earlier_models_is_reported(self):
        """Nobody can tell what it answered. It hides no open finding."""
        check = self.check(NODE, with_note("retired by the change"))
        result = Path(check["output"]).relative_to(self.t.root)
        self.change()
        self.report("review", NODE, "still open")
        for content in self.cases(("{", '{"continuation_notes": ["\\ud800"]}')):
            with self.subTest(content=content):
                (self.t.root / result).write_text(content)
                self.assertEqual([(NODE, "review", "still open")], self.listed("abcd"))
                (node, problem), = self.problems("abcd")
                self.assertIsNone(node)
                self.assertIn(result.name, problem)

    def test_unlistable_folder_hides_no_refusal(self):
        """`Path.glob` finds nothing in a folder that it may not list."""
        self.refuse()
        self.addCleanup(self.folder.chmod, 0o700)
        for mode in (0, 0o300, 0o600):
            self.folder.chmod(mode)
            with self.subTest(mode=oct(mode)):
                code, data = self.main(*self.args())
                self.assertEqual(2, code)
                self.assertIn(str(self.folder), data["error"])


def says(note="finding", **values):
    """A complete answer with these values."""
    def replied(*request):
        text, observed = answer(*request)
        return json.dumps({**json.loads(text), "continuation_notes": [note], **values}), observed
    return replied


class RefusedResults(FindingCase):
    """A result can concern its node as it is now and still not pass `audit`. Every scan and the preview say the same."""

    def reject(self, node):
        """A Check finds a defect. Repeat what that invalidates, so that the next Check of the node can count."""
        self.reach(node)
        self.accept(node, self.check(node, finds_a_defect), "fail")
        for below in (GATE, OUTCOME)[:(NODE, GATE, OUTCOME, INTENT).index(node) - 1] if node in (OUTCOME, INTENT) else ():
            with self.host():
                if load_json(self.paths["state"])["nodes"][below]["verification"] != "passed":
                    self.accept(below, self.pending("--node", GATE) if below == GATE else self.direct(node=OUTCOME))

    def test_pass_that_ignores_a_failed_check_is_offered_nowhere(self):
        """The automatic Check of a rework and any explicit audit. Fresh evidence settles it."""
        for node in self.cases((NODE, GATE, OUTCOME, INTENT)):
            with self.subTest(node=node):
                self.reject(node)
                if node in (NODE, GATE):
                    with self.host(says("automatic")) as host:
                        report = self.implemented(node)
                        self.assertEqual([node], host.nodes)
                    saved, = (path for path in self.folder.glob("*.json") if str(path) in report["blockers"][0])
                    receipt = next(r for r in map(load_json, (self.paths["meta"] / "model-runs").glob("*.json"))
                                   if r.get("output_sha256") == canonical_sha256(load_json(saved)))
                    self.assertIn("unresolved check link",
                                  self.assert_refused(node, {"output": str(saved), "model_run": receipt}))
                with self.host(says("explicit"), says("settled", checks=[
                        {"id": "link", "result": "passed", "evidence": ["bound"]}])):
                    self.assert_refused(node, self.direct(node=node))
                    settled = self.direct(node=node)
                self.assert_offered(node, settled)

    def test_result_that_can_never_be_submitted_is_offered_nowhere(self):
        """Also without any earlier verdict, and before the work below the node is verified."""
        defect = {"id": "link", "result": "failed", "evidence": ["unbound"]}
        unknown = {**defect, "failure_class": "proof_gap", "source": "check", "criterion": "AC-0", "resume_when": "bound",
                   "missing_facts": ["digest"]}
        proofs = [{"requirement": "EVREQ-0", "reuse_run": "RUN-0"}]
        self.cover()
        for node, (reason, verdict, values) in self.cases(product((GATE, OUTCOME), (
                ("Unknown criterion", "fail", {"checks": [unknown]}),
                ("cannot publish passing proof runs", "fail", {"checks": [defect], "proofs": proofs}),
                ("Invalid harness proof", "pass", {"proofs": proofs}),
                ("prerequisites are not satisfied", "pass", {})))):
            if node == GATE and not values:
                continue  # Its prerequisites are what the automatic Check waits for.
            with self.subTest(node=node, reason=reason):
                if node == GATE:
                    with self.host("offline"):
                        self.implemented(GATE)
                with self.host(says(result=verdict, **values)):
                    check = self.direct(node=node)
                self.assertIn(reason, self.assert_refused(node, check, verdict))

    def test_later_refused_result_and_an_earlier_one_hide_nothing_of_each_other(self):
        """Whichever Check returned the one that counts, its report names the other. No model is asked again."""
        crash = {"id": "crash", "result": "failed", "evidence": ["new input"]}
        firsts = (supplies_proof, "pass"), (finds_a_defect, "fail")
        seconds = (says("looks fine"), "pass"), (says("another defect", result="fail", checks=[crash]), "fail")
        for node in self.cases((NODE, GATE)):
            self.reject(node)
            for (reply, verdict), (later, refused), automatic in self.cases(product(firsts, seconds, (True, False))):
                with self.subTest(node=node, first=verdict, second=refused, automatic=automatic), \
                        self.host(*[] if automatic else ["offline"], with_note("first", reply), later) as host:
                    first = self.implemented(node)
                    if not automatic:
                        first = self.direct(node=node)
                    second = self.direct(node=node)
                    ready, = self.scans(node)
                    self.assertEqual(("ready", first["model_run"]), (ready["status"], ready["model_run"]))
                    self.assertIn("would be refused: Explicitly account for unresolved check link", ready["reason"])
                    self.assertEqual(refused == "fail", "Failed checks: crash" in ready["reason"])
                    with self.assertRaisesRegex(PyramidError, "unresolved check link"):
                        self.accept(node, second, refused)
                    self.assertEqual([node] * (2 if automatic else 3), host.nodes)
                    self.assert_offered(node, first, verdict, verdict)

    def test_equal_results_of_two_checks_are_named_once(self):
        """Each Check keeps its own file. One of them is enough to inspect the result."""
        for node in self.cases((NODE, GATE)):
            self.reject(node)
            with self.subTest(node=node), self.host(says("same"), says("same")) as host:
                self.implemented(node)
                check = self.direct(node=node)
                self.assertEqual([node] * 2, host.nodes)
                report, = self.scans(node)
                self.assertEqual(1, json.dumps(report).count("would be refused"))
                self.assert_refused(node, check)

    def test_refused_answer_to_an_approved_request_keeps_the_stop(self):
        """The decision is spent. The next request needs another one, whoever sends it."""
        self.reject(NODE)
        self.refuse()
        for entry in self.cases(checks.ENTRIES):
            with self.subTest(entry=entry), self.host(says(), supplies_proof) as host:
                self.attempt(entry, *self.approval(self.hold()))
                report, = self.scans(NODE)
                self.assertEqual(("waiting", True, self.hold()["hold_sha256"]),
                                 (report["status"], report["interruption"]["denied"], report["hold_sha256"]))
                self.assertIn("unresolved check link", report["blockers"][0])
                self.assertIn("error", self.direct())
                self.assertEqual([NODE], host.nodes)
                self.attempt(entry, *self.approval(report, "another"))
                self.assertEqual("ready", self.pending()["status"])

    def test_unreadable_proof_refuses_only_its_result(self):
        """`audit` ends with the same file error. Every other finding stays visible."""
        self.implement()
        self.report("review", SIBLING, "another task")
        with self.host(says()):
            check = self.direct()
        with patch("pyramid_audit_rules._normalize_proofs", side_effect=PermissionError("in use")):
            self.assertEqual("in use", self.assert_refused(NODE, check))
            self.assertIn((SIBLING, "review", "another task"), self.listed())


class BoundProofs(FindingCase):
    """A plan whose tasks name the inputs of their proof."""

    def prepare(self, plan):
        plan["schema_version"] = 2
        for node in plan["nodes"]:
            node["agent"]["evidence_outputs"] = ["proof-output/**"]
            node["required_evidence"][0]["verification"] = {
                "criteria": [c["id"] for c in node["acceptance_criteria"]], "method": "review", "procedure": "Inspect it",
                "inputs": [f"inputs/{node['id']}.txt"], "observations": ["internal"], "environment": "fixture",
                "not_applicable": {"external": "No interface", "visual": "Nothing is rendered"}}

    def work(self, node=NODE, host="codex"):
        for name in (f"inputs/{node}.txt", "proof-output/check.txt"):
            (self.t.root / name).parent.mkdir(exist_ok=True)
            (self.t.root / name).write_text(name)
        packet = self.cli("take", "--node", node, "--actor", "worker")["packet"]
        proof, = self.cli("inspect", "--harness", node)["proof_templates"]
        artifact = self.t.root / "proof-output/check.txt"
        for seen in proof["run"]["observations"]:
            seen.update(result="passed", summary="It matches", reviewer="fixture", artifacts=[{
                "path": "proof-output/check.txt", "sha256": hashlib.sha256(artifact.read_bytes()).hexdigest()}])
        result = {**self.t.result(node, packet), "acceptance_evidence": [], "proofs": [proof]}
        return self.t.worker(result, "work", node, host=host)[0]

    def test_result_counts_again_when_its_proof_does(self):
        """Every view reads the inputs of the proof as `audit` does, so a repair needs no other Check."""
        self.implement()
        with self.host(says()) as host:
            check = self.direct()
            source = self.t.root / f"inputs/{NODE}.txt"
            proven = source.read_text()
            source.write_text("changed")
            self.assertIn("candidate inputs changed", self.assert_refused(NODE, check))
            source.write_text(proven)
            self.assertEqual("ready", self.pending()["status"])
            self.assertEqual([check["model_run"]["output_sha256"]], [e.get("output_sha256") for e in self.dropped()])
            self.assertEqual("pass", self.accept(NODE, check)["status"])
            self.assertEqual([NODE], host.nodes)

    def test_unusable_path_in_an_answer_stops_no_command(self):
        """No file system knows a NUL character, and some Python versions raise an error of their own for links in a
        circle. The answer proves nothing. Its task waits for an explicit audit, and every other task goes on."""
        work = {node: self.work(node) for node in (NODE, SIBLING)}
        proof, = self.cli("inspect", "--harness", NODE)["proof_templates"]
        for seen in proof["run"]["observations"]:
            seen.update(result="passed", summary="It matches", reviewer="fixture")
        paths = "a\0b", "proof-output/a\0b", "proof-output/circle", "proof-output/circle/a", "../outside", "a" * 5000
        for path, automatic in self.cases(product(paths, (True, False))):
            for seen in proof["run"]["observations"]:
                seen["artifacts"] = [{"path": path, "sha256": "0" * 64}]
            with self.subTest(path=ascii(path[:30]), automatic=automatic), \
                    self.host(*[] if automatic else ["offline"], says(proofs=[proof])) as host:
                (self.t.root / "proof-output/circle").symlink_to("circle")
                self.submit(work[NODE])
                if not automatic:
                    self.direct()
                sent = len(host.sent)
                report, = self.submit(work[SIBLING], SIBLING)["stage_checks"]
                self.assertEqual(("ready", [SIBLING]), (report["status"], host.nodes[sent:]))
                saved, = (path for path in self.folder.glob("*.json") if load_json(path).get("target") == NODE)
                receipt, = (run for run in map(load_json, (self.paths["meta"] / "model-runs").glob("*.json"))
                            if run.get("output_sha256") == canonical_sha256(load_json(saved)))
                reason = self.assert_refused(NODE, {"output": str(saved), "model_run": receipt})
                if len(path) < 5000:  # Python 3.14 calls a name that is too long a missing file.
                    self.assertEqual(path != "../outside", "Missing or out-of-project artifact" in reason)

    def test_unexpected_value_in_an_answer_is_refused_with_a_reason(self):
        """Nobody can list every value that a model may write. Whatever the rules cannot handle is an invalid result."""
        self.implement()
        for verdict, reply in self.cases((("pass", answer), ("fail", finds_a_defect))):
            with self.subTest(verdict=verdict):
                with self.host(with_note("odd", reply)):
                    check = self.direct()
                with patch.object(pyramid_audit_rules, "_validate_audit_result", side_effect=KeyError("odd")):
                    self.assertIn("Invalid audit result. KeyError: 'odd'", self.assert_refused(NODE, check, verdict))

    def test_result_that_no_file_can_hold_is_refused_everywhere(self):
        """An earlier version could save a deeper result than Python can copy. Now none is saved."""
        self.implement()
        with self.host(says()):
            run = self.direct()["model_run"]
        saved, = self.folder.glob("*.json")
        for levels in self.cases((100, 101, 600, 950)):
            with self.subTest(levels=levels):
                result = {**load_json(self.folder / saved.name), "extra": json.loads("[" * (levels - 1) + "]" * (levels - 1))}
                (self.folder / saved.name).write_text(json.dumps(result))
                run["output_sha256"] = canonical_sha256(result)
                self.receipt(run).write_text(json.dumps(run))
                check = {"output": str(self.folder / saved.name), "model_run": run}
                if levels > 100:
                    self.assertIn("nested too deeply", self.assert_refused(NODE, check))
                else:
                    self.assert_offered(NODE, check)

    def test_malformed_run_in_an_answer_stops_no_command(self):
        """Only the proof contract says what a run contains. A worker can return anything there."""
        self.implement()
        for run in self.cases(({"id": []}, {"id": {}}, {}, [], None, "RUN-0")):
            with self.subTest(run=run), self.host(says(proofs=[{"requirement": "EVREQ-101-01", "run": run}])):
                self.assertIn("Invalid harness proof", self.assert_refused(NODE, self.direct()))


class OlderResults(FindingCase):
    """A receipt of 5.3 names no version. The binding, or the packet together with the ledger, must prove it."""

    def saved(self, node=GATE, entry="direct", note="saved by 5.3"):
        """A result with one finding and the receipt of 5.3."""
        with self.host(with_note(note, supplies_proof)):
            check = self.attempt(entry, node=node)
        self.as_5_3_receipt(check["model_run"])
        return check

    def implement_gate(self):
        with self.host("offline"):
            self.implemented(GATE)

    def rework(self, node=GATE):
        self.reopen(node)
        self.implement_gate() if node == GATE else self.accept(node, self.check(node))

    def rework_below(self):
        """The gate keeps its implementation and waits for a new Check."""
        self.reopen("TASK-201")
        with self.host(answer, "offline"):
            self.accept("TASK-201", self.implemented("TASK-201"))

    def review(self, node=GATE):
        self.t.count += 1
        self.report("review", node, f"opinion {self.t.count}")

    def verdict(self, node, reply, result):
        with self.host(reply):
            self.accept(node, self.direct(node=node), result)

    def branch(self):
        """A 5.3 restore starts no generation, so everything done after two of them has the same binding."""
        with self.older_runtime():
            self.saved_archive = getattr(self, "saved_archive", None) or self.archive()
            self.restore(self.saved_archive)

    def commit(self):
        """Git tracks the ledger and leaves the receipts where they are."""
        self.committed = self.t.files / f"committed-{self.t.root.name}"
        shutil.copytree(self.paths["meta"], self.committed, ignore=shutil.ignore_patterns("model-runs"))

    def checkout(self):
        """Another Git branch replaces the ledger. No event records that."""
        shutil.move(self.paths["meta"] / "model-runs", self.committed)
        shutil.rmtree(self.paths["meta"])
        shutil.move(self.committed, self.paths["meta"])

    def lose_event(self):
        """A merge or a copy can lose a part of the ledger. The head was then published again without it."""
        min(self.paths["events"].glob("*.json"), key=lambda path: load_json(path)["graph_version"]).unlink()
        head = load_json(self.paths["head"])
        head["files"]["events"] = pyramid_storage._collection_sha256(self.paths["events"])
        write_json(self.paths["head"], head)

    def another(self, plan, node, name):
        """A copy of a node with its own title and criteria."""
        copy = json.dumps(next(n for n in plan["nodes"] if n["id"] == node)).replace(node, name).replace("AC-", "AC-8")
        return {**json.loads(copy), "title": f"Another {name}"}

    def assert_counts(self, accepted, node, check):
        """The preview offers a result exactly while `audit` accepts it. A refusal changes no file."""
        def listed():
            return [e for e in self.dropped() if e.get("notes") == ["saved by 5.3"]]

        entries = listed()
        digest = check["model_run"]["output_sha256"]
        self.assertEqual([digest] if accepted else [], [e["output_sha256"] for e in entries if "output_sha256" in e])
        if accepted:
            self.assertEqual("pass", self.accept(node, check)["status"])
            self.assertEqual([], listed())
        before = self.ledger()
        # An accepted result changes the guard of a task and the intent.
        expected = "Stale audit guard" if accepted and node in (NODE, INTENT) else OUTDATED
        with self.assertRaisesRegex(PyramidError, expected) as error:
            self.accept(node, check)
        self.assertEqual(before, self.ledger())
        if not accepted:
            if "5.3" in str(error.exception):
                entry, = entries
                self.assertEqual((node, "audit"), (entry["node"], entry["operation"]))
                self.assertEqual(digest, entry["refused"]["output_sha256"])
                self.assertEqual(str(error.exception), entry["refused"]["reason"])
                self.assertTrue(Path(entry["refused"]["file"]).is_file())
            else:
                self.assertEqual([], entries)
            claimed = load_json(self.paths["state"])["nodes"][node]["execution"] == "working"
            reply, result = (finds_a_defect, "fail") if claimed else (supplies_proof, "pass")
            with self.host(reply):
                self.assertEqual(result, self.accept(node, self.direct(node=node), result)["status"])

    def follow(self, node, histories):
        """Each history is a list of steps. One of them saves the result."""
        for name in self.cases(histories):
            with self.subTest(history=name):
                accepted, steps = histories[name]
                self.saved_archive = None
                check, = filter(None, [step() for step in steps])
                self.assert_counts(accepted, node, check)

    def test_upgrade_of_an_unchanged_node_needs_one_new_gate_check(self):
        """The outcome here includes its validating gate. Its own receipt stays usable."""
        def rejected_intent(node):
            self.verdict(INTENT, finds_a_defect, "fail")

        sources = (NODE, "automatic"), (GATE, "automatic"), *product((NODE, GATE, OUTCOME, INTENT), ("direct",))
        for (node, entry), change in self.cases(product(sources, (None, self.review, rejected_intent))):
            if change is rejected_intent and node == INTENT:
                continue
            with self.subTest(node=node, entry=entry, change=change and change.__name__):
                self.reach(node)
                if node in (NODE, GATE):
                    with self.host("offline"):
                        self.implemented(node)
                check = self.saved(node, entry)
                if change:
                    change(node)
                elif entry == "automatic":
                    with self.host() as host:
                        self.assertEqual("ready", self.pending("--node", node)["status"])
                        self.assertEqual([GATE] if node == GATE else [], host.nodes)
                self.assert_counts(node != GATE, node, check)

    def test_no_gate_history_proves_an_unversioned_result(self):
        """Even a new binding and a matching packet cannot rule out a Git checkout."""
        def claim():
            self.claimed = self.cli("take", "--node", GATE, "--actor", "worker")["packet"]

        def finish():
            with self.host("offline"):
                self.submit(self.t.worker(self.t.result(GATE, self.claimed), "work", GATE)[0], GATE)

        def release():
            self.cli("update", "--node", GATE, "--actor", "worker", "--status", "release")

        def reject():
            self.verdict(GATE, finds_a_defect, "fail")

        def accept_below():
            self.verdict("TASK-201", answer, "pass")  # It changes the guard of the gate and not the gate.

        def miss_proof():
            self.verdict(GATE, needs_proof, "fail")

        def reject_outcome():
            self.verdict(OUTCOME, finds_a_defect, "fail")

        self.cover()
        work, saved, rework, rework_below, review = (self.implement_gate, self.saved, self.rework, self.rework_below,
                                                     self.review)
        self.follow(GATE, {
            "after a rework": (False, [work, rework, saved]),
            "after a failed audit": (False, [work, reject, work, saved]),
            "after a missing proof": (False, [work, miss_proof, saved]),
            "after a finding": (False, [work, review, saved]),
            "after other work in a restored project": (False, [self.branch, rework_below, work, saved]),
            "after a replan of a restored project": (False, [self.branch, self.replan, work, saved]),
            "before the work": (False, [saved, work]),
            "during the work": (False, [claim, saved, release, work]),
            "before a rework": (False, [work, saved, rework]),
            "before a missing proof": (False, [work, saved, miss_proof]),
            "before the outcome failed": (False, [work, rework_below, saved, reject_outcome]),
            # The packet would now contain both findings. 5.3 did not save which of them the Check got.
            "between two findings": (False, [work, review, saved, review]),
            # Both versions have the same result and the same failed audit, and so the same packet.
            "before the same failed audit": (False, [work, reject, work, saved, reject, work]),
            "right after a new guard": (False, [work, reject, work, accept_below, saved, reject, work]),
            "during the claim before": (False, [work, reject, claim, saved, finish, reject, claim]),
            "on another branch": (False, [self.branch, work, saved, self.branch, work]),
            "in a restored project": (False, [self.branch, work, saved]),
            "on another Git branch": (False, [work, rework_below, self.commit, rework, saved, self.checkout]),
            "with a lost event": (False, [work, saved, self.lose_event])})

    def test_result_of_an_outcome_counts_only_before_its_next_verdict(self):
        """Nobody implements an outcome, and an accepted verdict does not change the guard."""
        def accept_another():
            self.verdict(OUTCOME, answer, "pass")

        self.reach(OUTCOME)
        self.follow(OUTCOME, {
            "unchanged": (True, [self.saved_outcome]),
            "between two findings": (False, [lambda: self.review(OUTCOME), self.saved_outcome, lambda: self.review(OUTCOME)]),
            "before another verdict": (False, [self.saved_outcome, accept_another]),
            "on another branch": (False, [self.branch, self.saved_outcome, self.branch]),
            # The ledger of this branch ends before the verdict, so only the packet can tell.
            "on another Git branch": (False, [self.commit, accept_another, self.saved_outcome, self.checkout]),
            "with a lost event": (False, [self.saved_outcome, self.lose_event])})

    def test_legacy_outcome_failure_remains_visible_when_its_packet_cannot_be_proved(self):
        self.reach(OUTCOME)
        self.review(OUTCOME)
        with self.host(with_note("old defect", finds_a_defect)):
            failure = self.direct(node=OUTCOME)
        self.as_5_3_receipt(failure["model_run"])
        self.review(OUTCOME)
        before = self.ledger()
        with self.assertRaisesRegex(PyramidError, "Nothing proves") as error:
            self.accept(OUTCOME, failure, "fail")
        old, = (e for e in self.dropped() if e["operation"] == "audit")
        self.assertNotIn("output_sha256", old)
        self.assertEqual(["old defect"], old["notes"])
        self.assertEqual("link", old["failed_checks"][0]["id"])
        self.assertEqual(str(error.exception), old["refused"]["reason"])
        self.assertEqual(failure["model_run"]["output_sha256"], old["refused"]["output_sha256"])
        self.assertEqual(self.ledger(), before)
        with self.host(with_note("second")):
            report = self.direct(node=OUTCOME)
        refused, = report["refused"]
        self.assertEqual(str(error.exception), refused["reason"])
        self.assertEqual(old["failed_checks"], refused["failed_checks"])
        self.assertEqual(old["notes"], refused["notes"])
        self.assertEqual(load_json(Path(failure["output"])), load_json(Path(refused["file"])))
        self.assertEqual(1, report["reason"].count(refused["file"]))

    def saved_outcome(self):
        return self.saved(OUTCOME)

    def test_result_is_not_proven_by_a_packet_that_cannot_be_built(self):
        """5.3 can have used a larger budget than the default one."""
        self.reach(OUTCOME)
        check = self.saved_outcome()
        for budget in self.cases((1000, pyramid_check_legacy.DEFAULT_CONTEXT_BYTES)):
            with self.subTest(budget=budget), patch.object(pyramid_check_legacy, "DEFAULT_CONTEXT_BYTES", budget):
                self.assert_counts(budget > 1000, OUTCOME, check)

    def add_task_beside_gate(self, plan):
        plan["nodes"] += [self.another(plan, "TASK-201", "TASK-202"), self.another(plan, GATE, "GATE-900")]
        plan["edges"] += [{"from": OUTCOME, "to": "GATE-900", "type": "validated-by"},
                          *({"from": node, "to": OUTCOME, "type": "contributes-to"} for node in ("TASK-202", "GATE-900")),
                          *({"from": "GATE-900", "to": node, "type": "validation-requires"} for node in ("TASK-202", GATE))]

    def test_scope_drift_of_a_task_beside_a_gate_retires_its_result(self):
        """It puts the outcome and both of its gates at risk."""
        def drift(paths, plan, state, node, result, actor):
            return ["DRIFT-1"], invalidate_dependent_claims(plan, state, node, "Unexpected files", timestamp=utc_now())

        self.replan(change=self.add_task_beside_gate)
        self.cover()
        self.implement_gate()
        self.rework_below()
        check = self.saved()
        for drifted in self.cases((False, True)):
            with self.subTest(drifted=drifted), self.host(*["offline"] * 9):
                with patch.object(pyramid_task_commands, "_record_scope_drift", drift if drifted else lambda *_: ([], [])):
                    self.implemented("TASK-202")
                self.assert_counts(False, GATE, check)

    def test_plan_revision_does_not_separate_two_branches(self):
        """An amendment changes only its own task, so the gate beside it gets the binding of the other branch again."""
        def amend():
            self.amend("TASK-202")
            self.cli("update", "--node", "TASK-202", "--actor", "worker", "--status", "release")

        self.replan(change=self.add_task_beside_gate)
        self.cover()
        work = self.implement_gate
        self.follow(GATE, {
            "on another branch": (False, [self.branch, amend, work, self.saved, self.branch, amend, work]),
            "without a restore": (False, [work, amend, self.saved])})

    def test_binding_proves_a_task_and_the_intent_unless_the_project_was_restored(self):
        """After a second restore of the same archive the ledger looks as it did after the first."""
        for node in self.cases((NODE, INTENT)):
            def saved():
                return self.saved(node)

            def work():
                self.implement() if node == NODE else self.verdict(OUTCOME, answer, "pass")

            def save_impact():
                """A brownfield project can save its impact record again. The event names the intent and changes no node."""
                pyramid_storage.commit_event(self.paths, load_json(self.paths["state"]), actor="owner", node=INTENT,
                                             event_type="assurance.impact-updated", before=None, after=None)

            self.reach(node)
            self.follow(node, {
                "with a lost event": (True, [work, saved, self.lose_event]),
                "in a restored project": (False, [work, self.branch, saved]),
                "in a restored project with a new event of the plan": (False, [work, self.branch, saved, save_impact]),
                "after work in a restored project": (True, [self.branch, work, saved]),
                "after a replan of a restored project": (True, [self.branch, self.replan, work, saved])})

    def test_restore_retires_the_results_of_every_node(self):
        """5.3 can restore the same archive again after a Check. The node and its binding are then as they were. This
        archive contains an earlier restore."""
        for node in self.cases((NODE, GATE, OUTCOME, INTENT)):
            with self.subTest(node=node):
                self.reach(node)
                if node in (NODE, GATE):
                    with self.host("offline"):
                        self.implemented(node)
                for _ in range(2):
                    self.saved_archive = None
                    self.branch()
                with self.host(with_note("before", supplies_proof), with_note("after", supplies_proof)):
                    earlier = self.direct(node=node)
                    self.assertEqual([(node, "audit", "before")], self.listed())
                    self.branch()
                    self.assertEqual([], self.listed())
                    with self.assertRaisesRegex(PyramidError, OUTDATED):
                        self.accept(node, earlier)
                    later = self.direct(node=node)
                self.assertEqual(earlier["model_run"]["binding"], later["model_run"]["binding"])
                self.assertEqual([(node, "audit", "after")], self.listed())
                self.assert_offered(node, later)

    def test_version_of_another_branch_finds_its_own_result(self):
        """Git brings back the files of the work together with their records. Neither the result nor an equal one of the
        other branch hides it."""
        self.cover()
        self.implement_gate()
        for entry, later in self.cases(product(ENTRIES, (needs_proof, answer))):
            with self.subTest(entry=entry, equal=later is answer):
                self.commit()
                with self.host(answer, later):
                    earlier = self.attempt(entry, node=GATE)
                    self.rework()
                    self.attempt(entry, node=GATE)
                self.checkout()
                with self.host() as host:
                    check = self.pending("--node", GATE)
                    self.assertEqual(([], "ready", earlier["model_run"]), (host.nodes, check["status"], check["model_run"]))
                accepted = self.accept(GATE, check)
                self.assertEqual(("pass", earlier["model_run"]),
                                 (accepted["status"], accepted["event"]["payload"]["model_run"]))

    def test_damaged_receipt_of_another_branch_hides_no_finding_silently(self):
        """Two versions of a gate can have an equal result. After a Git switch only the receipt kept beside the later
        one proves the earlier one."""
        self.cover()
        self.implement_gate()
        self.commit()
        with self.host(*[with_note("equal", supplies_proof)] * 2):
            check = self.direct(node=GATE)
            self.rework()
            self.direct(node=GATE)
        self.checkout()
        self.assertEqual([(GATE, "audit", "equal")], self.listed())
        kept, = (self.paths["meta"] / "model-runs").glob("*.*.json")
        for content in self.cases((None, "{", json.dumps({**check["model_run"], "audited_sha256": "0" * 64}))):
            with self.subTest(content=content and content[:20]):
                if content:
                    (self.paths["meta"] / "model-runs" / kept.name).write_text(content)
                    self.assertEqual([], self.listed())
                    (node, problem), = self.problems()
                    self.assertEqual((None, True), (node, kept.name in problem))
                    with self.assertRaisesRegex(PyramidError, OUTDATED):
                        self.accept(GATE, check)
                else:
                    self.assertEqual([], self.problems())
                    self.assertEqual("pass", self.accept(GATE, check)["status"])

    def test_preview_reads_a_long_ledger_once(self):
        """An upgraded project can have many such receipts. Nearly all of them were submitted long ago."""
        def cost():
            names = "listed", "event_chain_validation_errors", "active_binding"
            calls = {name: Mock(wraps=getattr(pyramid_check_legacy, name)) for name in names}
            with patch.multiple(pyramid_check_legacy, **calls):
                return sorted(entry[2] for entry in self.listed()), *(calls[name].call_count for name in names)

        self.reach(OUTCOME)
        self.accept(OUTCOME, self.saved(OUTCOME, note="submitted"))
        self.assertEqual(([], 1, 1, 0), cost())
        for note in ("first", "second"):
            self.saved(OUTCOME, note=note)
        self.assertEqual((["first", "second"], 1, 1, 1), cost())

    def move_gate(self, plan):
        """GATE still validates OUTCOME, but contributes only to the intent."""
        plan["nodes"].append(self.another(plan, GATE, "GATE-900"))
        plan["edges"] = [{**edge, "to": INTENT} if (edge["from"], edge["type"]) == (GATE, "contributes-to") else edge
                         for edge in plan["edges"]]
        plan["edges"] += [{"from": "GATE-900", "to": INTENT, "type": "contributes-to"},
                          {"from": INTENT, "to": "GATE-900", "type": "validated-by"},
                          *({"from": "GATE-900", "to": node, "type": "validation-requires"} for node in (OUTCOME, GATE))]

    def test_rework_of_a_gate_beside_an_outcome_retires_its_result(self):
        """A gate can validate an outcome and contribute to something else. The guard of the outcome leaves it out."""

        def reject(node):
            self.verdict(node, finds_a_defect, "fail")

        def rework(start):
            start(GATE)
            with self.host(supplies_proof):
                self.accept(GATE, self.implemented(GATE))

        self.replan(change=self.move_gate)
        self.reach(OUTCOME)
        rework(reject)
        # The same once more leaves the gate as it was, and so the packet of the outcome.
        for older, start in self.cases(product((False, True), (None, self.reopen, reject))):
            with self.subTest(older=older, start=start and start.__name__):
                with self.host(with_note("saved by 5.3")):
                    check = self.direct(node=OUTCOME)
                if older:
                    self.as_5_3_receipt(check["model_run"])
                if start:
                    rework(start)
                self.assert_counts(not older and not start, OUTCOME, check)

    def test_upgrade_reuses_a_check_when_all_dependencies_are_covered(self):
        def change_kind(plan):
            next(item for item in plan["nodes"] if item["id"] == OUTCOME)["kind"] = kind
            if kind == "decision":
                plan["edges"] = [e for e in plan["edges"] if e["from"] != OUTCOME or e["type"] != "validated-by"]

        for kind in self.cases(("capability", "work-package", "decision")):
            with self.subTest(kind=kind):
                self.replan(change=change_kind)
                self.reach(OUTCOME)
                check = self.saved_outcome()
                self.assertEqual("pass", self.accept(OUTCOME, check)["status"])

    def test_upgrade_across_git_branches_with_identical_reports(self):
        """Git replaces the ledger, keeping the untracked 5.3 result. Both branches report exactly the same work."""
        def git(*args):
            env = dict(os.environ, GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")
            subprocess.run(["git", "-c", "user.name=Test", "-c", "user.email=test@example.invalid", *args],
                           cwd=self.t.root, env=env, check=True, capture_output=True)

        def commit(label):
            git("add", "-A")
            git("commit", "-qm", label)

        def implement(branch):
            git("checkout", "-qb", branch, "base")
            source.write_text(branch)
            with self.host("offline"):
                self.implemented(GATE)
            if node == OUTCOME:
                with self.host():
                    self.accept(GATE, self.direct(node=GATE))
            commit(branch)

        def arrangement(plan):
            next(item for item in plan["nodes"] if item["id"] == OUTCOME)["kind"] = kind
            if layout != "contributing gate":
                self.move_gate(plan)
            if layout in blocking:
                # A decision can depend on a gate without a validated-by edge.
                edge = next(e for e in plan["edges"] if e["from"] == OUTCOME and e["to"] == GATE)
                self.assertEqual("validated-by", edge["type"])
                edge["type"] = layout

        blocking = ("requires", "contract-requires", "integration-requires", "validation-requires")
        cases = [(layout, "audit") for layout in ("upgrade", "existing", "ignored", "submitted")]
        cases.extend(product(("separate gate", "contributing gate"), ("outcome", "capability", "work-package", "decision")))
        cases.extend((edge, "decision") for edge in blocking)
        for layout, kind in self.cases(cases):
            with self.subTest(layout=layout, kind=kind):
                node = GATE if kind == "audit" else OUTCOME
                if node == OUTCOME:
                    self.replan(change=arrangement)
                self.cover()
                source = self.t.root / "impl.txt"
                ignore = "/.pyramid/local-v1/\n/.pyramid/resource-claims.json\n"
                if layout not in ("upgrade", "existing"):
                    ignore += "/.pyramid/model-runs/\n"
                (self.t.root / ".gitignore").write_text(ignore)
                git("init", "-q", "-b", "base")
                commit("shared tasks")
                if layout == "existing":
                    implement("B")
                implement("A")
                check = self.saved(node, "automatic" if node == GATE else "direct")
                evidence = self.t.files / "A.json"
                shutil.copyfile(check["output"], evidence)
                check["output"] = evidence
                if layout == "submitted":
                    self.submit_before_upgrade(node, check)
                    commit("A passed on 5.3")
                git("stash", "push", "-q")
                if layout == "existing":
                    git("checkout", "-q", "B")
                else:
                    implement("B")
                self.assertEqual("B", source.read_text())
                self.assertTrue(self.receipt(check["model_run"]).is_file())
                if layout == "contributing gate" and kind != "decision":
                    with self.assertRaisesRegex(PyramidError, "Stale audit guard"):
                        self.accept(node, check)
                    self.assertEqual([], self.dropped())
                    continue
                problem = self.assert_needs_check(node, check)
                with self.host(finds_a_defect) as host:
                    new = self.pending("--node", node) if node == GATE else self.direct(node=node)
                    self.assertEqual([node], host.nodes)
                    self.assertEqual([problem], [item["reason"] for item in new["refused"]])
                    self.assertIn(problem, new["reason"])
                    if node == GATE:
                        self.assertEqual(new["model_run"], self.pending()["model_run"])
                        self.assertEqual([node], host.nodes)
                self.assertEqual("fail", self.accept(node, new, "fail")["status"])

    def assert_needs_check(self, node, check, verdict="pass"):
        before = self.ledger()
        with self.assertRaisesRegex(PyramidError, r"5\.3\.0.*version.*new Check") as error:
            self.accept(node, check, verdict)
        self.assertEqual(before, self.ledger())
        digest = check["model_run"]["output_sha256"]
        entry, = (e for e in self.dropped() if e.get("refused", {}).get("output_sha256") == digest)
        self.assertNotIn("output_sha256", entry)
        self.assertEqual(str(error.exception), entry["refused"]["reason"])
        self.assertTrue(Path(entry["refused"]["file"]).is_file())
        return str(error.exception)

    def test_upgrade_keeps_both_verdicts_visible_until_a_fresh_check(self):
        for node in self.cases((GATE, OUTCOME)):
            with self.subTest(node=node):
                if node == OUTCOME:
                    self.replan(change=self.move_gate)
                self.reach(node)
                if node == GATE:
                    self.implement_gate()
                with self.host(with_note("old defect", finds_a_defect)):
                    failure = self.direct(node=node)
                self.as_5_3_receipt(failure["model_run"])
                passed = self.saved(node, note="old pass")
                for check, verdict in ((failure, "fail"), (passed, "pass")):
                    reason = self.assert_needs_check(node, check, verdict)
                self.assertCountEqual([(node, "audit", "old defect", "link"), (node, "audit", "old pass")], self.listed())
                with self.host(with_note("fresh")):
                    report = self.direct(node=node)
                self.assertEqual([reason, reason], [e["reason"] for e in report["refused"]])
                self.assertIn("Failed checks: link", report["reason"])
                self.assertEqual("pass", self.accept(node, report)["status"])

    def test_unversioned_receipt_cannot_hide_an_equal_versioned_check(self):
        self.cover()
        self.implement_gate()
        old = self.saved()
        with self.host(with_note("saved by 5.3", supplies_proof)) as host:
            new = self.direct(node=GATE)
        self.assertEqual([GATE], host.nodes)
        self.assertEqual(old["model_run"]["output_sha256"], new["model_run"]["output_sha256"])
        self.assertNotIn("refused", new)
        self.assert_offered(GATE, new)
        self.assertEqual([], self.dropped())

    def test_refused_gate_is_visible_even_if_the_new_check_cannot_run(self):
        self.cover()
        self.implement_gate()
        check = self.saved(entry="automatic")
        reason = self.assert_needs_check(GATE, check)
        with self.host("approval denied") as host:
            first = self.pending("--node", GATE)
            held = self.direct(node=GATE)
            again = self.pending()
            self.assertEqual([GATE], host.nodes)
        for report in first, held, again:
            self.assertTrue(report["interruption"]["denied"])
            self.assertEqual(first["hold_sha256"], report["hold_sha256"])
            self.assertEqual([reason], [entry["reason"] for entry in report["refused"]])

    def test_first_packet_over_budget_preserves_findings_and_approval(self):
        self.cover()
        self.implement_gate()
        old = self.saved(entry="automatic")
        reason = self.assert_needs_check(GATE, old)
        with self.host("approval denied", answer) as host:
            held = self.direct(node=GATE)
            decision = self.approval(held)
            short = self.direct(*decision, "--context-bytes", 1, node=GATE)
            self.assertIn("requires at least", short["error"])
            self.assertEqual([GATE], host.nodes)
            self.assertEqual(held["refused"], short["refused"])
            self.assertEqual([reason], [e["reason"] for e in short["refused"]])
            self.assertIn("output", self.direct(*decision, node=GATE))
            self.assertEqual([GATE, GATE], host.nodes)


class PacketSizes(FindingCase):
    prepare = checks.AddedContext.prepare

    def test_results_for_two_packets_are_both_listed(self):
        """The budget decides what an automatic Check gets to see. Each answer keeps its own file, and every scan
        names the others, whatever its own budget and status."""
        with self.host(with_note("first", finds_a_defect), with_note("second"), "approval denied") as host:
            self.submit(self.work())
            reports = [self.scans(NODE, "--context-bytes", budget)[0] for budget in (40000, 30000, 49152, 40000)]
            self.assertEqual(["ready", "waiting", "ready", "ready"], [report["status"] for report in reports])
            self.assertEqual([True, True, False, True], ["Failed checks: link" in report["reason"] for report in reports])
            self.assertEqual([NODE] * 3, host.nodes)
        self.assertCountEqual([(NODE, "audit", "first", "link"), (NODE, "audit", "second")], self.listed())


class SharedPacket(FindingCase):
    prepare = checks.SharedPacket.prepare
    packet = checks.SharedPacket.packet
    budgets = checks.SharedPacket.budgets

    def test_results_for_the_same_first_packet_are_all_listed(self):
        """A receipt of 5.3 has no failed checks, so a later result may not replace the file that names them."""
        self.implement()
        most, claim, _ = self.budgets()
        for older in self.cases((False, True)):
            with self.subTest(older=older):
                for budget, note, reply, sent in ((most, "first", finds_a_defect, 2), (claim, "second", needs_proof, 1)):
                    with self.host(*[asks_for("claim", with_note(note, reply))] * 2) as host:
                        check = self.pending("--context-bytes", budget)
                        self.assertEqual(("ready", sent), (check["status"], len(host.sent)))
                    if older:
                        self.as_5_3_receipt(check["model_run"])
                self.assertCountEqual([(NODE, "audit", note, "link") for note in ("first", "second")], self.listed())
                self.assertEqual([], self.problems())


if __name__ == "__main__":
    unittest.main()
