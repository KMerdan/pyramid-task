#!/usr/bin/env python3
"""Simulate both plugin entry paths and measure their actual Git CLI reminders."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import time

from benchmark_inventory import (MEASURE, PLUGIN, PINNED_BASELINE_REF, REPO_ROOT, TASK_ID,
                                 create, environment, export_git_ref_plugin, invoke, summarize, synthetic)


def linked(box):
    def git(*args):
        subprocess.run(["git", "-c", "user.email=fixture@example.invalid", "-c", "user.name=Fixture",
                        "-c", "commit.gpgsign=false", *args], cwd=box, capture_output=True,
                       env=environment(box, box / "index"), check=True, timeout=30)
    main, other = box / "main", box / "other"
    git("init", "-q", main)
    git("-C", main, "commit", "--allow-empty", "-qm", "initial")
    git("-C", main, "worktree", "add", "--detach", "-q", other)
    create(box, PLUGIN, other)
    args = ("--project", other, "--actor", "worker", "--node", TASK_ID)
    invoke(box, PLUGIN, "take", *args)
    invoke(box, PLUGIN, "pause", *args, "--mode", "handoff", "--reason", "break",
           "--handoff", PLUGIN / "assets/example-handoff-draft.json")
    create(box, PLUGIN, other / "unrelated-component")
    return main


def measure(box, root, plugin, host, operation, mode):
    """Resolve the command from the real manifest and skill folder. No host or account needed."""
    manifest = json.loads((plugin / f".{host}-plugin/plugin.json").read_bytes())
    skill = "inspect" if operation == "lifecycle" else "new-intent"
    folder = plugin / (manifest.get("skills") or "skills") / skill
    script = (folder / "../../scripts/pyramid.py").resolve(strict=True)
    if not (folder / "SKILL.md").is_file():
        raise ValueError("Plugin skill is missing")
    args = [operation, "--project", root]
    if operation == "new-intent":
        args += ["--preview", "--mode", "greenfield", "--plan", PLUGIN / "assets/example-plan.json",
                 "--actor", "planner", "--reason", "independent"]
    env = environment(box, box / ("absent" if mode == "unavailable" else "index"))
    env["CODEX_HOME" if host == "codex" else "CLAUDE_CONFIG_DIR"] = str(box / "home" / host)
    started = time.perf_counter()
    proc = subprocess.run([sys.executable, "-B", "-c", MEASURE, script, *args, "--json"],
                          cwd=box, env=env, capture_output=True, check=True, timeout=60)
    elapsed = round((time.perf_counter() - started) * 1000, 3)
    data, stats = json.loads(proc.stdout), json.loads(proc.stderr)
    if ((operation == "new-intent" and data["transition"] != ["create"])
            or (operation == "lifecycle" and data["current"] is not None)):
        raise ValueError("Independent creation should remain available")
    notes = data.get("warnings", [])
    if (len(notes) != int(mode == "candidate") or stats["shard_reads"] != len(notes)
            or stats["enumerated_inventory"] or stats["other_processes"] or stats["socket_connections"]):
        raise ValueError("Unexpected discovery, warning or model dispatch")
    if notes and notes != [
        "Last known in other checkouts of this project: 1 unfinished intent(s), 1 paused task(s). "
        "Check intents --attention locally. Independent work may continue."
    ]:
        raise ValueError("Unexpected content in a scoped reminder")
    return dict(stats, model_dispatches=0, warnings=len(notes), elapsed_ms=elapsed, stdout_bytes=len(proc.stdout))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--samples", type=int, default=3)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.samples < 1:
        parser.error("Use at least one sample")
    sys.path.insert(0, str(PLUGIN / "scripts"))
    candidate = subprocess.check_output(["git", "-C", REPO_ROOT, "rev-parse", "HEAD"], text=True).strip()
    with tempfile.TemporaryDirectory() as tmp, export_git_ref_plugin(REPO_ROOT, PINNED_BASELINE_REF) as old:
        box = Path(tmp).resolve()
        (box / "home").mkdir()
        synthetic(box, 100)
        root = linked(box)
        samples = {}
        for n in range(args.samples):
            modes = [("candidate", PLUGIN), ("baseline", old[0]), ("unavailable", PLUGIN)]
            for mode, plugin in modes[n % 3:] + modes[:n % 3]:
                for host in ("codex", "claude"):
                    for operation in ("lifecycle", "new-intent"):
                        sample = measure(box, root, plugin, host, operation, mode)
                        samples.setdefault(f"{host}.{operation}.{mode}", []).append(sample)
        report = dict(schema="inventory-restart-benchmark-v1", candidate=candidate, baseline=old[1],
                      operations={label: summarize(values) for label, values in samples.items()})
    result = json.dumps(report, indent=2) + "\n"
    if args.output:
        args.output.write_text(result, encoding="utf-8")
    else:
        print(result, end="")


if __name__ == "__main__":
    main()
