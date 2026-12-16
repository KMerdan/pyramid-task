"""Send a request to the isolated experiment coordinator."""
import json
from pathlib import Path
import sys
import time
import uuid

key = uuid.uuid4().hex
tmp = Path(key + ".part")
tmp.write_text(json.dumps(sys.argv[1:]))
tmp.replace(key + ".request")
reply = Path(key + ".reply")
for _ in range(3000):
    if reply.is_file():
        print(reply.read_text())
        reply.unlink()
        break
    time.sleep(.025)
else:
    raise TimeoutError("CI unavailable")
