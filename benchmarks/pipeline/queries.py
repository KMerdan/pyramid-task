"""Bounded read-only SQL authoring for the recovery and export fixture."""
import json
import subprocess
import tempfile
import time

REQUESTS = {
    'route': """SQLite table jobs(id INTEGER PRIMARY KEY, stopped INTEGER, accepted INTEGER, connected INTEGER,
cached INTEGER, expired INTEGER, duplicate INTEGER), flags 0/1. Return every id plus a text action, ordered
by id. Stopped always means 'stop'. If accepted, use 'restore' for fresh cache even offline, otherwise
'poll' if connected or 'wait'. If unaccepted, 'send' only online and not duplicate, else 'wait'.""",
    'receipt': """SQLite tables jobs(id INTEGER PRIMARY KEY) and receipts(seq INTEGER PRIMARY KEY, job INTEGER,
stamp INTEGER, payload TEXT). Return every job id and its latest receipt payload or SQL NULL if absent,
ordered by job id. Break stamp ties with greatest seq. Index receipts(job, stamp DESC, seq DESC).
Use an efficient indexed correlated subquery."""
}


def generate(name):
    prompt = ('Return only a JSON object with one key sql. Write one SQLite SELECT. No markdown, '
              'no tools or files. '+REQUESTS[name])
    result, usage = session(prompt)
    sql = result['sql']
    if not isinstance(sql,str) or len(sql)>3000 or not sql.strip().lower().startswith('select'):
        raise ValueError('expected one SELECT')
    usage['sql'] = sql.strip().rstrip(';')
    return usage['sql'], usage


def review(name, sql):
    result, usage = session("Independently review this SQLite query against its contract. "
        "Check all boundary conditions. No tools. Return only JSON with boolean pass and brief reason. "
        "You need only assess SQL semantics. Contract: "+REQUESTS[name]+" Candidate: "+sql)
    usage['passed'] = result.get('pass') is True
    return usage


def session(prompt):
    with tempfile.TemporaryDirectory() as tmp:
        start = time.perf_counter()
        proc = subprocess.run(['codex','exec','--ephemeral','--skip-git-repo-check','--sandbox','read-only',
                               '--json','-c','features.multi_agent=false','-c','features.shell_tool=false','-'],
                              cwd=tmp,input=prompt,text=True,capture_output=True,timeout=120,check=True)
        elapsed = time.perf_counter()-start
    events = [json.loads(line) for line in proc.stdout.splitlines() if line.startswith('{')]
    items = [e['item'] for e in events if e['type']=='item.completed']
    if any(i['type'] not in ('agent_message','reasoning') for i in items):
        raise ValueError('tool activity')
    result = json.loads(next(i['text'] for i in reversed(items) if i['type']=='agent_message'))
    return result, dict(seconds=round(elapsed,4),usage=next(e['usage'] for e in events if e['type']=='turn.completed'))


if __name__=='__main__':
    for name in REQUESTS:
        print(name,*generate(name),flush=True)
