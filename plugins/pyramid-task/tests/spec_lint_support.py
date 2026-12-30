"""Run paired specification admission trials against an installed-source checkout."""
import argparse
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--plugin", type=Path, default=Path(__file__).resolve().parents[1])
    plugin = parser.parse_args().plugin.resolve()
    if not (plugin / "tests/test_execution_probes.py").is_file():
        parser.error("Point --plugin at a checkout with the execution probe fixtures.")
    sys.path[:0] = [str(plugin / "tests"), str(plugin / "scripts")]
    os.environ["PYRAMID_USAGE"] = "off"

import test_execution_probes as fixtures
import test_model_routing as routing
import pyramid_core as core
import pyramid_lean as lean


NID, TARGET = fixtures.NID, fixtures.TARGET
PLAN = ("constant", "assert-true", "placeholder", "no-tests", "fallback", "exit-zero")
WORK = {"criteria": {"acceptance_criteria": []}, "lean": {"lean_spec": {}},
        "upstream": {"contract": {"ensures": []}}, "metadata": {"changed_files": ["./.pyramid/plan.json"]}}
CASES = (*PLAN, *WORK, "deliverables", "dependency", "active-replan", "unrelated-atom", "routed-work")


class AdmissionFixture(unittest.TestCase):
    def setUp(self):
        fixture = self.fixture = fixtures.ExecutionProbeTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        self.root, self.plan = fixture.root, fixture.plan
        self.case, self.spec = fixture.case, fixture.spec
        self.node = self.case.node(NID)

    def create(self):
        core.create_project(self.root, self.case.write("plan.json", self.plan), "planner", mode="greenfield")

    def claim(self):
        self.create()
        self.fixture.source.write_text(fixtures.SOURCE)
        self.fixture.test.write_text(fixtures.TESTS)
        self.case.artifact = self.root / "proof-output" / "result.txt"
        self.case.artifact.parent.mkdir()
        self.case.artifact.write_text("Observed implementation")
        core.take_task(self.root, "worker", nid=NID)

    def submit(self, case, fault):
        if case in PLAN:
            fields = {
                "constant": (self.node["acceptance_criteria"][0], "description", "42 == 42"),
                "assert-true": (self.plan["intent"]["success_evidence"][0], "description", "assert True"),
                "placeholder": (self.node["required_evidence"][0], "description", "TBD"),
                "no-tests": (self.spec, "procedure", "run-tests --passWithNoTests"),
                "fallback": (self.spec, "procedure", "python3 -m unittest || /bin/true"),
                "exit-zero": (self.spec, "procedure", "pytest ; exit 0"),
            }
            if fault:
                record, key, value = fields[case]
                record[key] = value
            self.create()
        elif case in WORK:
            self.claim()
            result = self.case.result(NID)
            if fault:
                result.update(WORK[case])
            else:
                result["suggested_graph_changes"] = [WORK[case]]
            core.update_task(self.root, NID, "worker", "implemented",
                             result_path=self.case.write("result.json", result))
            self.assertEqual(core.load_project(self.root)[1], self.plan)
        elif case in ("deliverables", "dependency"):
            self.create()
            if not fault:
                self.plan["edges"].reverse()
            elif case == "deliverables":
                self.node["agent"]["deliverables"] = ["Less than the approved public output"]
            else:
                self.plan["edges"].append({"from": "TASK-201", "to": NID, "type": "requires"})
            core.replan_project(self.root, self.case.write("edit.json", self.plan), "planner", "change", True)
        elif case == "active-replan":
            self.claim()
            self.node["acceptance_criteria"][0]["description"] = "Check only the happy path."
            actor = "worker" if fault else "planner"
            core.replan_project(self.root, self.case.write("edit.json", self.plan), actor,
                                "owner decision", True, allow_intent_change=True)
            self.assertIsNone(core.load_project(self.root)[2]["nodes"][NID]["owner"])
        elif case == "unrelated-atom":
            self.spec["lean_bindings"] = {x: {"criterion": "AC-101-01", "target": TARGET} for x in ("x", "y")}
            formulas = {k.split("/")[-1]: "!x y; x !y" for g in lean.contract_text(self.plan).values() for k in g}
            if fault:
                formulas["AC-101-01"] = "x"
            self.assertTrue(lean.check_plan(self.plan, formulas, self.fail)["checks"])
        elif case == "routed-work":
            session = routing.RoutingTests()
            session.setUp()
            self.addCleanup(session.doCleanups)
            session.plan = self.plan
            session.create()
            session.cli("take", "--node", NID, "--actor", "worker")
            receipts = session.root / ".pyramid/model-runs"
            original = set(receipts.glob("*.json"))
            try:
                changes = {"lean_acceptance": {}} if fault else {"suggested_graph_changes": ["Review criteria"]}
                session.worker(changes, "work", NID)
            except core.PyramidError:
                self.assertEqual(set(receipts.glob("*.json")), original)
                raise
        else:
            self.fail(case)


def trial(case, fault):
    fixture = AdmissionFixture()
    try:
        fixture.setUp()
        fixture.submit(case, fault)
        return "accepted"
    except core.PyramidError as exc:
        return str(exc).splitlines()[-1]
    finally:
        fixture.doCleanups()


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as inventory:
        os.environ["PYRAMID_INVENTORY_DIR"] = inventory
        rows = {case: {"fault": trial(case, True), "control": trial(case, False)} for case in CASES}
        print(json.dumps(rows, indent=2))
        if any(row["control"] != "accepted" for row in rows.values()):
            sys.exit("One or more valid controls were blocked.")
