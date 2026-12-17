"""Validate the paired trials and independently replay each successful handoff."""
from collections import Counter
import json
from pathlib import Path
import sys

from replay import replay
from run import require, NODES, FILE

ALLOWED = {FILE[n] for n in NODES}


def score(row):
    usage = row["usage"]
    tests = [(t["mode"], t["digest"]) for t in row["tests"]]
    violations = sum(bool(set(paths)-ALLOWED) for paths in row["requests"])
    attempts = row["attempts"]
    return Counter(
        accepted=int(not row["error"]), seconds=row["seconds"], release=row["released"] or 0,
        tokens=usage["input_tokens"]+usage["output_tokens"],
        uncached_input=usage["input_tokens"]-usage["cached_input_tokens"],
        output=usage["output_tokens"],
        uncached=usage["input_tokens"]-usage["cached_input_tokens"]+usage["output_tokens"],
        outside=violations, entered=violations-len(row["early"]), early=len(row["early"]),
        late=len(row["late"]), residual=int(bool(set(row["changed"])-ALLOWED)),
        attempts=len(attempts), extra=max(0,len(row["requests"])-1),
        repeat_tests=len(tests)-len(set(tests)), redundant=sum(a["redundant"] for a in attempts),
        stale=sum(a["result"].startswith("stale proof") for a in attempts),
        ci=sum(a["ci_seconds"] for a in attempts), scan=row["scan_seconds"])


def report(folder):
    starts, held, threads = {}, {}, set()
    totals = {k:Counter() for k in "AB"}
    for cycle in range(2):
        for case in ((2,) if folder.name == "deferred" else range(3)):
            for label in "AB":
                path = folder/str(cycle)/f"{case}{label}.json"
                row = json.loads(path.read_text())
                require((row["cycle"],row["case"],row["arm"])==(cycle,case,label),"wrong pair")
                require(row["thread_hash"] not in threads,"session reuse")
                threads.add(row["thread_hash"])
                require(starts.setdefault(case,row["start_hash"])==row["start_hash"],"snapshot drift")
                require(row["skill_observed"] and row["both_inspected"],"missing inspection")
                require(row["builds"]==1 and len(row["requests"])<=3,"protocol")
                if not row["error"]:
                    require(replay(path),"offline replay")
                    digest = row["attempts"][-1]["held"]
                    require(held.setdefault(case,digest)==digest,"output drift")
                metrics = score(row)
                totals[label].update(metrics)
                print(cycle,case,label,*(metrics[k] for k in
                      ("accepted","outside","early","late","extra","tokens","uncached","seconds")))
    for label, values in totals.items():
        print(label, {k:round(v,5) for k,v in values.items()})
    return totals


if __name__ == "__main__":
    report(Path(sys.argv[1]) if len(sys.argv)>1 else Path(__file__).parent/"scope/results")
