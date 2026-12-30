"""Private Python unittest adapter, run by the host in an approved copy."""
from __future__ import annotations

import json
import os
import sys
import unittest
from pathlib import Path


class Results(unittest.TestResult):
    """Emit actual unittest events, including skipped subtests and fixture errors."""
    def __init__(self):
        super().__init__()
        self.records = []

    def record(self, case, outcome):
        self.records.append([case.id(), outcome])

    def addSuccess(self, case):
        self.record(case, "passed")

    def addFailure(self, case, error):
        self.record(case, "failed")

    def addError(self, case, error):
        self.record(case, "error")

    def addSkip(self, case, reason):
        self.record(case, "skipped")

    def addExpectedFailure(self, case, error):
        self.record(case, "expected_failure")

    def addUnexpectedSuccess(self, case):
        self.record(case, "unexpected_success")

    def addSubTest(self, case, subtest, error=None):
        if error:
            self.record(case, "failed" if issubclass(error[0], case.failureException) else "error")


def main():
    # Test stdout and tracebacks can contain project data. Capture only case IDs
    # and result classes, keeping diagnostics out of the host's result channel.
    out, sys.stdout = sys.stdout, open(os.devnull, "w")
    sys.path.append(os.getcwd())
    targets = sys.argv[1:]
    suite = unittest.TestLoader().loadTestsFromNames(targets)
    result = Results()
    suite.run(result)
    for target in targets:
        module = target.rsplit(".", 2)[0]
        expected = Path.cwd() / (module.replace(".", "/") + ".py")
        if getattr(sys.modules.get(module), "__file__", None) != str(expected):
            result.records.append([target, "wrong_module"])
    json.dump({"ran": result.testsRun, "observations": result.records}, out, separators=(",", ":"))
    out.flush()
    return int(any(row[1] != "passed" for row in result.records))


if __name__ == "__main__":
    sys.exit(main())
