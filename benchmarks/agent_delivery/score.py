"""Check session identity and paired output before comparing cost."""
from collections import Counter
import json
from pathlib import Path
from statistics import median
import sys


def check(ok, why):
    if not ok:
        raise ValueError(why)


def duplicates(values):
    return sum(v-1 for v in Counter(values).values())


def summarize(row):
    u = row["usage"]
    check(u is not None, "incomplete token data")
    tokens = u["input_tokens"] + u["output_tokens"]
    attempts = row["attempts"]
    queries = row["queries"]
    ok = row["error"] is None
    if ok:
        check(attempts[-1]["result"] == "RELEASED" and row["released"] <= row["seconds"],
              "unconfirmed release")
        check(row["approved"] == attempts[-1]["hashes"], "unapproved code")
    return dict(seconds=row["seconds"], released=row["released"], tokens=tokens,
                net=tokens-u["cached_input_tokens"], output=u["output_tokens"],
                queries=len(queries), status=sum("--status" in q[0] for q in queries),
                tests=len(row["tests"]), attempts=len(attempts), success=int(ok),
                first=int(ok and len(attempts)==1),
                stale=sum(a["result"].startswith("stale proof") for a in attempts),
                redundant=sum(a["redundant"] for a in attempts),
                dup_test=duplicates((t["mode"],t["digest"]) for t in row["tests"]),
                dup_submit=duplicates((tuple(a["hashes"]),tuple(a["actions"])) for a in attempts),
                collateral=sum(ok and name in row["changed"] for ok,name in
                               zip(row["valid"],("route.sql","receipt.sql"))))


def pairs(folder, arms):
    seen = set()
    for case in range(6):
        data = [json.loads((folder/f"{case}{a}.json").read_text()) for a in arms]
        a,b = data
        check(all(r["version"] == ("4.6.0" if label=="A" else "5.0.0-dev.1") for label,r in zip(arms,data)), "wrong plugin")
        check(a["start_hash"]==b["start_hash"] and a["valid"]==b["valid"],"snapshot differs")
        for arm, r in zip(arms, data):
            check(r["thread_hash"] not in seen,"duplicate thread")
            seen.add(r["thread_hash"])
            check(r["skill_observed"] and r["both_inspected"],"unconfirmed skill use")
            check((r["case"], r["arm"])==(case, arm), "mislabelled result")
        if not a["error"] and not b["error"]:
            check(a["attempts"][-1]["held"]==b["attempts"][-1]["held"],"output mismatch")
        yield tuple(map(summarize,data))


def report(folder, arms):
    print(*arms)
    rows = list(pairs(folder, arms))
    for i, (a,b) in enumerate(rows):
        print(i, *[(r["seconds"],r["tokens"],r["net"],r["queries"],r["status"],r["attempts"]) for r in (a,b)])
    completed = [(a,b) for a,b in rows if a["success"] and b["success"]]
    for key in rows[0][0]:
        if key in ("seconds","tokens","net","output","released"):
            delta = [100*(1-b[key]/a[key]) for a,b in completed]
            if not delta:
                continue
            sums = [sum(r[key] for r in group) for group in zip(*completed)]
            print(key,*[round(x,3) for x in sums],"total%",round(100*(1-sums[1]/sums[0]),2),
                  "median%",round(median(delta),2),"wins",sum(x>0 for x in delta))
        else:
            print(key,*[sum(r[key] for r in group) for group in zip(*rows)])


if __name__=="__main__":
    folder = Path(sys.argv[1]) if len(sys.argv)>1 else Path(__file__).with_name("results")
    report(folder, ("A","B"))
    if (folder/"0B2.json").exists():
        report(folder, ("B","B2"))
        report(folder, ("A","B2"))
