"""Offline paired comparison. Raw Codex transcripts are not required."""
from pathlib import Path
import json
import sys
from statistics import median
from score import summarize, check
from run import sha, FILE, NODES


def metrics(row):
    out = summarize(row)
    usage = row["usage"]
    attempts = row["attempts"]
    case = row["case"]
    # A new merge resets the submission baseline even if the repair restores
    # exactly the previous approved bytes. Only unchanged retries count.
    seen = set()
    out["dup_submit"] = 0
    for attempt in attempts:
        key = (tuple(attempt["hashes"]), tuple(attempt["actions"]))
        out["dup_submit"] += int(key in seen)
        seen.add(key)
        if attempt["result"].startswith("MERGE:"):
            seen.clear()
    necessary = 2 if case==0 else 1
    out.update(uncached=usage["input_tokens"]-usage["cached_input_tokens"],
               chars=sum(q[2] for q in row["queries"]), early=row["early_submissions"],
               wait=row["wait_seconds"], excess=max(0,len(attempts)-necessary),
               adopted=int(out["status"]>0), clean=int(out["success"] and len(attempts)==necessary
                                                       and not row["early_submissions"]))
    # A synchronized v2 receipt in case 0 needs repair even though v1 was valid.
    out["collateral"] = int(case==1 and bool(row["changed"])) + int(case==2 and FILE[NODES[1]] in row["changed"])
    if row["released"] is not None:
        check([sha(row["sql"][FILE[n]].encode()) for n in NODES]==row["approved"],"final SQL drift")
        check(sum(a["result"].startswith("MERGE:") for a in attempts)==int(case==0),"merge feedback")
        check(all(a=="RUN" or ok for a,ok in zip(attempts[-1]["actions"],attempts[-1]["valid"])),"stale approval")
        if case==2:
            check(20<=row["available"]<=row["released"],"early release")
    return out


def get_pairs(folder, partial=False):
    seen, starts, held = set(), {}, {}
    for cycle in (0,1):
        for case in (0,1,2):
            files = [folder/str(cycle)/f"{case}{arm}.json" for arm in "AB"]
            if partial and not all(p.exists() for p in files):
                continue
            data = [json.loads(file.read_text()) for file in files]
            for arm,row in zip("AB",data):
                check((cycle,case,arm)==(row["cycle"],row["case"],row["arm"]), "identity")
                check(row["version"]==("4.6.0" if arm=="A" else "5.0.0-dev.1"),"version")
                check(starts.setdefault(case,row["start_hash"])==row["start_hash"],"different snapshot")
                check(row["thread_hash"] not in seen,"duplicate thread")
                seen.add(row["thread_hash"])
                if row["released"] is not None:
                    digest = row["attempts"][-1]["held"]
                    check(held.setdefault(case,digest)==digest,"different held output")
            yield cycle,case,*map(metrics,data)


def report(folder, partial=False):
    pairs = list(get_pairs(folder,partial))
    for i,c,a,b in pairs:
        print(i,c,*[(r["seconds"],r["uncached"],r["net"],r["queries"],r["status"],r["attempts"],
                      r["stale"],r["redundant"],r["wait"]) for r in (a,b)])
    completed = [(a,b) for _,_,a,b in pairs if a["success"] and b["success"]]
    if not pairs:
        return
    for k in ("seconds","released","uncached","net","output","tokens","queries","chars"):
        if completed:
            deltas = [100*(1-b[k]/a[k]) for a,b in completed]
            sums = [sum(r[k] for r in v) for v in zip(*completed)]
            print(k, *[round(x,4) for x in sums], "reduction%",round(100*(1-sums[1]/sums[0]),2),
                  "median%",round(median(deltas),2),"wins",sum(x>0 for x in deltas))
    print("All attempts including failed deliveries (resource use only)")
    for k in ("uncached","net","output","tokens","queries","chars"):
        print(k,*[sum(p[i][k] for p in pairs) for i in (2,3)])
    for k in ("success","adopted","clean","wait","attempts","excess","early","stale","redundant",
              "dup_test","dup_submit","collateral","tests"):
        print(k, *[round(sum(p[i][k] for p in pairs),4) for i in (2,3)])


if __name__=="__main__":
    report(Path(sys.argv[1]) if len(sys.argv)>1 else Path(__file__).with_name("crossover")/"results",
           "--partial" in sys.argv)
