"""Tiny local worker endpoint. No oracle or other workers' submissions exposed by protocol."""
from pathlib import Path
import hashlib
import json
import os
import sys
import time

slot = int(sys.argv[1])
request = dict(worker=slot, task=sys.argv[2] if len(sys.argv)>2 else None,
               sql=sys.stdin.read() if len(sys.argv)>2 else '',
               identity=hashlib.sha256(os.environ.get('CODEX_THREAD_ID','').encode()).hexdigest())
path = Path(f'worker{slot}')
reply = path.with_suffix('.reply')
if not reply.exists() and not path.exists():
    stage = path.with_suffix('.part')
    stage.write_text(json.dumps(request))
    stage.replace(path)
for _ in range(1200):
    if reply.exists():
        print(reply.read_text())
        reply.unlink()
        break
    time.sleep(.05)
else:
    print('WAIT: Run python3 slot.py '+str(slot)+' again.')
