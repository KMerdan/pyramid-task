"""Delivery of a SQLite reporting layer for the existing offline recovery CLI."""
from collections import Counter, defaultdict
import csv
import json
from pathlib import Path
import random
import sqlite3
import sys

BASE = Path(__file__).resolve().parents[1]/'pipeline'
SOURCES = {
    'jobs':'id INTEGER PRIMARY KEY,stopped,accepted,connected,cached,expired,duplicate (flags are 0/1)',
    'receipts':'seq INTEGER PRIMARY KEY,job INTEGER,stamp INTEGER,payload TEXT NOT NULL',
    'route':'id,action (one per job: send, wait, restore, poll or stop)',
    'latest':'id,payload (one per job; NULL if none)',
}
# Topological order doubles as stable scheduling priority.
TASKS = {
 'dispatch':('id,action,reason','jobs route',
   'One row per job. Keep action. reason NULL except for wait: offline if disconnected, otherwise duplicate.'),
 'volume':('id,n,first_ts,last_ts','receipts',
   'For each job with receipts return job ID, count and min/max stamp.'),
 'arrival':('id,seq,stamp,prev_ts','receipts',
   'All receipts with job ID, seq, stamp and immediately previous stamp within job by ascending seq, NULL on first.'),
 'retries':('id,payload,copies','receipts',
   'Only repeated payloads within the same job. Return job ID, exact payload and count, one row per repeated pair.'),
 'waits':('id,reason,accepted','dispatch jobs',
   'Only jobs waiting. Return their ID, reason and accepted flag.'),
 'coverage':('id,n,span','jobs volume',
   'All job IDs with receipt count and last minus first stamp. Zero count and zero span when absent.'),
 'disorder':('id,late,largest','arrival',
   'One row per job with receipts. Count strictly decreasing adjacent timestamps and largest positive decrease, zeros if none.'),
 'excess':('id,extra','retries',
   'Only jobs with repeated payloads. Sum redundant copies (all beyond the first per payload) per job.'),
 'wait_totals':('reason,n,accepted_n','waits',
   'One row per present reason. Count waiting jobs and those accepted.'),
 'traffic':('action,n,unseen,longest','dispatch coverage',
   'One row per present action. Count jobs and jobs with no receipts, plus maximum span.'),
 'anomalies':('id,late,extra,largest','disorder excess',
   'Only jobs with late or redundant receipts. Include both categories. Zero-fill missing extra.'),
 'details':('id,action,payload,n','dispatch coverage latest',
   'One row per job. Keep latest payload verbatim, including NULL; include action and receipt count.'),
 'risks':('id,action,score','details anomalies',
   'One row per job. Integer score is 5 per late arrival + 2 per redundant copy + 3 if action is wait + 1 if no receipts.'),
 'worklist':('id,action,score,position','risks',
   'For each action keep at most three positive-score jobs. Position within action starts at 1, score descending then ID ascending.'),
 'dashboard':('action,n,unseen,longest,waiting_accepted,priority_count','traffic wait_totals worklist',
   'One row per traffic action preserving its three metrics. Add total accepted waiting jobs (sum over reasons) only on wait row, else 0. Count worklist rows for that action. Fill absent counts with zero.'),
 'escalations':('id,action,position,score,payload,action_total','worklist details dashboard',
   'All worklist rows with score >= 3. Include position, score, latest payload and total jobs in the action (dashboard n).'),
}


def packet(name):
    cols, source, requirement = TASKS[name]
    tables = [t+'('+ (SOURCES[t] if t in SOURCES else TASKS[t][0])+')' for t in source.split()]
    return f'{name}({cols}). {requirement} Only read these SQLite relations: '+ '; '.join(tables)


def sample(seed, count):
    rng = random.Random(seed)
    jobs, receipts = [], []
    for i in range(count):
        jid = i*3+7
        flags = [(i>>k)&1 for k in range(6)] if i<64 else [rng.randrange(2) for _ in range(6)]
        jobs.append((jid,*flags))
        for _ in range(rng.randrange(10)):
            receipts.append((jid,rng.randrange(6),rng.choice(['a','A','重試','', 'x,"y"\nz',str(jid)])))
    rng.shuffle(receipts)
    return jobs,[(i+1,*r) for i,r in enumerate(receipts)]


def oracle(jobs,receipts):
    out = {k:[] for k in TASKS}
    logs = defaultdict(list)
    waits, traffic, scores = defaultdict(list),defaultdict(list),defaultdict(list)
    for s,j,t,p in receipts:
        logs[j].append((s,t,p))
    for j,stop,accepted,online,cache,expired,dup in jobs:
        action = ('stop' if stop else 'restore' if accepted and cache and not expired else
                  'poll' if accepted and online else 'send' if online and not accepted and not dup else 'wait')
        reason = ('offline' if not online else 'duplicate') if action=='wait' else None
        out['dispatch'].append((j,action,reason))
        if reason:
            out['waits'].append((j,reason,accepted))
            waits[reason].append(accepted)
        events = sorted(logs[j])
        times = [t for _,t,_ in events]
        n = len(times)
        span = max(times)-min(times) if times else 0
        out['coverage'].append((j,n,span))
        traffic[action].append((n,span))
        payload = max(events,key=lambda e:(e[1],e[0]))[2] if events else None
        out['details'].append((j,action,payload,n))
        extra = late = 0
        if n:
            out['volume'].append((j,n,min(times),max(times)))
            for i,(s,t,p) in enumerate(events):
                out['arrival'].append((j,s,t,times[i-1] if i else None))
            for p,num in Counter(p for s,t,p in events).items():
                if num>1:
                    out['retries'].append((j,p,num))
                    extra += num-1
            drops = [a-b for a,b in zip(times,times[1:]) if a>b]
            late = len(drops)
            largest = max(drops,default=0)
            out['disorder'].append((j,late,largest))
            if extra:
                out['excess'].append((j,extra))
            if extra or late:
                out['anomalies'].append((j,late,extra,largest))
        score = 5*late+2*extra+3*(action=='wait')+(n==0)
        out['risks'].append((j,action,score))
        if score:
            scores[action].append((-score,j,payload))
    for reason,flags in waits.items():
        out['wait_totals'].append((reason,len(flags),sum(flags)))
    for action,items in traffic.items():
        stats = (action,len(items),sum(n==0 for n,s in items),max(s for n,s in items))
        out['traffic'].append(stats)
        top = sorted(scores[action])[:3]
        out['dashboard'].append((*stats,sum(map(sum,waits.values())) if action=='wait' else 0,len(top)))
        for pos,(neg,j,payload) in enumerate(top,1):
            out['worklist'].append((j,action,-neg,pos))
            if -neg>=3:
                out['escalations'].append((j,action,pos,-neg,payload,len(items)))
    return out


def install(db, name, sql):
    cols = TASKS[name][0]
    text = sql.strip().rstrip(';')
    if len(text)>4000 or not text.lower().startswith(('select','with')):
        raise ValueError('Submit one SELECT or WITH statement only')
    db.execute(f'CREATE TEMP VIEW "{name}" ({cols}) AS '+text)


def base(db):
    for name,file in [('route','route'),('latest','receipt')]:
        db.execute(f'CREATE TEMP VIEW {name} AS '+(BASE/(file+'.sql')).read_text())


def verify(solution, target, seed, size):
    db = sqlite3.connect(':memory:')
    try:
        jobs,logs = sample(seed,size)
        db.executescript('CREATE TABLE jobs(id INTEGER PRIMARY KEY,stopped,accepted,connected,cached,expired,duplicate);'
                         'CREATE TABLE receipts(seq INTEGER PRIMARY KEY,job INTEGER,stamp INTEGER,payload TEXT);'
                         'CREATE INDEX idx ON receipts(job,stamp DESC,seq DESC);')
        db.executemany('INSERT INTO jobs VALUES (?,?,?,?,?,?,?)',jobs)
        db.executemany('INSERT INTO receipts VALUES (?,?,?,?)',logs)
        base(db)
        needed = set()
        def visit(n):
            if n in TASKS and n not in needed:
                needed.add(n)
                for dep in TASKS[n][1].split():
                    visit(dep)
        visit(target)
        for n in TASKS:
            if n in needed:
                install(db,n,solution[n])
        db.execute('PRAGMA query_only=ON')
        db.execute('PRAGMA trusted_schema=OFF')
        def permit(op,table,column,schema,caller):
            # SQLite may attribute an implicit table scan in an upstream view
            # to its consumer. Only named column reads indicate a direct reference.
            if op==sqlite3.SQLITE_READ and column and caller in TASKS and table not in TASKS[caller][1].split():
                return sqlite3.SQLITE_DENY
            return sqlite3.SQLITE_OK
        db.set_authorizer(permit)
        ticks = iter(range(30000))
        db.set_progress_handler(lambda: next(ticks,None) is None,1000)
        got = db.execute('SELECT * FROM '+target).fetchmany(10000)
        expected = oracle(jobs,logs)[target]
        if Counter(got)!=Counter(expected):
            diff = list((Counter(expected)-Counter(got)).items())[:1]
            extra = list((Counter(got)-Counter(expected)).items())[:1]
            raise ValueError(f'expected {len(expected)} rows, got {len(got)}; one missing {diff}, extra {extra}')
    finally:
        db.close()


def export(database, solution, name):
    db = sqlite3.connect(Path(database).resolve().as_uri()+'?mode=ro',uri=True)
    try:
        base(db)
        for key in TASKS:
            install(db,key,solution[key])
        db.execute('PRAGMA query_only=ON')
        db.execute('PRAGMA trusted_schema=OFF')
        writer = csv.writer(sys.stdout)
        writer.writerow(TASKS[name][0].split(','))
        writer.writerows(db.execute('SELECT * FROM '+name+' ORDER BY 1,2'))
    finally:
        db.close()


if __name__=='__main__':
    data = json.loads(Path(sys.argv[2]).read_text())
    export(sys.argv[1],data.get("sql",data),sys.argv[3] if sys.argv[3] in TASKS else 'dashboard')
