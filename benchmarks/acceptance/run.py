"""Compare a frozen 4.6 checkout and the current plugin on identical V3 snapshots."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from time import perf_counter as now

ROOT = Path(__file__).resolve().parents[2]
BASE = "14d1368c67ebc7ed42a5adb02350e362e91c0ebe"
sys.path.insert(0, str(ROOT / "benchmarks/pipeline"))

from trial import Delivery, X, Y, JOIN, GATE, OUTCOME, INTENT, execute, close_project, require
from refresh import change, CHANGES, TARGETS
from pyramid_core import load_project, RUNTIME_VERSION
from pyramid_queries import inspect_project


def decide(root, node, arm, run_id, shared):
    if arm == "A":
        overview = shared or inspect_project(root)
        focus = inspect_project(root, audit_readiness=node)
        packet = inspect_project(root, harness=node)
        require(not packet["setup_blockers"], "unexpected setup blocker")
        valid = [r["reuse_run"] for r in packet["reusable_proofs"]]
    else:
        overview = inspect_project(root, status_view=node, status_full=True)
        focus = overview["focus"]
        require(not overview["setup_blockers"], "unexpected setup blocker")
        row, = overview["evidence"]
        valid = row["audited_runs"]
        require(row["action"] == ("reuse" if run_id in valid else "refresh"), "wrong action")
    return focus, dict(ready=focus["ready"], blockers=focus["blockers"],
                       closure=overview["closure_ready"], available=overview["ready"],
                       reuse=run_id in valid)


def task(arm, directory, seed, kind):
    require((arm == "A") == (RUNTIME_VERSION == "4.6.0"), "runtime mismatch")
    root = directory / "app"
    _, plan, state = load_project(root)
    plan_nodes = plan["nodes"]
    runs = {k: state["nodes"][k]["last_audit"]["proofs"][0]["run"] for k in TARGETS}
    counts = json.loads((root / "environment.json").read_text())["sizes"]
    if kind != "close":
        change(root, kind)
    decisions, rejected, observations = {}, [], {}
    executions = 0
    query_time = 0
    start = now()
    shared = None
    if arm == "A" and kind != "close" and os.environ.get("P0_SHARED") == "1":
        shared = inspect_project(root)
        query_time += now() - start
    for node in ((OUTCOME, INTENT) if kind == "close" else TARGETS):
        old = runs[GATE if kind == "close" else node]
        begin = now()
        focus, action = decide(root, node, arm, old["id"], shared)
        query_time += now() - begin
        decisions[node] = action
        if kind == "close":
            require(action["reuse"], "lost reusable Gate proof")
            require(focus["blockers"] == [
                f"{node}: {node}: proof entries must cover exactly the required evidence"
            ], "unexpected prerequisites")
            # Each parent has exactly one requirement referring to the reviewed Gate.
            requirement = next(n for n in plan_nodes if n["id"] == node)["required_evidence"][0]["id"]
            evidence = dict(schema="audit-result-v1", target=node, result="pass",
                            affected_claims=[node], recommended_action="advance",
                            proofs=[dict(requirement=requirement, reuse_run=old["id"])])
            file = directory / "accept.json"
            file.write_text(json.dumps(evidence))
            from pyramid_core import audit_node
            audit_node(root, node, "independent-check", "pass", file, expected_guard=focus["audit_guard"])
        elif action["reuse"]:
            path = old["observations"][0]["artifacts"][0]["path"]
            observations[node] = json.loads((root / path).read_text())["sha256"]
        else:
            executions += 1
            try:
                mode = {X:"route", Y:"receipt"}.get(node, "csv")
                observations[node] = execute(root, mode, counts[node][1], seed + 101)["sha256"]
            except ValueError as exc:
                if "incorrect row" not in str(exc):
                    raise
                rejected.append(node)
    if kind == "close":
        require(inspect_project(root)["closure_ready"], "not closable")
        close_project(root, "coordinator")
    elapsed = now() - start
    if kind == "close":
        require(inspect_project(root)["lifecycle"]["status"] == "completed", "not closed")
        observations["held"] = execute(root, "csv", 3107, seed + 10007)["sha256"]
    expected = {"route":[Y], "receipt":[X], "environment":[], "regression":[Y],
                "close":[OUTCOME, INTENT]}[kind]
    require([n for n, v in decisions.items() if v["reuse"]] == expected, "reuse mismatch")
    require(rejected == ([X, JOIN, GATE] if kind == "regression" else []), "missed regression")
    return dict(seconds=round(elapsed, 6), query_seconds=round(query_time, 6),
                decision_queries=1 + 2 * len(decisions) if shared else len(decisions) * (3 if arm == "A" else 1),
                executions=executions, reused=expected, rejected=rejected,
                observations=observations, decisions=decisions, version=RUNTIME_VERSION)


def paired():
    with tempfile.TemporaryDirectory() as temp:
        tmp = Path(temp)
        old = tmp / "baseline"
        old.mkdir()
        archive = subprocess.check_output(["git", "archive", BASE, "plugins/pyramid-task"], cwd=ROOT)
        subprocess.run(["tar", "-xf", "-", "-C", old], input=archive, check=True)
        shutil.copytree(ROOT / "benchmarks/pipeline", old / "benchmarks/pipeline")
        old_script = old / "benchmarks/acceptance/run.py"
        old_script.parent.mkdir()
        shutil.copyfile(__file__, old_script)
        for i, seed in enumerate((17, 43, 89, 137)):
            fixture = tmp / str(seed)
            fixture.mkdir()
            subprocess.run([sys.executable, "-B", old_script, "prepare", fixture, str(seed)], check=True)
            for j, kind in enumerate(("close", *CHANGES)):
                order = "BA" if (i + j) % 2 else "AB"
                pair = {}
                for arm in order:
                    script = old_script if arm == "A" else Path(__file__).resolve()
                    with tempfile.TemporaryDirectory(dir=tmp) as dest:
                        shutil.copytree(fixture / "app", Path(dest) / "app")
                        raw = subprocess.check_output([sys.executable, "-B", script, arm, dest, str(seed), kind])
                        pair[arm] = json.loads(raw)
                for key in ("decisions", "observations", "executions", "reused", "rejected"):
                    require(pair["A"][key] == pair["B"][key], f"{seed}/{kind}: {key} mismatch")
                shared = {k: pair["A"][k] for k in ("decisions", "observations", "reused", "rejected")}
                for row in pair.values():
                    for key in shared:
                        del row[key]
                print(json.dumps(dict(seed=seed, kind=kind, order=order, **pair, **shared)), flush=True)


if __name__ == "__main__":
    os.environ["PYRAMID_USAGE"] = "off"
    if sys.argv[1:] in ([], ["--shared"]):
        os.environ["P0_SHARED"] = str(int("--shared" in sys.argv))
        paired()
    elif sys.argv[1] == "prepare":
        job = Delivery(sys.argv[2], "balanced", int(sys.argv[3]))
        job.start = now()
        job.branches(False, False)
        job.join()
    else:
        folder = Path(sys.argv[2])
        print(json.dumps(task(sys.argv[1], folder, int(sys.argv[3]), sys.argv[4])))
