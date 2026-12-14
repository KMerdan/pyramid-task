"""Run paired, rotated A–F storage workloads on fresh disposable projects."""
from __future__ import annotations

import argparse
from hashlib import sha256
import json
from math import ceil
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import tempfile

import storage_46_fixtures as fx

ARMS = "ABCDEF"
SIZE = fx.SIZE
GATES = fx.CONTRACT["gates"]


def checkouts(managed, tracked, count):
    with fx.basic() as case:
        root = case.root.resolve()
        fx.successive(case)
        (root / ".gitignore").write_text("/.pyramid/local-v1/\n/.pyramid/resource-claims.json\n")
        fx.git_fixture(root, tracked)
        candidate = fx.git(root, "rev-parse", "HEAD")
        base = root.parent / "managed"
        base.mkdir()
        handles, workers = [], []

        def start():
            if not managed:
                workers.extend(fx.checkout_fanout(root, count))
                return
            import git_worktree as host
            tasks = ("RESEARCH-101", "CONTRACT-102", "TASK-201")
            for i in range(count):
                rid = "worker-" + str(i)
                handles.append(host.create(root, base, rid, tasks[i], "host", candidate,
                                           inputs=["src/main.py"], allow_tracked=True))
                workers.append(base / rid)

        setup = fx.ms(start)
        assert all((w / "src/main.py").read_bytes() == b"answer = 42\n" for w in workers)
        allocated = sum(fx.usage(w)["allocated"] for w in workers)
        history = sum(fx.usage(w / ".pyramid")["allocated"] for w in workers if (w / ".pyramid").exists())
        for i, worker in enumerate(workers):
            if not managed:
                fx.git(root, "worktree", "remove", str(worker))
                continue
            import git_worktree as host
            item = handles[i]
            new = host.command(root, "inspect")
            released = host.request(root, "release", "host", item["resource_id"], new["expected"],
                                    dict(identity=item["identity"], reason="accepted"))
            host.retire(root, base, item, expected=released["expected"], integrated=candidate,
                        proof=sha256(b"answer = 42\n").hexdigest(), helpers_exited=True,
                        authorized=True, exclusive=True)
            assert not worker.exists()
        return dict(setup_ms=setup, peak_worker_files=allocated, replicated=history)


def lifecycle(arm, plugin):
    import pyramid
    import pyramid_core as core
    parser = pyramid.build_parser()
    result = {}
    enabled = arm in "CDEF"
    with fx.basic() as case:
        root = case.root.resolve()
        meta = root / ".pyramid"
        fx.external_evidence(root)
        initial = fx.capture(root)
        result["events_initial"] = fx.usage(meta / "events")["logical"]
        result["active_initial"] = fx.usage(meta)["allocated"]
        result["intent"] = sha256(json.dumps(core.load_json(meta / "plan.json")["intent"],
                                              sort_keys=True).encode()).hexdigest()

        def call(*args):
            data, code = pyramid.run(parser.parse_args([*args, "--project", str(root)]))
            assert code == 0
            return data

        def process(*args):
            return json.loads(subprocess.check_output([sys.executable, "-B", plugin / "scripts/pyramid.py",
                                                        args[0], "--project", root, *args[1:]]))

        if enabled:
            from pyramid_resources import command, host_teardown
            from pyramid_local import fingerprint
            temporary = root.parent / "test-output"
            identity = fingerprint("test-output")

            def bind(action, values=None):
                data = command(root, "inspect")
                req = dict(actor="owner", expected=data["expected"], operation_id="op" + str(data["generation"]))
                if values is not None:
                    req.update(resource_id="fixture", values=values)
                return command(root, action, req, apply=True)

            bind("register", dict(kind="temporary", ownership="created-exclusive", scope="task",
                                  task=fx.NODE, recovery="disposable", reason="integration"))
            temporary.write_bytes(b"synthetic fixture")
            bind("hold", dict(identity=identity))

            def registry_size():
                return fx.usage(meta / "local-v1")["logical"] + (meta / "resource-claims.json").stat().st_size

            result["registry_bound"] = registry_size()

        result["cold_ms"] = fx.ms(lambda: process("inspect", "--summary"))
        result["warm_ms"] = [fx.ms(lambda: call("inspect", "--summary")) for _ in range(SIZE["warm_reads"])]
        assert fx.capture(root) == initial
        actor = ["--actor", "worker", "--node", fx.NODE]
        calls = [parser.parse_args([action, "--project", str(root), *actor, *extra])
                 for action, extra in (("take", []), ("update", ["--status", "release"]))]
        result["mutation_ms"] = []
        for _ in range(SIZE["cycles"]):
            for args in calls:
                def mutate():
                    assert pyramid.run(args)[1] == 0
                result["mutation_ms"].append(fx.ms(mutate))
        call("take", *actor)
        handoff = str(case.handoff_for())
        result["pause_ms"] = fx.ms(lambda: call("pause", *actor, "--reason", "restart", "--handoff", handoff))
        assert fx.capture(root)["hashes"]["handoffs"]
        result["resume_ms"] = fx.ms(lambda: process("resume", *actor))
        call("update", *actor, "--status", "release")
        result["active_events"] = fx.usage(meta / "events")["files"]
        result["events_final"] = fx.usage(meta / "events")["logical"]
        result["active_final"] = fx.usage(meta)["allocated"]
        assert result["active_events"] == 45
        if enabled:
            assert command(root, "inspect")["summary"]["held"] == 1
            result["registry_resumed"] = registry_size()
        a, b = fx.successive(case)
        if enabled:
            # Direct API writes invalidate old projections. Require a native observation.
            assert command(root, "inspect")["status"] == "protected"
            pending = bind("reconcile")
            assert pending["summary"]["released"] == 0
            refreshed = command(root, "reconcile", dict(operation_id="present", actor="owner",
                                expected=pending["expected"], observation=dict(resource_id="fixture",
                                identity=identity, result="present", receipt=fingerprint("present"))), apply=True)
            assert refreshed["summary"]["held"] == 1
            out = bind("release", {"identity": identity, "reason": "accepted"})
            if arm in "DEF":
                def finish(item):
                    assert item["identity"] == identity and temporary.read_bytes() == b"synthetic fixture"
                    temporary.unlink()
                    return dict(identity=identity, absent=not temporary.exists(), evidence=fingerprint("complete"))
                out = host_teardown(root, rid="fixture", actor="owner", expected=out["expected"],
                                    identity=identity, authorization=True, handoff=True, check_and_remove=finish)
                assert out["summary"]["verified_cleaned"] == 1
            result["claims"] = out["summary"]
            result["registry"] = registry_size()
        source = meta / "archives" / a
        snap = fx.capture(source)
        history = fx.digest(meta / "history/records")
        evidence = fx.digest(root / "evidence")
        original = fx.usage(source)
        result.update(source_allocated=original["allocated"], source_logical=original["logical"],
                      shared=original["shared"])
        if arm in "EF":
            from unittest.mock import patch
            import pyramid_packing as packer
            import pyramid_cold as cold
            local = meta / "local-v1"
            before = fx.usage(local)["allocated"]
            stages = {}

            def sample(phase):
                stages[phase] = fx.usage(local)["allocated"] - before

            with patch.object(packer, "boundary", sample):
                result["pack_ms"] = fx.ms(lambda: packer.pack(root, a))
            bundle = cold.package(root, a)
            result["pack_peak"] = max(stages.values())
            result["pack_stages"] = stages
            result["package_allocated"] = fx.usage(bundle)["allocated"]
            result["package_logical"] = fx.usage(bundle)["logical"]
            result["read_ms"] = fx.ms(lambda: call("storage", "read", "--archive", a,
                                                   "--member", "manifest.json"))
            result["verify_ms"] = fx.ms(lambda: call("storage", "verify", "--archive", a))
            if arm == "F":
                backup = shutil.copytree(bundle, root.parent / "independent-copy")
                decision = cold.offload(root, a, backup)
                result["offload_ms"] = fx.ms(lambda: cold.offload(root, a, backup, apply=True,
                                                     expected=decision["expected"], exclusive=True))
                assert not source.exists()
                result["backup"] = decision["retained_backup"]
                result["net"] = decision["net_allocated"]
                assert decision["same_volume"] and result["net"] == (
                    original["allocated"] - (fx.usage(local)["allocated"] - before) - fx.usage(backup)["allocated"])
            result["volume_free_delta"] = shutil.disk_usage(root).free - original["volume_free"]

        def restore():
            call("restore", "--archive", a, "--actor", "owner", "--reason", "restore-first")
        result["restore_ms"] = fx.ms(restore)
        fx.prove_restore(root, snap, history)
        assert fx.digest(root / "evidence") == evidence
        assert fx.capture(meta / "archives" / b)["plan_id"] == "PLAN-002"
        _, plan, state = core.load_project(root)
        assert result["intent"] == sha256(json.dumps(plan["intent"], sort_keys=True).encode()).hexdigest()
        graph, ready = (core.load_json(meta / f"{name}.json") for name in ("graph", "ready"))
        assert graph["graph_version"] == ready["graph_version"] == state["graph_version"]
        result["outcome"] = fingerprint_outcome(state, graph, ready)
        if arm == "F":
            result["downgrade_ms"] = fx.ms(lambda: cold.materialize(root, a))
            assert fx.capture(source) == snap
    return result


def fingerprint_outcome(state, graph, ready):
    facts = dict(execution={k: [v["execution"], v["verification"], v["health"]]
                           for k, v in state["nodes"].items()},
                 graph_ids=sorted(n["id"] for n in graph["nodes"]),
                 tasks=[t["task"] for t in ready["tasks"]], status=state["lifecycle"]["status"])
    return sha256(json.dumps(facts, sort_keys=True).encode()).hexdigest()


def worker(plugin, arm):
    fx.select(plugin)
    sys.path.insert(0, str(plugin / "hosts"))
    fx.inventory(stock=arm == "A")
    data = lifecycle(arm, plugin)
    for tracked, count in ((True, 1), (True, SIZE["workers"]), (False, SIZE["workers"])):
        outcome = checkouts(arm in "DEF", tracked, count)
        for field, value in outcome.items():
            data[("tracked" if tracked else "ignored") + f"_{count}_{field}"] = value
    return data


def percentiles(values):
    data = sorted(values)
    return {f"p{p}": data[ceil(len(data) * p / 100) - 1] for p in (50, 95)}


def summarize(rows):
    totals = {}
    for arm in ARMS:
        runs = [r for r in rows if r["arm"] == arm]
        metrics = {}
        for key in runs[0]:
            if type(runs[0][key]) not in (int, float, list):
                continue
            values = [x for r in runs for x in (r[key] if type(r[key]) is list else [r[key]])]
            metrics[key] = percentiles(values)
        totals[arm] = metrics
    return totals


def evaluate(rows, results):
    gates = {"equivalent_intent_and_outcome": len({(r["intent"], r["outcome"]) for r in rows}) == 1}
    for metric in ("cold_ms", "warm_ms", "mutation_ms"):
        for key in ("p50", "p95"):
            ceiling = (results["A"][metric][key] * GATES[f"foreground_{key}_ratio"]
                       + GATES["noise_allowance_ms"])
            gates[f"default_{metric}_{key}"] = results["B"][metric][key] <= ceiling
    gates["cold_restore"] = results["F"]["restore_ms"]["p95"] <= (
        GATES["restore_p95_ratio"] * results["A"]["restore_ms"]["p95"])
    gates["checkout"] = all(r["tracked_3_replicated"] == r["tracked_1_replicated"] ==
                            r["ignored_3_replicated"] == GATES["eligible_worker_history_bytes"]
                            for r in rows if r["arm"] in "DEF")
    gates["net"] = all(r["net"] >= r["source_allocated"] * GATES["minimum_archive_net_fraction"]
                       for r in rows if r["arm"] == "F")
    gates["peak"] = all(r["pack_peak"] < r["source_allocated"] * GATES["max_trial_peak_source_multiple"]
                        for r in rows if r["arm"] in "EF")
    gates["bounded"] = all(max(r["registry"], r["registry_bound"], r["registry_resumed"])
                           < GATES["registry_resolved_bytes"] and not r["claims"]["unresolved"]
                           for r in rows if r["arm"] in "CDEF")
    return gates


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--worker", choices=ARMS)
    parser.add_argument("--plugin", type=Path)
    parser.add_argument("--output", type=Path)
    options = parser.parse_args()
    if not __debug__:
        raise SystemExit("Qualification requires enabled assertions")
    os.environ.update(PYRAMID_USAGE="off", PYTHONDONTWRITEBYTECODE="1")
    if options.worker:
        print(json.dumps(worker(options.plugin, options.worker)))
        return
    if not options.output or options.output.exists():
        parser.error("Choose a new output path")
    with tempfile.TemporaryDirectory() as tmp:
        base = fx.CONTRACT["base"]
        data = subprocess.check_output(["git", "archive", base, "plugins/pyramid-task"], cwd=fx.ROOT)
        subprocess.run(["tar", "-xf", "-", "-C", tmp], input=data, check=True)
        candidate = fx.ROOT / "plugins/pyramid-task"
        revision = fx.git(fx.ROOT, "rev-parse", "HEAD")
        digest = fx.digest(candidate)
        rows = []
        for repeat in range(SIZE["repetitions"]):
            for arm in ARMS[repeat:] + ARMS[:repeat]:
                plugin = Path(tmp) / "plugins/pyramid-task" if arm == "A" else candidate
                raw = subprocess.check_output([sys.executable, "-B", __file__, "--worker", arm,
                                               "--plugin", plugin])
                row = dict(json.loads(raw), arm=arm, repetition=repeat + 1)
                rows.append(row)
                print(len(rows), arm, row["restore_ms"], flush=True)
        if fx.digest(candidate) != digest:
            raise SystemExit("Candidate changed during comparison")
    results = summarize(rows)
    verdict = evaluate(rows, results)
    record = dict(schema="pyramid-storage-benchmark-v1", baseline=base, candidate=revision,
                  python=platform.python_version(), machine=platform.machine(), os=platform.system(),
                  os_release=platform.release(), contract=fx.CONTRACT,
                  runtime_sha256=sha256(json.dumps(digest, sort_keys=True).encode()).hexdigest(),
                  harness_sha256=sha256(Path(__file__).read_bytes()).hexdigest(),
                  summary=results, gates=verdict, runs=rows)
    with options.output.open("x") as output:
        json.dump(record, output, indent=2, sort_keys=True)
        output.write("\n")
    print(json.dumps(verdict))
    if not all(verdict.values()):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
