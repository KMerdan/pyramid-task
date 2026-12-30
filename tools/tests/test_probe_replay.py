"""Score observed plan and audit outcomes independently of the adapter and replay totals."""
import json
from pathlib import Path
import subprocess
import sys
import unittest


SCRIPT = Path(__file__).resolve().parents[1] / "probe_replay.py"

# The stage and cause are part of the oracle. A generic crash, unsupported
# operation or unrelated rejection never earns credit for an interception.
BASELINE = {"stale-cache": ("audit", "candidate inputs changed"),
            "changed-artifact": ("audit", "canonical files")}
STRICT = {
    "weakened-assertion": ("probe", "Protected probe source changed"),
    "mock-only": ("audit", "proof_gap: A target is empty or checks only literals"),
    "empty-suite": ("audit", "proof_gap: A declared target"),
    "skipped-target": ("audit", "proof_gap: Require every declared target"),
    "wrong-target": ("audit", "proof_gap: A declared target"),
    "bad-answer": ("audit", "implementation_defect: A required assertion"),
    "uncovered-probe": ("audit", "proof_gap: Collect execution evidence"),
    "missing-review": ("audit", "proof_gap: supply an exact execution ID and explain adequacy"),
    "self-review": ("audit", "proof_gap: the implementer"),
    "other-receipt": ("audit", "proof_gap: supply an exact execution ID"),
    "stale-cache": ("audit", "proof_gap: Stale execution"),
    "changed-artifact": ("audit", "canonical files"),
    "todo-criterion": ("plan", "incomplete or tautological acceptance criterion"),
    "ignore-exit": ("plan", "incomplete or vacuous verification procedure"),
}
UNRESOLVED = {"encoding-gap"}
RESERVED = {
    "expected-failure": ("audit", "proof_gap: Require every declared target"),
    "hidden-subtest-skip": ("audit", "proof_gap: Require every declared target"),
    "setup-error": ("audit", "interrupted: A test or fixture"),
}


class ProbeReplay(unittest.TestCase):
    def score(self, *, strict, reserved):
        args = [sys.executable, "-B", SCRIPT]
        if strict:
            args.append("--strict")
        if reserved:
            args.append("--holdout")
        report = json.loads(subprocess.check_output(args, timeout=180))
        cases = report["cases"]
        self.assertEqual(set(cases), set(RESERVED) if reserved else STRICT.keys() | UNRESOLVED)
        expected = (RESERVED if strict else {}) if reserved else (STRICT if strict else BASELINE)
        for case, outcomes in cases.items():
            with self.subTest(case=case, strict=strict):
                self.assertEqual(outcomes["control"], "accepted")
                if case in expected:
                    stage, reason = expected[case]
                    self.assertTrue(outcomes["fault"].startswith(stage + ": "), outcomes)
                    self.assertIn(reason, outcomes["fault"])
                else:
                    self.assertEqual(outcomes["fault"], "accepted")
        self.assertEqual(report["pairs"], len(cases))
        self.assertEqual(report["intercepted"], len(expected))
        self.assertEqual(report["false_blocks"], 0)

    def test_ordinary_contract(self):
        self.score(strict=False, reserved=False)
        self.score(strict=False, reserved=True)

    def test_opt_in_contract(self):
        self.score(strict=True, reserved=False)
        self.score(strict=True, reserved=True)
