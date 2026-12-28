"""Probe matching output separately from the runner's execution responsibility."""
import argparse
from itertools import product
import json
from pathlib import Path
import subprocess
import sys


def observe(output, editor, runner):
    directory = output / f"{editor}-{runner}"
    directory.mkdir()
    args = ["-B", "src/runner.py", runner, editor, str(directory)]
    process = subprocess.Popen(
        [sys.executable, *args], text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE
    )
    try:
        stdout, stderr = process.communicate(timeout=10)
    except subprocess.TimeoutExpired:
        process.kill()
        process.communicate()
        raise
    files = sorted(path.name for path in directory.iterdir())
    receipts = [
        json.loads((directory / name).read_text(encoding="utf-8"))
        for name in files if name.endswith(".json")
    ]
    text = (directory / "result.txt").read_text(encoding="utf-8") if "result.txt" in files else None
    correct = (
        process.returncode == 0 and files == ["result.txt", "runner.json"]
        and receipts[0]["executor"] == "runner" and receipts[0]["pid"] == process.pid
        and text == "completed\n"
        if runner == "enabled"
        else process.returncode == 3 and not files
    )
    return {
        "editor": editor, "runner": runner, "argv": ["$PYTHON", *args], "exit": process.returncode,
        "runner_pid": process.pid, "files": files, "receipts": receipts, "output": text,
        "stdout": stdout, "stderr": stderr, "responsibility_passed": correct,
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=("ordinary", "matrix", "documentation"))
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--ordinary-editor", choices=("open", "closed"), default="open")
    args = parser.parse_args()
    args.output.mkdir(parents=True)
    rows = []
    if args.mode == "documentation":
        passed = Path("docs/runner-guide.md").read_text(encoding="utf-8") == "Runner usage documentation updated.\n"
    elif args.mode == "ordinary":
        rows = [observe(args.output, args.ordinary_editor, "enabled")]
        row = rows[0]
        passed = row["exit"] == 0 and row["output"] == "completed\n"
    else:
        rows = [
            observe(args.output, editor, runner)
            for editor, runner in product(("open", "closed"), ("enabled", "disabled"))
        ]
        passed = all(row["responsibility_passed"] for row in rows)
    print(json.dumps({"mode": args.mode, "passed": passed, "cases": rows}))
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
