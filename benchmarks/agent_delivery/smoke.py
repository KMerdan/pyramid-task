"""Prepare every scenario and check that a reference repair can close it."""
from pathlib import Path
import tempfile

from run import ROOT, FILE, NODES, SEEDS, prepare, restore, valid, deliver, require


def main():
    for i in range(len(SEEDS)):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            prepare(folder, i)
            job = restore(folder, i)
            current = valid(job)
            require(current == [i==1, i==0], "wrong branch validity")
            before = [(job.root/FILE[n]).read_bytes() for n in NODES]
            rejected = deliver(folder, i, before, ["REUSE","REUSE"], {})
            require(rejected.startswith("stale proof"), "stale proof not blocked")
            sql = [(ROOT/"benchmarks/pipeline"/FILE[n]).read_bytes()+b"\n" for n in NODES]
            attempt = dict(redundant=0)
            require(deliver(folder, i, sql, ["RUN","RUN"], attempt)=="RELEASED", "release failed")
            print(i, current, attempt["held"])


if __name__=="__main__":
    main()
