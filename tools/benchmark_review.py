"""Compare two local Pyramid CLIs on an isolated, frozen project copy. No dispatch."""
import argparse
import json
import os
from pathlib import Path
from statistics import median
import subprocess
import sys
import time


def inspect(cli, project, query):
    command = [sys.executable, "-B", str(cli), "inspect", "--project", str(project), "--json", *query]
    started = time.perf_counter()
    response = subprocess.run(command, capture_output=True, timeout=180, check=True,
                              env={**os.environ, "PYRAMID_USAGE": "off"})
    ms = (time.perf_counter() - started) * 1000
    data = json.loads(response.stdout)
    if query[0] == "--status":
        for key in ("model_activity", "stale_inspections"):
            data.pop(key, None)
    return data, ms


def query_result(cli, project, query, baseline):
    if baseline and "--with-harness" in query:
        ready, a = inspect(cli, project, ["--audit-readiness", query[1], "--full"])
        harness, b = inspect(cli, project, ["--harness", query[1], "--full"])
        return {"schema": "pyramid-audit-preparation-v1", "readiness": ready, "harness": harness}, a + b
    return inspect(cli, project, query)


def measure(clis, project, query, repeats):
    reference = None
    timings = [[], []]
    for trial in range(repeats + 1):
        for side in ((1, 0) if trial % 2 == 0 else (0, 1)):
            result, elapsed = query_result(clis[side], project, query, side == 0)
            if reference is None:
                reference = result
            if result != reference:
                raise ValueError(f"Query changed across versions or trials: {query}")
            if trial:
                timings[side].append(round(elapsed, 3))
    old, new = timings
    return {"query": query, "baseline_ms": old, "candidate_ms": new,
            "baseline_median_ms": round(median(old), 2), "candidate_median_ms": round(median(new), 2),
            "median_paired_saving_pct": round(median(100 * (1 - b / a) for a, b in zip(old, new)), 2),
            "same_result": True}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", type=Path, required=True, help="Reference scripts/pyramid.py")
    parser.add_argument("--candidate", type=Path,
                        default=Path(__file__).resolve().parents[1] / "plugins/pyramid-task/scripts/pyramid.py")
    parser.add_argument("--frozen-project", type=Path, required=True)
    parser.add_argument("--node", action="append", required=True)
    parser.add_argument("--pairs", type=int, default=6)
    parser.add_argument("--combined", action="store_true",
                        help="Compare two full baseline calls to a single --with-harness query")
    args = parser.parse_args()
    if args.pairs < 1:
        parser.error("At least one pair required")
    tests = []
    for node in args.node:
        queries = [["--audit-readiness", node, "--with-harness", "--full"]] if args.combined else [
            ["--harness", node, "--explain", "--full"], ["--status", node],
            ["--audit-readiness", node, "--full"]]
        for query in queries:
            tests.append(measure([args.baseline, args.candidate], args.frozen_project, query, args.pairs))
    print(json.dumps({"pairs": args.pairs, "warmups": 1, "comparisons": tests}, indent=2))


if __name__ == "__main__":
    main()
