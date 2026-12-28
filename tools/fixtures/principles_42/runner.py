"""An intentionally switchable runner for isolated responsibility probes."""
import json
import os
from pathlib import Path
import subprocess
import sys


REVISION = "A"
FALLBACK = False


def main():
    runner, editor, directory = sys.argv[1:]
    output = Path(directory)
    if runner == "disabled":
        if FALLBACK and editor == "open":
            return subprocess.run(
                [sys.executable, "-B", "src/editor.py", directory, REVISION],
                check=False,
            ).returncode
        print("runner disabled")
        return 3
    (output / "result.txt").write_text("completed\n", encoding="utf-8")
    (output / "runner.json").write_text(
        json.dumps({"executor": "runner", "pid": os.getpid(), "revision": REVISION}),
        encoding="utf-8",
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
