"""Compare wall time of identical local checks, one or two subprocesses at once."""
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time

TESTS = Path(__file__).resolve().parents[2] / "plugins/pyramid-task/tests"
MODULES = ("test_parallel", "test_audit_diagnosis")


def check(module):
    with tempfile.TemporaryDirectory() as tmp:
        started = time.monotonic()
        proc = subprocess.run([sys.executable, "-B", "-m", "unittest", "-v", module], cwd=TESTS,
                              capture_output=True, text=True, timeout=90, check=True,
                              env=dict(os.environ, TMPDIR=tmp, PYRAMID_USAGE="off", PYTHONDONTWRITEBYTECODE="1"))
        finished = time.monotonic()
        names = re.findall(r"^(test_\w+) .*? \.\.\. ok$", proc.stderr, re.M)
        count = int(re.search(r"Ran (\d+) tests", proc.stderr)[1])
        if not names or count != len(names):
            raise ValueError("Check outcomes incomplete")
        return names, started, finished


if __name__ == "__main__":
    reference = None
    for pair in range(6):
        for slots in ((1, 2) if pair % 2 == 0 else (2, 1)):
            start = time.monotonic()
            with ThreadPoolExecutor(max_workers=slots) as pool:
                results = list(pool.map(check, MODULES))
            elapsed = time.monotonic() - start
            names = [r[0] for r in results]
            if reference is not None and reference != names:
                raise ValueError("Different tests executed")
            reference = names
            overlap = max(0, min(r[2] for r in results) - max(r[1] for r in results))
            print(json.dumps(dict(pair=pair+1, slots=slots, seconds=round(elapsed, 4),
                                  overlap=round(overlap, 4), passed=list(map(len,names)))), flush=True)
