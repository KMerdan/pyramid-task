#!/usr/bin/env python3
"""Measure paired CLI updates and bounded inventory reads on disposable V3 projects.

The measured CLI always runs in a new process. The fixture generator alone
uses the candidate's identity and index serializers. Shared immutable files
make 10,000 V3 projects practical on a laptop.
"""
from __future__ import annotations

import argparse
import contextlib
import copy
import json
import math
import os
from pathlib import Path
import platform
import shutil
import statistics
import subprocess
import sys
import tempfile
import time

from inventory_60_baseline import DEFAULT_CANDIDATE_PLUGIN as PLUGIN
from inventory_60_baseline import PINNED_BASELINE_REF, REPO_ROOT, TASK_ID, export_git_ref_plugin


# Count actual paths opened for reading and directory enumerations in the
# disposable tree, including repeated CLI initialization. Stat calls are
# outside the Python audit API. Send only counts to the parent.
MEASURE = r"""
import json, os, runpy, sys
script = sys.argv.pop(1)
sys.argv[0] = script
sys.path.insert(0, os.path.dirname(script))
scope = os.getcwd() + os.sep
index = os.environ["PYRAMID_INVENTORY_DIR"]
paths, scanned, spawns, network = set(), set(), [], []
def observe(event, args):
    if event == "subprocess.Popen":
        spawns.append(os.path.basename(args[0]))
    elif event == "socket.connect":
        network.append(1)
    elif event in ("open", "os.scandir", "os.listdir"):
        path = args[0]
        if isinstance(path, str) and path.startswith(scope):
            if event != "open":
                scanned.add(path)
            elif not (args[2] & os.O_WRONLY):
                paths.add(path)
sys.addaudithook(observe)
try:
    runpy.run_path(script, run_name="__main__")
finally:
    counts = dict(paths_read=len(paths | scanned), directory_reads=len(scanned),
                  enumerated_inventory=int(index in scanned),
                  shard_reads=sum(p.startswith(index + os.sep) and p.endswith(".json") for p in paths),
                  git_commands=spawns.count("git"),
                  platform_checks=spawns.count("uname")+spawns.count("file"),
                  other_processes=sum(x not in ("uname", "file", "git") for x in spawns),
                  socket_connections=len(network))
    print(json.dumps(counts), file=sys.stderr)
"""


def environment(box, index):
    return dict(PATH=os.environ["PATH"], HOME=str(box / "home"), XDG_STATE_HOME=str(box / "state"),
                PYRAMID_INVENTORY_DIR=str(index), PYRAMID_CHECKPOINT_DIR=str(box / "private"),
                GIT_CONFIG_NOSYSTEM="1", PYRAMID_USAGE="off", PYTHONDONTWRITEBYTECODE="1")


def invoke(box, plugin, *args, index=None):
    env = environment(box, index or box / "index")
    started = time.perf_counter()
    process = subprocess.run([sys.executable, "-B", "-c", MEASURE, plugin / "scripts/pyramid.py",
                              *args, "--json"], cwd=box, env=env, capture_output=True, timeout=1200)
    elapsed = round((time.perf_counter() - started) * 1000, 3)
    if process.returncode:
        raise RuntimeError(f"{args[0]} failed ({process.returncode}): "
                           f"{process.stdout[:300]!r} {process.stderr[:600]!r}")
    metrics = dict(json.loads(process.stderr), elapsed_ms=elapsed, stdout_bytes=len(process.stdout))
    if metrics["other_processes"] or metrics["socket_connections"]:
        raise ValueError(f"Unexpected model dispatch or external process in a non-Git fixture: {metrics}")
    metrics["model_dispatches"] = 0
    if args[0] == "intents":
        data = json.loads(process.stdout)
        coverage = data["coverage"]
        metrics.update(indexed=coverage["indexed"], total=data["total"], returned=data["returned"],
                       checked_paths=coverage["paths"], unchecked_sources=coverage["gaps"].get("source-limit", 0))
        if set(coverage["gaps"]) - {"source-limit"}:
            raise ValueError(f"Unexpected coverage gaps: {coverage['gaps']}")
    return metrics


def create(box, plugin, root, **kwargs):
    invoke(box, plugin, "create", "--project", root, "--mode", "greenfield", "--actor", "fixture",
           "--plan", plugin / "assets/example-plan.json", **kwargs)


def synthetic(box, size):
    """One mutable project and N-1 read-only clones with distinct local identities."""
    from pyramid_identity import seal
    from pyramid_inventory_io import key
    from pyramid_local import native
    from pyramid_state import canonical_sha256

    selected = box / "selected"
    selected.mkdir()
    active = selected / "active"
    create(box, PLUGIN, active)
    seed = box / "template"
    create(box, PLUGIN, seed, index=box / "seed-index")
    original, = (box / "seed-index").glob("*.json")
    template = json.loads(original.read_bytes())
    template.pop("digest")

    def link(source, destination):
        if Path(source).name == "lock":
            return shutil.copyfile(source, destination)
        return os.link(source, destination)

    roots = [selected / f"root-{n:05d}" for n in range(1, size)]
    for root in roots:
        shutil.copytree(seed / ".pyramid", root / ".pyramid", copy_function=link)
    # Creating hard links updates ctime. Capture all anchors after setup.
    for root in roots:
        value = copy.deepcopy(template)
        facts = value["observation"]
        parts = facts["identities"]
        facts.update(path=str(root), root=native(root))
        parts["checkout"]["native"] = native(root)
        parts["project"]["metadata"] = native(root / ".pyramid")
        for anchor in parts["project"]["anchors"]:
            if anchor["file"] == "lock":
                file = root / ".pyramid/lock"
            else:
                ledger = root / ".pyramid/history"
                file = ledger / json.loads((ledger / "head.json").read_bytes())["entries"][0]["path"]
            anchor.update(native=native(file), changed_ns=str(file.stat().st_ctime_ns))
        value["observation"] = seal(facts)
        value["digest"] = canonical_sha256(value)
        shard = box / "index" / (key(value["observation"]) + ".json")
        shard.touch(mode=0o600, exist_ok=False)
        shard.write_text(json.dumps(value, separators=(",", ":")), encoding="utf-8")
    return active


def summarize(samples):
    latency = sorted(s["elapsed_ms"] for s in samples)
    return dict(n=len(samples), median_ms=statistics.median(latency),
                p95_ms=latency[math.ceil(0.95 * len(latency)) - 1], samples=samples)


def compare(size, repetitions, baseline):
    with tempfile.TemporaryDirectory(prefix="inventory-benchmark-") as name:
        box = Path(name).resolve()
        (box / "home").mkdir()
        active = synthetic(box, size)
        writers = [("candidate_update", PLUGIN, active)]
        if baseline:
            create(box, baseline, box / "baseline")
            writers.append(("baseline_update", baseline, box / "baseline"))
        samples = {name: [] for name, *_ in writers}
        samples.update(attention=[], discover=[])
        for n in range(repetitions):
            for label, plugin, root in writers:
                claim = ("--project", root, "--actor", "worker", "--node", TASK_ID)
                invoke(box, plugin, "take", *claim)
                metrics = invoke(box, plugin, "update", *claim, "--status", "release")
                if metrics["enumerated_inventory"] or metrics["shard_reads"] > 1:
                    raise ValueError("Foreground update scanned the inventory")
                samples[label].append(metrics)
            writers.reverse()
            samples["attention"].append(invoke(box, PLUGIN, "intents", "--attention"))
            samples["discover"].append(invoke(box, PLUGIN, "intents", "discover", "--root",
                                              active.parent, "--scan-limit", "100000"))
            for label in ("attention", "discover"):
                metrics = samples[label][-1]
                expected = max(0, size - 256) if label == "attention" else 0
                if (metrics["indexed"], metrics["total"], metrics["unchecked_sources"]) != (size, size, expected):
                    raise ValueError(f"Unexpected {label} counts: {metrics}")
        return dict(intents=size, operations={key: summarize(rows) for key, rows in samples.items()})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sizes", type=int, nargs="+", default=[100, 1000, 10000])
    parser.add_argument("--samples", type=int, default=3)
    parser.add_argument("--skip-baseline", action="store_true", help="Candidate-only smoke test")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if min(args.sizes) < 1 or max(args.sizes) > 10000 or args.samples < 1:
        parser.error("Use sizes 1–10000 and at least one sample")
    sys.path.insert(0, str(PLUGIN / "scripts"))
    candidate = subprocess.check_output(["git", "-C", REPO_ROOT, "rev-parse", "HEAD"], text=True).strip()
    source = (contextlib.nullcontext((None, None)) if args.skip_baseline
              else export_git_ref_plugin(REPO_ROOT, PINNED_BASELINE_REF))
    with source as (baseline, revision):
        report = dict(schema="inventory-benchmark-v1", candidate=candidate, baseline=revision,
                      python=platform.python_version(), platform=platform.system(),
                      runs=[compare(n, args.samples, baseline) for n in args.sizes])
    result = json.dumps(report, indent=2) + "\n"
    if args.output:
        args.output.write_text(result, encoding="utf-8")
    else:
        print(result, end="")


if __name__ == "__main__":
    main()
