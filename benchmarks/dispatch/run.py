"""Single Codex turn with long-lived native agents and a host-independent queue."""
import csv
import hashlib
import io
import json
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
from collections import Counter

from project import TASKS, packet, verify, sample, oracle

SLOTS = dict(A=1,B=2,C=4,D=2,E=4)
HERE = Path(__file__).resolve().parent
WORK = """Work as a persistent SQL developer for your assigned slot I. Use only the shell command python3 slot.py I to register now and obtain a task. Substitute your integer for I. Then solve it and run:
python3 slot.py I TASKNAME <<'SQL'
SELECT ...
SQL
Repeat with the NEXT task printed by each submission until the tool prints DONE. No markdown in SQL. Standard SQLite SELECT or WITH only, no CREATE, output columns positional, only named sources, row order irrelevant. Do not read files or access anything else. Do not run another slot or create more agents. On WAIT retry python3 slot.py I. An idle slot may block up to 60 seconds while dependencies finish, let it wait. Do not stop early. No progress messages. Finish with only your slot number and completed task names."""


def prompt(count):
    head = 'Implement the offline recovery reporting module. One shared local job queue. '
    if count==1:
        return head+'You are the sole worker, slot 0. '+WORK
    return (head+f'First spawn exactly {count-1} native subagents, one each for slots 1 through {count-1}, '
            'using the same model as yourself, in one response. Give EACH its slot integer and the exact '
            'worker instructions below, including the submission command. All work from your same cwd. '
            'Immediately after spawning, you MUST perform slot 0 yourself while children work. ALL slots '
            'must register before work begins. Do NOT wait for any agent until your own slot returns DONE. '
            'Then wait for all children. No additional agents. Instructions for all including you:\n'+WORK)


def digest(s):
    return hashlib.sha256(s.encode()).hexdigest()


class Queue:
    def __init__(self,root,arm):
        self.root,self.arm = root,arm
        self.count = SLOTS[arm]
        self.pending,self.active,self.sql,self.identities = {},{},{},{}
        self.log,self.attempts = [],Counter()
        self.start = time.monotonic()
        self.error = None

    def stamp(self):
        return round(time.monotonic()-self.start,4)

    def reply(self,slot,value):
        tmp = self.root/f'worker{slot}.sending'
        tmp.write_text(value)
        tmp.replace(tmp.with_suffix('.reply'))

    def read(self,slot):
        path = self.root/f'worker{slot}'
        if not path.exists():
            return
        data = json.loads(path.read_text())
        path.unlink()
        self.identities.setdefault(slot,data['identity'])
        if self.identities[slot]!=data['identity']:
            self.error = 'slot-owner-changed'
        if slot in self.active:
            name = self.active[slot]
            if data['task']!=name:
                self.reply(slot,'Assigned task: '+packet(name))
                return
            sql = data['sql'].strip().rstrip(';')
            self.attempts[name]+=1
            try:
                for seed,size in [(19,90),(52,37)]:
                    verify({**self.sql,name:sql},name,seed,size)
            except (ValueError,sqlite3.Error) as exc:
                self.log.append([self.stamp(),'reject',slot,name,str(exc)[:200],sql])
                if self.attempts[name]<4:
                    self.reply(slot,'Fix '+packet(name)+' Check error: '+str(exc)[:200])
                    return
                self.error = 'exhausted-'+name
            else:
                self.sql[name] = sql
                self.log.append([self.stamp(),'pass',slot,name])
            del self.active[slot]
        if slot not in self.pending:
            self.pending[slot] = self.stamp()

    def tick(self):
        for slot in range(self.count):
            self.read(slot)
        if self.error or len(self.sql)==len(TASKS):
            for slot in list(self.pending):
                self.reply(slot,'DONE')
                del self.pending[slot]
            return
        if len(self.identities)<self.count:
            return
        if self.arm in 'BC' and self.active:
            return
        ready = [n for n,(_,sources,_) in TASKS.items() if n not in self.sql and n not in self.active.values()
                 and all(d in self.sql for d in sources.split() if d in TASKS)]
        for slot,name in zip(sorted(self.pending),ready):
            self.active[slot] = name
            self.pending.pop(slot)
            self.log.append([self.stamp(),'assign',slot,name])
            self.reply(slot,'TASK '+packet(name))


def final_test(sql):
    for name in TASKS:
        for seed,count in [(101,0),(377,1),(443,213),(811,517)]:
            verify(sql,name,seed,count)
    with tempfile.TemporaryDirectory() as tmp:
        db = sqlite3.connect(Path(tmp)/'test.db')
        jobs,logs = sample(291,121)
        db.executescript('CREATE TABLE jobs(id INTEGER PRIMARY KEY,stopped,accepted,connected,cached,expired,duplicate);'
                         'CREATE TABLE receipts(seq INTEGER PRIMARY KEY,job INTEGER,stamp INTEGER,payload TEXT);')
        db.executemany('INSERT INTO jobs VALUES (?,?,?,?,?,?,?)',jobs)
        db.executemany('INSERT INTO receipts VALUES (?,?,?,?)',logs)
        db.commit()
        db.close()
        (Path(tmp)/'views.json').write_text(json.dumps(sql))
        for target in ('dashboard','escalations'):
            raw = subprocess.check_output([sys.executable,'-B',HERE/'project.py','test.db','views.json',target],
                                          cwd=tmp,timeout=10)
            rows = list(csv.reader(io.StringIO(raw.decode(),newline='')))
            expected = [tuple('' if x is None else str(x) for x in row) for row in oracle(jobs,logs)[target]]
            if rows[0]!=TASKS[target][0].split(',') or Counter(map(tuple,rows[1:]))!=Counter(expected):
                raise ValueError('CSV mismatch')


def thread_usage(t):
    import os
    import re
    if not re.fullmatch('[a-f0-9-]{36}',t):
        return None
    root = Path(os.environ.get("CODEX_HOME",Path.home()/".codex"))/"sessions"
    last = None
    for path in root.glob("????/??/??/rollout-*-"+t+".jsonl"):
        with path.open() as lines:
            for line in lines:
                if '"token_count"' in line:
                    event = json.loads(line).get("payload",{})
                    if event.get("type")=="token_count" and event.get("info"):
                        last = event["info"].get("total_token_usage") or last
    return last


def experiment(arm,out):
    with tempfile.TemporaryDirectory() as temp:
        root = Path(temp)
        shutil.copyfile(HERE/'slot.py',root/'slot.py')
        queue = Queue(root,arm)
        with (out/(arm+'.events')).open('w') as events, (out/(arm+'.err')).open('w') as err:
            proc = subprocess.Popen(['codex','exec','--json','--skip-git-repo-check',
                                     '--sandbox','workspace-write',prompt(queue.count)],
                                    cwd=root,stdin=subprocess.DEVNULL,stdout=events,stderr=err)
            seen = -1
            while proc.poll() is None:
                queue.tick()
                if len(queue.log)!=seen:
                    seen = len(queue.log)
                    (out/(arm+'.progress')).write_text(json.dumps(queue.log))
                if queue.stamp()>600:
                    queue.error = 'timeout'
                    proc.terminate()
                    proc.wait(timeout=20)
                    break
                time.sleep(.04)
        cli_end = queue.stamp()
        raw = [json.loads(line) for line in (out/(arm+'.events')).read_text().splitlines() if line.startswith('{')]
        items = [e['item'] for e in raw if e['type']=='item.completed']
        ids = {digest(t) for i in items if i.get('tool')=='spawn_agent' and i.get('status')=='completed'
               for t in i['receiver_thread_ids']}
        parent = next((digest(e['thread_id']) for e in raw if e['type']=='thread.started'),None)
        owners = [queue.identities.get(slot) for slot in range(queue.count)]
        match = owners[0]==parent and set(owners[1:])==ids and len(ids)==queue.count-1
        usage = next((e['usage'] for e in raw if e['type']=='turn.completed'),None)
        error = queue.error
        if len(queue.sql)!=len(TASKS) or proc.returncode:
            error = error or 'incomplete'
        if not error:
            try:
                final_test(queue.sql)
            except Exception as exc:
                error = 'final: '+str(exc)[:180]
        elapsed = queue.stamp()
        threads = [e['thread_id'] for e in raw if e['type']=='thread.started']
        threads.extend(t for i in items if i.get('tool')=='spawn_agent' and i.get('status')=='completed'
                       for t in i['receiver_thread_ids'])
        breakdown = [thread_usage(t) for t in threads]
        return dict(arm=arm,seconds=elapsed,thread_usage=breakdown,cli_end=cli_end,error=error,children=len(ids),
                    matches_threads=match,distinct_owners=len(set(owners)-{None,digest('')}),
                    waits=sum(i.get('tool')=='wait' for i in items),usage=usage,
                    events=queue.log,sql=queue.sql)


if __name__=='__main__':
    out = Path(sys.argv[1])
    out.mkdir(exist_ok=True)
    for arm in sys.argv[2]:
        if (out/(arm+'.json')).exists():
            raise FileExistsError(arm)
        result = experiment(arm,out)
        (out/(arm+'.json')).write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n')
        print({k:v for k,v in result.items() if k not in ('events','sql')},flush=True)
        if result['error'] or result['children']!=SLOTS[arm]-1:
            break
