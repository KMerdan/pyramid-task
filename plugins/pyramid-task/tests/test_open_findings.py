"""The findings that the preview of a model change lists. The owner decides with all of them in view."""
import json
import os
import shutil
import unittest
from itertools import product
from pathlib import Path
from unittest.mock import Mock, patch

import jsonschema
import test_check_authorization as checks
import pyramid_check_legacy
import pyramid_storage
import pyramid_task_commands
from pyramid_errors import PyramidError
from pyramid_files import load_json, utc_now, write_json
from pyramid_state import invalidate_dependent_claims
from test_check_authorization import (GATE, NODE, OUTCOME, OUTDATED, SIBLING, answer, finds_a_defect, needs_proof,
                                      supplies_proof)

INTENT = "INTENT-001"


def with_note(text, reply=answer):
    """The same answer with one finding for the next worker."""
    def replied(*request):
        artifact, observed = reply(*request)
        return json.dumps({**json.loads(artifact), "continuation_notes": [text]}), observed
    return replied


class FindingCase(checks.CheckCase):
    def dropped(self, roles="ebcd"):
        return self.cli(*self.args(roles))["dropped_notes"]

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
                self.accept(node, check, "pass" if reply is answer else "fail")
                self.assertEqual([], self.dropped())
                self.receipt(check["model_run"]).write_text("{")
                self.assertEqual([], self.dropped())

    def test_submitted_result_retires_the_others_of_its_node(self):
        """The preview lists what `audit` still accepts, whichever version saved the receipt."""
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
                self.accept(node, first, verdict)
                before = self.ledger()
                self.assertEqual([], self.listed())
                with self.assertRaisesRegex(PyramidError, f"Stale audit guard|{OUTDATED}"):
                    self.accept(node, second, "fail")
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
        """The versions of a gate share one binding. The receipt or the packet tells them apart."""
        for node, older in self.cases(product((NODE, GATE), (False, True))):
            with self.subTest(node=node, older=older):
                self.reach(node)
                check = self.check(node, with_note("first version"))
                if older:
                    self.as_5_3_receipt(check["model_run"])
                self.reopen(node)
                self.assertEqual([], self.listed())
                self.check(node, with_note("second version"))
                self.assertEqual([(node, "audit", "second version")], self.listed())

    def test_replaced_result_keeps_its_finding(self):
        """Both results can still be submitted. The receipt keeps what the replaced file said."""
        self.implement()
        with self.host(with_note("first", finds_a_defect), with_note("second")) as host:
            self.direct()
            self.direct()
            self.assertEqual([NODE] * 2, host.nodes)
        self.assertCountEqual([(NODE, "audit", "first", "link"), (NODE, "audit", "second")], self.listed())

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
                    self.assertEqual([NODE] * len(texts), [node for node, _ in problems])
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
        """The preview lists a result exactly while `audit` accepts it. A refusal changes no file."""
        def listed():
            return [entry for entry in self.listed() if entry[2:] == ("saved by 5.3",)]

        self.assertEqual([(node, "audit", "saved by 5.3")] if accepted else [], listed())
        if accepted:
            self.assertEqual("pass", self.accept(node, check)["status"])
            self.assertEqual([], listed())
        before = self.ledger()
        # The guard of a gate or an outcome stays the same.
        with self.assertRaisesRegex(PyramidError, OUTDATED if node in (GATE, OUTCOME) else "Stale audit guard"):
            self.accept(node, check)
        self.assertEqual(before, self.ledger())
        if not accepted:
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

    def test_result_counts_while_nothing_changes_its_node(self):
        """An upgrade costs no Check then."""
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
                        self.assertEqual(("ready", []), (self.pending("--node", node)["status"], host.nodes))
                self.assert_counts(True, node, check)

    def test_result_of_a_gate_counts_only_for_the_version_that_it_audited(self):
        """The guard contains the work below the gate only. 5.3 also audits a gate that nobody has implemented yet."""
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
            "after a rework": (True, [work, rework, saved]),
            "after a failed audit": (True, [work, reject, work, saved]),
            "after a missing proof": (True, [work, miss_proof, saved]),
            "after a finding": (True, [work, review, saved]),
            "after other work in a restored project": (True, [self.branch, rework_below, work, saved]),
            "after a replan of a restored project": (True, [self.branch, self.replan, work, saved]),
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
            "with a lost event": (False, [self.saved_outcome, self.lose_event])})

    def saved_outcome(self):
        return self.saved(OUTCOME)

    def test_result_is_not_proven_by_a_packet_that_cannot_be_built(self):
        """5.3 can have used a larger budget than the default one."""
        self.cover()
        self.implement_gate()
        check = self.saved()
        for budget in self.cases((1000, pyramid_check_legacy.DEFAULT_CONTEXT_BYTES)):
            with self.subTest(budget=budget), patch.object(pyramid_check_legacy, "DEFAULT_CONTEXT_BYTES", budget):
                self.assert_counts(budget > 1000, GATE, check)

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
                self.assert_counts(not drifted, GATE, check)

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
            "without a restore": (True, [work, amend, self.saved])})

    def test_binding_proves_a_task_and_the_intent_without_the_ledger(self):
        for node in self.cases((NODE, INTENT)):
            with self.subTest(node=node):
                self.reach(node)
                if node == NODE:
                    self.implement()
                check = self.saved(node)
                self.lose_event()
                self.assert_counts(True, node, check)

    def test_preview_reads_a_long_ledger_once(self):
        """An upgraded project can have many such receipts. Nearly all of them were submitted long ago."""
        def cost():
            ledger, packet = (Mock(wraps=getattr(pyramid_check_legacy, name))
                              for name in ("event_chain_validation_errors", "active_binding"))
            with patch.multiple(pyramid_check_legacy, event_chain_validation_errors=ledger, active_binding=packet):
                return sorted(entry[2] for entry in self.listed()), ledger.call_count, packet.call_count

        self.reach(GATE)
        self.implement_gate()
        self.accept(GATE, self.saved(note="submitted"))
        self.assertEqual(([], 1, 0), cost())
        self.rework()
        for note in ("first", "second"):
            self.saved(note=note)
        self.assertEqual((["first", "second"], 1, 1), cost())

    def test_rework_of_a_gate_beside_an_outcome_retires_its_result(self):
        """A gate can validate an outcome and contribute to something else. The guard of the outcome leaves it out."""
        def move_gate(plan):
            plan["nodes"].append(self.another(plan, GATE, "GATE-900"))
            plan["edges"] = [{**edge, "to": INTENT} if (edge["from"], edge["type"]) == (GATE, "contributes-to") else edge
                             for edge in plan["edges"]]
            plan["edges"] += [{"from": "GATE-900", "to": INTENT, "type": "contributes-to"},
                              {"from": INTENT, "to": "GATE-900", "type": "validated-by"},
                              *({"from": "GATE-900", "to": node, "type": "validation-requires"} for node in (OUTCOME, GATE))]

        def reject(node):
            self.verdict(node, finds_a_defect, "fail")

        def rework(start):
            start(GATE)
            with self.host(supplies_proof):
                self.accept(GATE, self.implemented(GATE))

        self.replan(change=move_gate)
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
                self.assert_counts(not start, OUTCOME, check)


class PacketSizes(FindingCase):
    prepare = checks.AddedContext.prepare

    def test_results_for_two_packets_are_both_listed(self):
        """The budget decides what an automatic Check gets to see. Each answer keeps its own file."""
        with self.host(with_note("first", finds_a_defect), with_note("second")) as host:
            self.submit(self.work())
            self.attempt("automatic", "--context-bytes", 40000)
            self.assertEqual([NODE] * 2, host.nodes)
        self.assertCountEqual([(NODE, "audit", "first", "link"), (NODE, "audit", "second")], self.listed())


if __name__ == "__main__":
    unittest.main()
