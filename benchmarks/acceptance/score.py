"""Recheck paired results and summarize per-pair elapsed reductions."""
import json
from pathlib import Path
from statistics import median
import sys


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def check(path, shared):
    rows = list(map(json.loads, path.read_text().splitlines()))
    kinds = ("close", "route", "receipt", "environment", "regression")
    expected = [(s, k, "BA" if (i + j) % 2 else "AB")
                for i, s in enumerate((17, 43, 89, 137)) for j, k in enumerate(kinds)]
    require([(r["seed"], r["kind"], r["order"]) for r in rows] == expected, "missing or reordered pairs")
    for row in rows:
        kind = row["kind"]
        closing = kind == "close"
        targets = (["OUTCOME-010", "INTENT-001"] if closing else
                   ["RESEARCH-101", "CONTRACT-102", "TASK-201", "GATE-290"])
        reuse = {"close": targets, "route": ["CONTRACT-102"], "receipt": ["RESEARCH-101"],
                 "environment": [], "regression": ["CONTRACT-102"]}[kind]
        rejected = ["RESEARCH-101", "TASK-201", "GATE-290"] if kind == "regression" else []
        require(row["reused"] == reuse and row["rejected"] == rejected, "invalid decisions")
        require(list(row["decisions"]) == targets, "wrong targets")
        require(set(row["observations"]) == ({"held"} if closing else set(targets)-set(rejected)),
                "missing output")
        for name, d in row["decisions"].items():
            require(d["reuse"] == (name in reuse) and not d["closure"], "unexpected readiness")
            require(d["ready"] == (not d["blockers"]), "inconsistent blockers")
            require(d["ready"] == (not closing and name in reuse), "unexpected audit readiness")
        for arm in "AB":
            data = row[arm]
            require(data["version"] == ("4.6.0" if arm == "A" else "5.0.0-dev.1"), "wrong version")
            queries = len(targets) if arm == "B" else (9 if shared and not closing else 3 * len(targets))
            require(data["decision_queries"] == queries, "wrong query count")
            require(0 < data["query_seconds"] <= data["seconds"], "invalid time")
            require(data["executions"] == len(targets)-len(reuse), "unexpected rerun")
    return rows


def report(rows):
    for close in (True, False):
        subset = [r for r in rows if (r["kind"] == "close") == close]
        print("close" if close else "candidate", len(subset),
              "queries", [sum(r[a]["decision_queries"] for r in subset) for a in "AB"],
              "runs", [sum(r[a]["executions"] for r in subset) for a in "AB"])
        for metric in ("query_seconds", "seconds"):
            savings = [100*(1-r["B"][metric]/r["A"][metric]) for r in subset]
            print(metric, "ms", [round(1000*median(r[a][metric] for r in subset), 2) for a in "AB"],
                  "median %", round(median(savings), 2), "wins", sum(s > 0 for s in savings))


if __name__ == "__main__":
    main, shared = sys.argv[1:] or [Path(__file__).with_name(n) for n in ("results.jsonl", "shared.jsonl")]
    first, second = check(Path(main), False), check(Path(shared), True)
    for a, b in zip(first, second):
        for key in ("decisions", "observations", "reused", "rejected"):
            require(a[key] == b[key], key + " changed across runs")
    report(first)
    report(second)
