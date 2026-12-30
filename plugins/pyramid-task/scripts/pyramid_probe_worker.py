"""Private Python unittest adapter, run by the host in an approved copy."""
from __future__ import annotations

import ast
import inspect
import json
import os
import sys
import textwrap
import unittest
from pathlib import Path


def literal_test(case):
    """Recognize simple, successful assertions whose entire input is literal.

    Limit this to plain TestCase methods without fixture hooks or decorators.
    A helper, custom assertion, data dependency or dynamic case needs review.
    """
    cls = type(case)
    if (cls.__bases__ != (unittest.TestCase,) or
            any(name in vars(cls) for name in ("setUp", "tearDown", "setUpClass", "tearDownClass"))):
        return False
    method = vars(cls).get(case._testMethodName)
    if not inspect.isfunction(method):
        return False
    try:
        definition = ast.parse(textwrap.dedent(inspect.getsource(method))).body[0]
    except (OSError, TypeError, IndexError, ValueError, SyntaxError, RecursionError):
        return False
    if not isinstance(definition, ast.FunctionDef) or definition.decorator_list:
        return False
    for statement in definition.body:
        if isinstance(statement, ast.Pass) or (isinstance(statement, ast.Expr)
                                             and isinstance(statement.value, ast.Constant)):
            continue
        if isinstance(statement, ast.Assert) and isinstance(statement.test, ast.Constant):
            continue
        if not isinstance(statement, ast.Expr) or not isinstance(statement.value, ast.Call):
            return False
        call = statement.value
        if (not isinstance(call.func, ast.Attribute) or not isinstance(call.func.value, ast.Name)
                or call.func.value.id != "self" or call.func.attr in vars(cls)
                or call.func.attr not in {"assertTrue", "assertFalse", "assertEqual", "assertNotEqual",
                                         "assertIs", "assertIsNot", "assertIsNone", "assertIsNotNone"}
                or call.keywords or not all(isinstance(arg, ast.Constant) for arg in call.args)):
            return False
    return True


class Results(unittest.TestResult):
    """Emit actual unittest events, including skipped subtests and fixture errors."""
    def __init__(self):
        super().__init__()
        self.records = []

    def record(self, case, outcome):
        self.records.append([case.id(), outcome])

    def addSuccess(self, case):
        self.record(case, "literal_only" if literal_test(case) else "passed")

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
