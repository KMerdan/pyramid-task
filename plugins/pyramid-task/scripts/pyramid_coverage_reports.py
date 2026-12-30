"""Deterministic C03 report parsing. Never execute, resolve or open report paths."""
from __future__ import annotations

import json
import re
import xml.etree.ElementTree as ET

from pyramid_coverage_policy import measured_source


def _require(condition):
    if not condition:
        raise ValueError("Incomplete coverage evidence")


def junit_counts(raw: bytes) -> dict:
    text = raw.decode("utf-8-sig")
    _require("<!DOCTYPE" not in text and "<!ENTITY" not in text and "\x00" not in text)
    try:
        tree = ET.fromstring(text)
    except ET.ParseError as exc:
        raise ValueError("Invalid JUnit document") from exc
    counts = {"passed": 0, "failed": 0, "skipped": 0}
    _require(tree.tag in ("testsuites", "testsuite"))
    for suite in tree.iter():
        if suite.tag not in ("testsuite", "testsuites"):
            # Descendant counts must never include verdicts hidden inside
            # logs or properties, or a testcase nested under a testcase.
            if suite.tag != "testcase":
                _require(all(item.tag not in ("testsuite", "testsuites", "testcase",
                                              "failure", "error", "skipped") for item in suite))
            continue
        _require(all(item.tag in ("testsuite", "testcase", "properties", "system-out", "system-err")
                     for item in suite))
        if "tests" in suite.attrib:
            _require(int(suite.get("tests")) == sum(1 for _ in suite.iter("testcase")))
        for key in ("failures", "errors", "skipped", "disabled"):
            if key in suite.attrib:
                number = int(suite.get(key))
                tag = {"failures": "failure", "errors": "error"}.get(key, key)
                _require(number == sum(1 for _ in suite.iter(tag)))
    for case in tree.iter("testcase"):
        status = case.get("status", "passed").lower()
        result = case.get("result", "passed").lower()
        disabled = case.get("disabled", "false").lower()
        _require(disabled in ("true", "false", "0", "1"))
        _require(all(item.tag in ("failure", "error", "skipped", "properties", "system-out", "system-err")
                     for item in case))
        if (case.find("failure") is not None or case.find("error") is not None or
                {status, result}.intersection(("fail", "failed", "error"))):
            counts["failed"] += 1
        elif (case.find("skipped") is not None or disabled in ("true", "1") or
              {status, result}.intersection(("skip", "skipped", "disabled", "notrun", "suppressed"))):
            counts["skipped"] += 1
        else:
            _require(status in ("passed", "success", "run") and
                     result in ("passed", "pass", "success", "completed"))
            counts["passed"] += 1
    _require(sum(counts.values()) > 0)
    return counts


def _unique(items):
    result = dict(items)
    _require(len(items) == len(result))
    return result


def _lines(numbers):
    _require(isinstance(numbers, list) and all(type(n) is int and n > 0 for n in numbers))
    _require(len(numbers) == len(set(numbers)))
    return set(numbers)


def _coverage_json(text):
    data = json.loads(text, object_pairs_hook=_unique)
    _require(isinstance(data, dict) and isinstance(data.get("files"), dict))
    for name, item in data["files"].items():
        _require(isinstance(item, dict))
        hit = _lines(item.get("executed_lines"))
        missed = _lines(item.get("missing_lines"))
        excluded = _lines(item.get("excluded_lines", []))
        # coverage.py can trace an executed line marked "pragma: no cover".
        hit -= excluded
        _require(not missed.intersection(hit | excluded))
        summary = item.get("summary", {})
        _require(isinstance(summary, dict))
        for key, value in (("covered_lines", len(hit)), ("missing_lines", len(missed)),
                           ("num_statements", len(hit | missed))):
            if key in summary:
                _require(type(summary[key]) is int and summary[key] == value)
        yield name, hit, hit | missed


def _lcov(text):
    name = None
    for row in text.splitlines():
        if not row or row.startswith(("#", "TN:")):
            continue
        if row.startswith("SF:"):
            _require(name is None)
            name, hit, lines, counts = row[3:], set(), set(), {}
            continue
        _require(name is not None)
        if row == "end_of_record":
            _require(counts.get("LF", len(lines)) == len(lines) and counts.get("LH", len(hit)) == len(hit))
            _require(lines or counts.get("LF") == 0)
            yield name, hit, lines
            name = None
        elif row.startswith("DA:"):
            match = re.fullmatch(r"DA:([1-9][0-9]*),([0-9]+)(?:,[^,]+)?", row)
            _require(match)
            number, hits = map(int, match.groups())
            _require(number not in lines)
            lines.add(number)
            if hits:
                hit.add(number)
        elif row.startswith(("LH:", "LF:")):
            key, value = row.split(":", 1)
            _require(key not in counts and value.isdecimal())
            counts[key] = int(value)
        else:
            _require(row.startswith(("FN:", "FNA:", "FNL:", "FNDA:", "FNF:", "FNH:", "BRDA:",
                                     "BRF:", "BRH:", "VER:", "MCDC:", "MCDCF:", "MCDCH:")))
    _require(name is None)


def line_counts(raw: bytes, gate: dict, root: str, sources: dict, changes: dict | None) -> dict:
    records = _lcov if gate["format"] == "lcov" else _coverage_json
    covered = total = project_total = 0
    seen = set()
    for name, hit, lines in records(raw.decode("utf-8-sig")):
        name = name.replace("\\", "/").removeprefix(root + "/").removeprefix("./")
        _require(all(p not in ("", ".", "..") for p in name.split("/")) and name not in seen)
        seen.add(name)
        if name not in sources:
            _require(not measured_source(name, gate))
            continue
        _require(max(lines, default=0) <= sources[name])
        project_total += len(lines)
        if changes is not None:
            lines = lines.intersection(changes[name])
        covered += len(hit.intersection(lines))
        total += len(lines)
    _require(seen.issuperset(sources))
    return dict(covered=covered, total=total, project_total=project_total)


def result_reason(gate: dict, record: dict) -> str:
    """A zero denominator only passes for a nonempty measured changed-scope project."""
    if record["command_exit"] != 0:
        return "command_failed"
    tests = record["tests"]
    if tests is None:
        return "incomplete"
    if tests["failed"]:
        return "tests_failed"
    if tests["skipped"]:
        return "tests_skipped"
    if not tests["passed"] or record["total"] is None:
        return "incomplete"
    if not record["project_total"]:
        return "empty"
    if not record["total"]:
        return "no_applicable_lines" if gate["scope"] == "changed" else "empty"
    if record["covered"] * 100 < gate["minimum"] * record["total"]:
        return "below_minimum"
    return "passed"
