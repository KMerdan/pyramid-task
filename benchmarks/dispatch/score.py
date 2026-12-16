"""Offline replay of deliveries, thread counts and scheduling constraints."""
from collections import Counter
import json
from pathlib import Path
import sys

from run import SLOTS, TASKS, final_test, verify


def require(ok, why):
    if not ok:
        raise ValueError(why)


def audit(record):
    arm = record['arm']
    n = SLOTS[arm]
    require(record['children']==n-1 and record['distinct_owners']==n and
            record['matches_threads'], 'host/worker mismatch')
    require(not record['error'] and set(record['sql'])==set(TASKS),'incomplete')
    passed, active = {}, {}
    counts, rejects = Counter(), Counter()
    previous = peak = busy = 0
    start = record['events'][0][0]
    last = None
    for t,kind,slot,name,*rest in record['events']:
        require(t>=previous and 0<=slot<n,'invalid timeline')
        previous = t
        if kind=='assign':
            if arm in 'BC' and last!='assign':
                require(not active,'batch overlap')
            ready = [k for k,(_,sources,_) in TASKS.items()
                     if k not in passed and k not in [a for a,_ in active.values()]
                     and all(d in passed for d in sources.split() if d in TASKS)]
            require(slot not in active and ready and ready[0]==name,'invalid dispatch')
            active[slot] = name,t
            peak = max(peak,len(active))
        else:
            current,since = active[slot]
            require(current==name,'wrong slot')
            if kind=='reject':
                rejects[name]+=1
                require(rejects[name]<4,'too many retries')
            else:
                require(kind=='pass','unexpected event')
                del active[slot]
                counts[slot]+=1
                busy+=t-since
                passed[name] = record['sql'][name]
                for seed,size in [(19,90),(52,37)]:
                    verify(passed,name,seed,size)
        last = kind
    require(len(counts)==n and passed==record['sql'] and not active,'missing work')
    final_test(passed)
    duration = previous-start
    total = record['seconds']
    require(previous<=record['cli_end']<=total,'invalid finish')
    threads = record["thread_usage"]
    require(len(threads)==n and all(threads),"missing token records")
    for key in ("input_tokens","output_tokens","cached_input_tokens"):
        require(threads[0][key]==record["usage"][key],"root usage mismatch")
    tokens = sum(u["input_tokens"]+u["output_tokens"] for u in threads)
    cached = sum(u["cached_input_tokens"] for u in threads)
    require(tokens==sum(u["total_tokens"] for u in threads),"token mismatch")
    return dict(tokens=tokens,net=tokens-cached,arm=arm,seconds=total,start=start,work=round(duration,4),
                tail=round(total-previous,4),peak=peak,avg=round(busy/duration,2),
                split=[counts[i] for i in range(n)],first=len(passed)-len(rejects),
                retries=sum(rejects.values()))


if __name__=='__main__':
    for directory in sys.argv[1:] or ['results/one','results/two']:
        for path in sorted(Path(directory).glob('?.json')):
            record = json.loads(path.read_text())
            print(path, audit(record))
