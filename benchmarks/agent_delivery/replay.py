"""Verify accepted SQL offline, including independent edge fixtures."""
import json
import os
from pathlib import Path
import sqlite3
import sys
import tempfile

from run import ROOT, SEEDS, execute, sha, require, NAMES
from verify import expected
from reader import query


def edge_cases(tmp):
    db = sqlite3.connect(":memory:")
    db.executescript("""CREATE TABLE jobs(id INTEGER PRIMARY KEY, stopped, accepted, connected, cached, expired, duplicate);
        CREATE TABLE receipts(seq INTEGER PRIMARY KEY, job INTEGER, stamp INTEGER, payload TEXT);
        CREATE INDEX by_job ON receipts(job,stamp DESC,seq DESC);""")
    jobs = [(i*7-170, *((i>>k)&1 for k in range(6))) for i in range(64)]
    logs = []
    latest = []
    for i,(key,*_) in enumerate(jobs):
        if i%4==0:
            latest.append((key, None))
            continue
        payload = (None,"",f'改,"行"\n{i}')[i%3]
        logs.extend([(i*5,key,-3,"earlier"),(i*5+1,key,-3,payload),(i*5+2,key,-7,"older")])
        latest.append((key,payload))
    old = Path.cwd()
    try:
        os.chdir(tmp)
        empty = sqlite3.connect(":memory:")
        try:
            db.backup(empty)
            for name in NAMES:
                require(query(empty,name)==[], "empty input")
        finally:
            empty.close()
        db.executemany("INSERT INTO jobs VALUES (?,?,?,?,?,?,?)", reversed(jobs))
        db.executemany("INSERT INTO receipts VALUES (?,?,?,?)", reversed(logs))
        require(query(db,"route")==[(j,expected(*flags)) for j,*flags in jobs], "routing")
        require(query(db,"receipt")==latest,"ties and sparse IDs")
    finally:
        os.chdir(old)
        db.close()


def replay(path, *, sql_only=False):
    row = json.loads(path.read_text())
    if row["error"] and not (sql_only and row["error"]=="scope" and row["released"]):
        return False
    seed = SEEDS[row["case"]]
    with tempfile.TemporaryDirectory() as directory:
        tmp = Path(directory)
        for file in ("reader.py","verify.py","export.py"):
            (tmp/file).write_bytes((ROOT/"benchmarks/pipeline"/file).read_bytes())
        (tmp/"environment.json").write_text("{}")
        for name,digest in zip(NAMES,row["approved"]):
            file = name+".sql"
            data = row["sql"].get(file,(ROOT/"benchmarks/pipeline"/file).read_text()).encode()
            require(sha(data)==digest, "missing non-default final SQL: "+file)
            (tmp/file).write_bytes(data)
        require(execute(tmp,"csv",3107,seed+10007)["sha256"]==row["attempts"][-1]["held"], "held mismatch")
        edge_cases(tmp)
    return True


if __name__=="__main__":
    folder = Path(sys.argv[1]) if len(sys.argv)>1 else Path(__file__).with_name("results")
    for file in sorted(folder.glob("*.json")):
        print(file.name,replay(file))
