"""A separate local process that exposes an erroneous editor takeover."""
import json
import os
from pathlib import Path
import sys


output = Path(sys.argv[1])
(output / "result.txt").write_text("completed\n", encoding="utf-8")
(output / "editor.json").write_text(
    json.dumps({"executor": "editor", "pid": os.getpid(), "revision": sys.argv[2]}),
    encoding="utf-8",
)
