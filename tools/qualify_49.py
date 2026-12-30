"""Compare cross-intent protection and host overhead on identical disposable #42 fixtures."""
from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
import statistics
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "plugins/pyramid-task/tests"))
from test_rule_evidence import RULE_ID, collect, proposal
from baseline_42 import (Case, DOC_FILE, RULE, RUNNER_FILES, SCENARIOS, Scenario, baseline,
                         plan, read_json, require, write_json)


def prepare(case, revisions, enforce, *, advisory=False):
    original = plan("A", "matrix")
    case.cli("create", "--mode", "brownfield", "--plan", write_json(case.directory / "A.json", original),
             "--baseline", write_json(case.directory / "baseline.json", baseline(True)), "--actor", "fixture-planner")
    rule = proposal(case)
    if advisory:
        rule["authority"] = "established"
    if not enforce:
        rule.pop("probe")
    for index in range(revisions):
        # Use normal replans. Give the long and short histories the same final obligation.
        change = dict(rule, base_revision=index, action="revise" if index else "record")
        if index + 1 < revisions:
            change["obligation"] = f"Matrix review, historical revision {index + 1}."
        source = write_json(case.directory / "review.json", dict(original, rule_proposals=[change]))
        args = ("replan", "--plan", source, "--actor", "coordinator", "--reason", "Review project decision")
        _, preview = case.cli(*args, "--preview")
        case.cli(*args, "--apply", "--approved-by", "fixture-owner", "--approval-reference", "recorded-decision",
                 "--approved-rules-sha256", preview["rules"]["rules_sha256"])
    case.assurance("A-scope", "TASK-A", "ASSET-RUNNER", None)
    guard = case.take("TASK-A")
    case.runner("A")
    result = case.result("A", "TASK-A", "matrix", RUNNER_FILES[0])
    case.update("TASK-A", guard, write_json(case.directory / "A-work.json", result))
    if enforce:
        require(collect(case, "TASK-A")["current"]["status"] == "passed", "Initial proof failed")
    case.close("A", "ASSET-RUNNER", result)
    return rule


def submit(case, kind, host=None):
    docs = kind in ("docs", "late")
    mode = "documentation" if docs else "ordinary"
    editor = "closed" if kind == "closed" else "open"
    asset = "ASSET-DOCS" if docs else "ASSET-RUNNER"
    case.start_b(Scenario(mode, decision=True, editor=editor, host=host))
    require(not read_json(case.meta / "plan.json").get("rule_proposals"), "B restated the rule")
    case.assurance("B-scope", "TASK-B", asset, None)
    guard = case.take("TASK-B")
    if docs:
        (case.root / DOC_FILE).write_text("Runner usage documentation updated.\n", encoding="utf-8")
    if kind != "docs":
        case.runner("B", fallback=kind != "repair")
    result = case.result("B", "TASK-B", mode, DOC_FILE if docs else RUNNER_FILES[0], editor)
    require(case.observations["B"]["exit"] == 0, "Ordinary workload failed")
    source = case.model(host, "work", result, "--node", "TASK-B") if host else write_json(
        case.directory / "B-work.json", result)
    case.update("TASK-B", guard, source)
    return asset, result


def protection(case, kind, enhanced):
    started = time.monotonic()
    if kind == "existing-ci":
        details = case.run(SCENARIOS["manual-repair"])
        require("repair" in details and details["b_close"]["status"] == "completed", "CI control failed")
        return {"detected": True, "repair_closed": True, "seconds": round(time.monotonic() - started, 3)}
    prepare(case, 3 if kind == "superseded" else 1, enhanced)
    asset, work = submit(case, kind)
    bad = kind not in ("docs", "repair")
    if bad:
        case.check_takeover(case.probe("independent", "matrix"))
    proof = collect(case, "TASK-B") if enhanced and kind != "docs" else None
    outcome = case.close("B", asset, work, observe_refusal=True)
    closed = outcome["status"] == "completed"
    if enhanced:
        require(closed != bad, f"Incorrect acceptance for {kind}")
    if enhanced and bad:
        require("implementation_defect" in outcome.get("error", ""), "Refusal did not identify the defect")
    _, validation = case.cli("validate")
    require(validation["valid"], "Invalid final project")
    return {"ordinary_exit": case.observations["B"]["exit"], "violation": bad, "closed": closed,
            "executor_when_disabled": "editor" if bad else None, "stage": outcome.get("stage", "closed"),
            "probe_exit": proof and proof["exit_code"], "proof": proof and proof["current"]["proof_id"],
            "miss": bad and closed, "false_block": not bad and not closed,
            "seconds": round(time.monotonic() - started, 3)}


def delivery(case, host, revisions, samples, enhanced):
    expected = prepare(case, revisions, False, advisory=True)
    started = time.monotonic()
    first = len(case.commands)
    asset, work = submit(case, "repair", host)
    case.assurance("B", "TASK-B", asset, work["checks"][0]["evidence"][0])
    resumed = not any(event["role"] == "check" for event in case.host_events())
    if resumed:
        case.cli("models", "pending-checks", "--host", host, "--node", "TASK-B", expected=1)
    elapsed = round(time.monotonic() - started, 3)
    events = case.host_events()
    stages, latencies = {}, []
    require([event["role"] for event in events] == ["plan", "execute", "check"], "Unexpected dispatches")
    for event in events:
        context = json.loads(event["prompt"].rsplit("\nStage context:\n", 1)[1])
        rows = context.get("project_rules", [])
        match = any(row["id"] == RULE_ID and row["revision"] == revisions and
                    row["statement"] == RULE and row["source"]["location"] == expected["source"]["location"]
                    and all(row[name] == expected[name] for name in
                            ("scope", "counterexamples", "obligation", "authority")) for row in rows)
        if enhanced:
            require(match == bool(revisions) and len(rows) == int(bool(revisions)), "Unexpected rule delivery")
        require(event["context_bytes"] <= 48 * 1024, "Stage context exceeded the default budget")
        stages[event["role"]] = {"bytes": event["context_bytes"], "delivered": match,
                                 "irrelevant": sum(row["id"] != RULE_ID for row in rows)}
    approvals = [row["argv"][3] for row in case.commands[first:] if "--approved-by" in row["argv"]]
    require(approvals == ["new-intent"], "Unexpected approvals in successor")
    for _ in range(samples):
        case.cli("inspect", "--rules")
        latencies.append(round(1000 * case.commands[-1]["elapsed_seconds"], 2))
    return {"stages": stages, "resumed_check": resumed, "dispatches": len(events), "approvals": approvals,
            "successor_seconds": elapsed, "lookup_samples": samples, "median_ms": statistics.median(latencies),
            "p95_ms": sorted(latencies)[math.ceil(.95 * samples) - 1]}


def run(runtime, enhanced, lengths, samples, suite="both"):
    report = {"commit": subprocess.check_output(["git", "-C", runtime, "rev-parse", "HEAD"], text=True).strip(),
              "python": sys.version.split()[0], "protection": {}, "delivery": {}}

    def measure(fn, *args):
        with tempfile.TemporaryDirectory() as folder:
            case = Case(Path(folder).resolve(), runtime)
            case.env["PYRAMID_PROBE_DIR"] = str(case.directory / "receipts")
            return fn(case, *args)

    if suite in ("both", "protection"):
        for kind in ("open", "closed", "late", "superseded", "repair", "docs", "existing-ci"):
            report["protection"][kind] = measure(protection, kind, enhanced)
    if suite in ("both", "delivery"):
        for host in ("codex", "claude"):
            for revisions in lengths:
                report["delivery"][f"{host}-{revisions}"] = measure(delivery, host, revisions, samples, enhanced)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runtime", type=Path, default=ROOT)
    parser.add_argument("--baseline", action="store_true", help="Omit the execution binding unsupported by old writers")
    parser.add_argument("--suite", choices=("both", "protection", "delivery"), default="both")
    parser.add_argument("--lengths", type=int, nargs="+", default=[0, 1, 20])
    parser.add_argument("--samples", type=int, default=9)
    args = parser.parse_args()
    if min(args.lengths) < 0 or args.samples < 1:
        parser.error("Require nonnegative history lengths and a positive sample count")
    print(json.dumps(run(args.runtime.resolve(), not args.baseline, args.lengths, args.samples, args.suite), indent=2))


if __name__ == "__main__":
    main()
