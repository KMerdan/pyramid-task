"""Verify the resource trial separately from the scope-only trial."""
from collections import Counter
import json
from pathlib import Path
import sys

from run import require
from scope_score import report, score


def evaluate(folder):
    totals = report(folder)
    for case in range(3):
        for arm in "AB":
            group = Counter()
            for cycle in range(2):
                row = json.loads((folder/str(cycle)/f"{case}{arm}.json").read_text())
                require(row["protected"] and row["deferred"] == (case == 2), "safety or condition")
                require(len(row["outputs"]) == case and row["cleaned"] == (case if arm=="B" else 0),
                        "incorrect output count")
                group.update(score(row))
                group.update(batch=row["batch_seconds"], removed=row["cleaned"])
            print(case, arm, *(round(group[k],4) for k in
                  ("extra","early","attempts","removed","batch","tokens","uncached","seconds")))
    return totals


if __name__ == "__main__":
    evaluate(Path(sys.argv[1]) if len(sys.argv)>1 else Path(__file__).parent/"scratch/results")
