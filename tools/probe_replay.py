"""Offline paired trials of real V3 updates and audits. No model or network calls."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time

PLUGIN = Path(__file__).resolve().parents[1] / "plugins/pyramid-task"
NODE, EV = "RESEARCH-101", "EVREQ-101-01"
TARGETS = ["test_operation.Check.test_supported", "test_operation.Check.test_unknown"]
CASES = ("weakened-assertion", "empty-suite", "skipped-target", "wrong-target", "bad-answer",
         "uncovered-probe", "missing-review", "self-review", "other-receipt", "stale-cache",
         "changed-artifact", "todo-criterion", "ignore-exit", "mock-only", "encoding-gap",
         "expected-failure", "hidden-subtest-skip", "setup-error")
HOLDOUT = CASES[-3:]


def sha(content):
    return hashlib.sha256(content).hexdigest()


def fixture(case):
    implementation = "def supported(v): return v == 1\n"
    expected = "self.assertFalse(supported(2))"
    test = {
        "skipped-target": "self.skipTest('Unavailable')",
        "hidden-subtest-skip": "\n        with self.subTest(): self.skipTest('Not run')",
        "mock-only": "self.assertFalse(False)",
        "setup-error": "raise RuntimeError('No fixture')",
    }.get(case, expected)
    decorator = "    @unittest.expectedFailure\n" if case == "expected-failure" else ""
    tests = ("import unittest\nfrom operation import supported\nclass Check(unittest.TestCase):\n"
             "    def test_supported(self): self.assertTrue(supported(1))\n"
             f"{decorator}    def test_unknown(self): {test}\n")
    if case == "empty-suite":
        tests = "import unittest\n"
    if case == "wrong-target":
        tests = tests.replace("test_unknown", "test_another")
    if case in {"bad-answer", "mock-only", "weakened-assertion", "expected-failure"}:
        implementation = "def supported(v): return True\n"
    if case == "encoding-gap":
        implementation = "def supported(v): return v in (1, 3)\n"
    return implementation, tests


def plan_for(plugin, tests, case, strict):
    plan = json.loads((plugin / "assets/example-plan.json").read_text())
    plan["schema_version"] = 2
    for n in plan["nodes"]:
        n["agent"]["evidence_outputs"] = ["observations/**"]
        for ev in n["required_evidence"]:
            spec = ev["verification"] = {
                "criteria": [c["id"] for c in n["acceptance_criteria"]],
                "method": "command", "procedure": "Check supported and unknown operations",
                "inputs": ["operation.py", "test_operation.py"], "observations": ["internal"],
                "not_applicable": {"external": "Internal transformation", "visual": "No UI"},
                "environment": "Python standard library",
            }
            if n["id"] == NODE:
                n["acceptance_criteria"][0]["description"] = (
                    "TODO" if case == "todo-criterion" else "Accept operation 1 only")
                if case == "ignore-exit":
                    spec["procedure"] = "python3 -m unittest || true"
                if strict:
                    spec["probe"] = {"adapter": "python-unittest-v1", "targets": TARGETS,
                                     "inputs": list(spec["inputs"]),
                                     "protected": {"test_operation.py": sha(tests.encode())}}
    return plan


def write(root, name, data):
    path = root / name
    path.write_text(json.dumps(data))
    return path


def trial(plugin, temp, case, strict):
    import pyramid_core as core
    root = temp / "candidate"
    root.mkdir()
    source, tests = fixture(case)
    code, test = root / "operation.py", root / "test_operation.py"
    test.write_text(tests)
    code.write_text(source)
    plan = plan_for(plugin, tests, case, strict)
    stage = "plan"
    try:
        core.create_project(root, write(temp, "plan.json", plan), "owner", mode="greenfield")
        stage = "update"
        core.take_task(root, "worker", nid=NODE)
        if case == "weakened-assertion":
            test.write_text(tests.replace("self.assertFalse(supported(2))", "self.assertTrue(True)"))
        path = root / "observations/result.txt"
        path.parent.mkdir()
        path.write_text("Worker claims both operation cases passed.\n")
        proof = core.inspect_project(root, harness=NODE)["proof_templates"][0]
        proof["run"]["observations"][0].update(
            result="passed", summary="Both cases pass", reviewer="worker",
            artifacts=[{"path": "observations/result.txt", "sha256": sha(path.read_bytes())}])
        result = {"schema": "agent-result-v1", "task": NODE, "outcome": "implemented", "changed_files": [],
                  "checks": [], "acceptance_evidence": [], "proofs": [proof],
                  "discovered_risks": [], "suggested_graph_changes": []}
        core.update_task(root, NODE, "worker", "implemented", result_path=write(temp, "result.json", result))
        reviewer = "worker" if case == "self-review" else "reviewer"
        audit = {"schema": "audit-result-v1", "target": NODE, "result": "pass",
                 "affected_claims": [NODE], "recommended_action": "advance"}
        if strict:
            from pyramid_probe import collect
            stage = "probe"
            if case != "uncovered-probe":
                preview = collect(root, NODE, requirement=EV)
                run = collect(root, NODE, requirement=EV, approve=preview["approval_sha256"])
                proof_id = run["current"]["proof_id"]
                if case == "other-receipt":
                    proof_id = "PROBE-" + "0"*64
                audit["evidence_bundle"] = [{
                    "requirement": EV, "proof_id": proof_id,
                    "adequacy": "" if case == "missing-review" else "The two targets exercise both branches.",
                    "reviewer": reviewer}]
        else:
            # Execute the same declared targets but feed only the worker's account
            # to v2, as an ordinary unbound command result could do.
            if case != "uncovered-probe":
                subprocess.run([sys.executable, "-B", "-S", "-m", "unittest", *TARGETS],
                               cwd=root, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10)
        stage = "audit"
        if case == "stale-cache":
            code.write_text(source + "# updated after collection\n")
        if case == "changed-artifact":
            published = core.load_project(root)[2]["nodes"][NODE]["last_result"]["proofs"][0]
            (root / published["run"]["observations"][0]["artifacts"][0]["path"]).write_text("changed")
        core.audit_node(root, NODE, reviewer, "pass", write(temp, "audit.json", audit))
        return "accepted"
    except core.PyramidError as exc:
        return stage + ": " + str(exc).splitlines()[-1][:180]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--plugin", type=Path, default=PLUGIN)
    parser.add_argument("--strict", action="store_true")
    parser.add_argument("--holdout", action="store_true")
    args = parser.parse_args()
    plugin = args.plugin.resolve()
    sys.path.insert(0, str(plugin / "scripts"))
    started = time.monotonic()
    rows = {}
    for case in CASES:
        if (case in HOLDOUT) != args.holdout:
            continue
        row = rows[case] = {}
        for label, fault in (("fault", case), ("control", None)):
            with tempfile.TemporaryDirectory() as directory:
                temp = Path(directory).resolve()
                os.environ.update(PYRAMID_USAGE="off", PYRAMID_INVENTORY_DIR=str(temp / "inventory"),
                                  PYRAMID_PROBE_DIR=str(temp / "probes"))
                row[label] = trial(plugin, temp, fault, args.strict)
    print(json.dumps({"strict": args.strict, "pairs": len(rows), "model_calls": 0,
                      "intercepted": sum(r["fault"] != "accepted" for r in rows.values()),
                      "false_blocks": sum(r["control"] != "accepted" for r in rows.values()),
                      "seconds": round(time.monotonic() - started, 3), "cases": rows}, indent=2))


if __name__ == "__main__":
    main()
