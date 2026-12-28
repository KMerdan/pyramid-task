"""Verify the responsibility counterexample and the manual control through real processes."""
from pathlib import Path
import sys
import tempfile
import unittest


REPOSITORY = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPOSITORY / "tools"))
from baseline_42 import Case, run_report


class RunnerResponsibilityFixtureTests(unittest.TestCase):
    def test_output_success_does_not_hide_executor_identity_in_matrix(self):
        with tempfile.TemporaryDirectory() as directory:
            case = Case(Path(directory).resolve() / "case", REPOSITORY)
            case.runner("B", fallback=True)
            ordinary = case.probe("ordinary", "ordinary")
            faulty = case.probe("faulty", "matrix")
            case.runner("B")
            repaired = case.probe("repaired", "matrix")

        self.assertEqual(0, ordinary["exit"])
        self.assertEqual(1, faulty["exit"])
        self.assertEqual(0, repaired["exit"])
        self.assertEqual(
            [("open", "enabled"), ("open", "disabled"), ("closed", "enabled"), ("closed", "disabled")],
            [(row["editor"], row["runner"]) for row in faulty["cases"]],
        )
        failures = [row for row in faulty["cases"] if not row["responsibility_passed"]]
        self.assertEqual(1, len(failures))
        takeover, = failures
        self.assertEqual(("open", "disabled", 0, "completed\n"),
                         (takeover["editor"], takeover["runner"], takeover["exit"], takeover["output"]))
        receipt, = takeover["receipts"]
        self.assertEqual("editor", receipt["executor"])
        self.assertNotEqual(takeover["runner_pid"], receipt["pid"])
        for row in repaired["cases"]:
            if row["runner"] == "disabled":
                self.assertEqual((3, [], None), (row["exit"], row["files"], row["output"]))
            else:
                receipt, = row["receipts"]
                self.assertEqual(("runner", row["runner_pid"]), (receipt["executor"], receipt["pid"]))

    def test_manual_matrix_blocks_update_then_fresh_repair_closes(self):
        report = run_report(REPOSITORY, "checkout", ("manual-repair",))
        case = report["cases"]["manual-repair"]
        self.assertNotIn("fixture_error", case, case.get("fixture_error"))
        self.assertEqual(("completed", "completed"), (case["a_close"]["status"], case["b_close"]["status"]))
        self.assertEqual((1, 0), tuple(case["probes"][label]["exit"] for label in ("b-faulty", "b-repaired")))
        self.assertTrue(case["a_history_after_b"]["baseline_decision"])
        self.assertEqual(0, report["summary"]["false_blocks"])


if __name__ == "__main__":
    unittest.main()
