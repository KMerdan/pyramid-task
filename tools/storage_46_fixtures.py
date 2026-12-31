"""Redistributable V3 fixtures. Load exactly one plugin in each process."""
from __future__ import annotations

import argparse
from contextlib import contextmanager
from hashlib import sha256
import json
from pathlib import Path
import random
import shutil
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
CONTRACT = json.loads(Path(__file__).with_name("storage_46_contract.json").read_text())
SIZE = CONTRACT["workload"]
NODE = "RESEARCH-101"


def select(plugin):
    sys.path[:0] = [str(plugin / "scripts"), str(plugin / "tests")]


def inventory(*, stock=False):
    import pyramid

    def children(parser):
        return next(a.choices for a in parser._actions if isinstance(a, argparse._SubParsersAction))

    commands = children(pyramid.build_parser())
    expected = dict(CONTRACT["actions"])
    if stock:
        expected.pop("probe", None)
        expected.pop("close-verify", None)
        expected.pop("coverage", None)
        expected.pop("measure", None)
        expected.pop("checkpoint", None)
        expected.pop("intents", None)
        expected.pop("resources", None)
        expected.pop("storage", None)
        expected.pop("rule-exception", None)
        expected["models"] = {k: v for k, v in expected["models"].items() if k not in {"activity", "confirm", "preflight", "consent", "collect", "budget", "diagnose", "pin", "reselect"}}
    if set(commands) != set(expected):
        raise ValueError(f"Unmapped or removed commands: {set(commands) ^ set(expected)}")
    for name, effects in expected.items():
        if isinstance(effects, dict):
            if set(children(commands[name])) != set(effects):
                raise ValueError(f"Action drift in {name}")
        elif "preview" in effects:
            if not {"--preview", "--apply"} <= set(commands[name]._option_string_actions):
                raise ValueError(f"Missing preview/apply in {name}")
    return list(commands)


@contextmanager
def basic():
    from test_runtime import PyramidRuntimeTests
    case = PyramidRuntimeTests()
    case.setUp()
    try:
        yield case
    finally:
        case.tearDown()
        case.doCleanups()


def git(root, *args):
    return subprocess.check_output(["git", "-C", root, "-c", "commit.gpgsign=false",
                                    *args], stderr=subprocess.PIPE, text=True).strip()


def git_fixture(root, tracked):
    git(root, "init", "-q")
    git(root, "config", "user.name", "Fixture")
    git(root, "config", "user.email", "fixture@example.invalid")
    (root / "src").mkdir(exist_ok=True)
    (root / "src/main.py").write_text("answer = 42\n")
    if not tracked:
        (root / ".gitignore").write_text("/.pyramid/\n/docs/tasks/\n")
    git(root, "add", ".")
    git(root, "commit", "-qm", "synthetic workload")


def checkout_fanout(root, count):
    paths = []
    for i in range(count):
        dest = root.parent / f"worker-{i}"
        git(root, "worktree", "add", "--detach", "-q", str(dest), "HEAD")
        paths.append(dest)
    return paths


def usage(root):
    stats = [p.stat() for p in root.rglob("*") if p.is_file() and not p.is_symlink()]
    return dict(files=len(stats), logical=sum(s.st_size for s in stats),
                allocated=sum(s.st_blocks * 512 for s in stats)
                if all(hasattr(s, "st_blocks") for s in stats) else None,
                shared=None, volume_free=shutil.disk_usage(root).free)


def digest(root):
    return {str(f.relative_to(root)): sha256(f.read_bytes()).hexdigest()
            for f in sorted(root.rglob("*")) if f.is_file()}


def capture(root):
    import pyramid_core as core
    paths, plan, state = core.load_project(root)
    validation = core.validate_project(root)
    if not validation["valid"]:
        raise ValueError(validation["errors"])
    records = {}
    for key in ("head", "graph", "ready", "state", "events", "reports", "dossiers",
                "history", "handoffs", "plan"):
        p = paths[key]
        records[key] = sha256(p.read_bytes()).hexdigest() if p.is_file() else digest(p)
    return dict(plan_id=plan["plan_id"], version=state["graph_version"], hashes=records,
                event=core.load_json(paths["head"])["event"]["id"])


def single_intent(case, cycles):
    import pyramid_core as core
    for _ in range(cycles):
        core.take_task(case.root, "worker", nid=NODE)
        core.update_task(case.root, NODE, "worker", "release", reason="repeat")
    core.take_task(case.root, "worker", nid=NODE)
    core.pause_task(case.root, NODE, "worker", "shutdown", case.handoff_for())
    paused = capture(case.root)
    core.resume_task(case.root, NODE, "worker")
    core.update_task(case.root, NODE, "worker", "release", reason="hand back")
    return paused


def external_evidence(root):
    output = root / "evidence"
    output.mkdir(exist_ok=True)
    (output / "probe.bin").write_bytes(random.Random(46).randbytes(SIZE["incompressible_bytes"]))
    for key in ("RESEARCH-101", "CONTRACT-102", "TASK-201", "GATE-290", "OUTCOME-010",
                "INTENT-001", "AC-101-01", "AC-102-01", "AC-201-01", "AC-201-02", "AC-290-01"):
        (output / f"{key}.txt").write_text("synthetic evidence\n")


def successive(case, count=2, *, completed=True):
    import pyramid_core as core
    archives = []
    for index in range(count):
        if completed:
            case.complete_graph()
            core.close_project(case.root, "owner")
        plan = core.load_json(case.example)
        plan["plan_id"] = f"PLAN-{index + 2:03}"
        plan["title"] = f"Intent {index + 2}"
        result = core.reset_project(case.root, case.write_json("next.json", plan), "owner", "next")
        archives.append(result["previous_archive"])
    return archives


def prove_restore(root, snapshot, prior_history):
    import pyramid_core as core
    after = capture(root)
    event = core.load_json(root / ".pyramid/events" / (after["event"] + ".json"))
    assert event["type"] == "plan.restored"
    assert after["plan_id"] == snapshot["plan_id"]
    assert after["version"] == snapshot["version"] + 1
    for name in ("events", "handoffs", "reports", "dossiers"):
        assert snapshot["hashes"][name].items() <= after["hashes"][name].items()
    assert prior_history.items() <= digest(root / ".pyramid/history/records").items()


def ms(call):
    start = time.perf_counter_ns()
    call()
    return round((time.perf_counter_ns() - start) / 1e6, 3)
