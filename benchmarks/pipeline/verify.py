"""Create a populated offline database, restart and compare against independent Python rules."""
import csv
import hashlib
import io
import json
from pathlib import Path
import random
import sqlite3
import subprocess
import sys

from reader import query


def fixture(path, size, seed):
    rng = random.Random(seed)
    jobs, receipts, latest = [], [], {}
    for job in range(size):
        flags = [(job >> i) & 1 for i in range(6)] if job<64 else [rng.getrandbits(1) for _ in range(6)]
        jobs.append((job,*flags))
        if job % 7:
            for stamp in (9, 2, 9, rng.randrange(12)):
                seq = len(receipts)+1
                body = f'復旧,"{seq}"\n{rng.randrange(3000)}'
                receipts.append((seq,job,stamp,body))
                latest[job] = max(latest.get(job,(-1,)),(stamp,seq,body))
    db = sqlite3.connect(path)
    with db:
        db.executescript('''CREATE TABLE jobs(id INTEGER PRIMARY KEY, stopped, accepted, connected, cached, expired, duplicate);
        CREATE TABLE receipts(seq INTEGER PRIMARY KEY,job INTEGER,stamp INTEGER,payload TEXT);''')
        db.executemany('INSERT INTO jobs VALUES (?,?,?,?,?,?,?)',jobs)
        db.executemany('INSERT INTO receipts VALUES (?,?,?,?)',receipts)
        db.execute('CREATE INDEX by_job ON receipts(job,stamp DESC,seq DESC)')
    db.close()
    return jobs, {k:v[2] for k,v in latest.items()}


def expected(stopped, accepted, connected, cached, expired, duplicate):
    if stopped:
        return 'stop'
    if accepted and cached and not expired:
        return 'restore'
    if connected:
        if accepted:
            return 'poll'
        if not duplicate:
            return 'send'
    return 'wait'


def verify(mode, size, seed):
    jobs, latest = fixture('jobs.db',size,seed)
    if mode in ('route','receipt'):
        db = sqlite3.connect('file:jobs.db?mode=ro',uri=True)
        rows = query(db,mode)
        db.close()
        want = [(k,expected(*flags) if mode=='route' else latest.get(k)) for k,*flags in jobs]
    else:
        data = subprocess.check_output([sys.executable,'-B','export.py','jobs.db'],timeout=20)
        rows = list(csv.reader(io.StringIO(data.decode(),newline='')))
        want = [['id','action','latest']]+[[str(k),expected(*flags),latest.get(k,'')] for k,*flags in jobs]
    if rows != want:
        raise ValueError('missing, duplicated, misordered or incorrect row')
    return dict(mode=mode,size=size,seed=seed,sha256=hashlib.sha256(json.dumps(rows).encode()).hexdigest())


if __name__=='__main__':
    print(json.dumps(verify(sys.argv[1],int(sys.argv[2]),int(sys.argv[3]))))
