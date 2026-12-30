"""Small deterministic parser cases beyond the full CLI journeys."""
import sys
from pathlib import Path
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from pyramid_coverage_reports import junit_counts, line_counts


class CoverageReportTests(unittest.TestCase):
    def parse(self, payload, fmt="lcov"):
        gate = dict(format=fmt, include=["src/**/*.py"], exclude=["src/generated/**"])
        return line_counts(payload.encode(), gate, "/project", {"src/x.py": 3}, None)

    def test_lcov_requires_complete_distinct_source_and_valid_line_numbers(self):
        header = "TN:fixture\nSF:src/x.py\n"
        for body in ("DA:1,1\nDA:1,0", "DA:0,1", "DA:4,1", "DA:2,-1",
                     "DA:1,2\nLF:2", "DA:2,0\nLH:1", "DA:2,1\nSF:y"):
            with self.subTest(body=body), self.assertRaises(ValueError):
                self.parse(header + body + "\nend_of_record\n")
        record = header + "DA:1,2,checksum\nDA:2,0\nLF:2\nLH:1\nend_of_record\n"
        for raw in (record + record, record + record.replace("x.py", "missing.py"),
                    record.replace("end_of_record", ""), record.replace("src/", "../src/")):
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                self.parse(raw)
        self.assertEqual({"covered": 1, "total": 2, "project_total": 2},
                         self.parse(record.replace("src/", "/project/src/") +
                                    record.replace("src/", "src/generated/")))

    def test_json_ignores_percentages_and_rejects_inconsistent_or_duplicate_data(self):
        lines = '{"executed_lines":[1],"missing_lines":[2],"summary":{"percent_covered":100}}'
        good = '{"files":{"src/x.py":' + lines + '}}'
        self.assertEqual({"covered": 1, "total": 2, "project_total": 2}, self.parse(good, "coverage-json"))
        for raw in (good.replace("[1]", "[true]"), good.replace("[1]", "[1,1]"),
                    good.replace("[1]", "[2]"), good.replace("[2]", "[100]"),
                    good.replace("percent_covered", "num_statements"), good.replace("missing_lines", "other"),
                    '{"files":{"src/x.py":' + lines + ',"src/x.py":' + lines + '}}'):
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                self.parse(raw, "coverage-json")

    def test_report_metadata_cannot_supply_or_conceal_test_outcomes(self):
        for sample in (b"<system-out><testcase/></system-out>",
                       b"<properties><property><testcase/></property></properties>",
                       b"<properties><testsuite><testcase/></testsuite></properties>",
                       b"<testcase><system-err><failure/></system-err></testcase>",
                       b"<testcase><properties><skipped/></properties></testcase>",
                       b'<testcase disabled="unknown"/>'):
            with self.subTest(sample=sample), self.assertRaises(ValueError):
                junit_counts(b"<testsuite>" + sample + b"</testsuite>")
        valid = (b'<testsuites><testsuite><testsuite><properties><property name="run"/></properties>'
                 b'<testcase><system-out>&lt;skipped/&gt;</system-out></testcase>'
                 b'<testcase disabled="True"/></testsuite></testsuite></testsuites>')
        self.assertEqual({"passed": 1, "failed": 0, "skipped": 1}, junit_counts(valid))

    def test_junit_requires_executed_cases_and_consistent_totals(self):
        for sample in (b"<testsuite/>", b'<testsuite tests="2"><testcase/></testsuite>',
                       b'<testsuite skipped="1"><testcase/></testsuite>',
                       b'<!DOCTYPE testsuite><testsuite><testcase/></testsuite>',
                       b'<testsuite><testcase status="unknown"/></testsuite>'):
            with self.subTest(sample=sample), self.assertRaises(ValueError):
                junit_counts(sample)
        tests = junit_counts(b'<testsuites tests="4"><testsuite><testcase/><testcase result="failed"/>'
                              b'<testcase status="notrun"/><testcase><skipped/></testcase></testsuite></testsuites>')
        self.assertEqual({"passed": 1, "failed": 1, "skipped": 2}, tests)
