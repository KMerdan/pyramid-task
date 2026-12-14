"""Exercise both directions of the 4.4 or 4.5 workspace boundary on fixtures."""
import hashlib
import json
import os
import shutil
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
PLUGIN = ROOT / "plugins/pyramid-task"
BASE = "f358b10c955722fb911434afe1be6541c116cc0c"
RELEASE_45 = "675096608cd731d7effd7a5c6ea477396341abab"


def digest(root):
    return {p.relative_to(root): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in root.rglob("*") if p.is_file()}


def check(reader, root, status, *, write=False, expected="passed"):
    before = digest(root)
    args = [sys.executable, "-B", __file__, "read", reader, root, status, expected]
    subprocess.run(args, check=True)
    result = subprocess.check_output([sys.executable, "-B", reader / "scripts/pyramid.py",
                                      "validate", "--project", root, "--json"], text=True)
    assert json.loads(result)["valid"]
    assert digest(root) == before, "Read changed the fixture"
    if write:
        subprocess.run([sys.executable, "-B", __file__, "take", reader, root], check=True)


def read_fixture(plugin, project, status, expected):
    sys.path.insert(0, str(plugin / "scripts"))
    import pyramid_core as core

    _, plan, state = core.load_project(project)
    assert state["lifecycle"]["status"] == status
    if plan.get("model_policy"):
        assert len(plan["model_policy"]["roles"]) == 4
    if plan["schema_version"] == 2:
        assert state["nodes"]["RESEARCH-101"]["verification"] == expected


def exercise(writer, reader):
    # Each interpreter loads exactly one version. Synthetic worker receipts stay local.
    sys.path[:0] = [str(writer / "tests"), str(writer / "scripts")]
    import test_model_routing
    import test_runtime
    import test_verification
    import pyramid_core as core

    def fixture(cls):
        case = cls()
        case.setUp()
        return case

    basic = fixture(test_runtime.PyramidRuntimeTests)
    done = fixture(test_runtime.PyramidRuntimeTests)
    bound = fixture(test_verification.HarnessTests)
    routed = fixture(test_model_routing.RoutingTests)
    try:
        enrolled = writer == PLUGIN and (writer / "scripts/pyramid_resources.py").exists()
        if enrolled:
            import pyramid_resources as resources
            guard = resources.command(basic.root, "inspect")["expected"]
            resources.command(basic.root, "register", {
                "operation_id": "test", "actor": "host", "resource_id": "sample",
                "expected": guard, "values": {"kind": "temporary", "scope": "intent",
                "ownership": "created-exclusive", "reason": "probe", "recovery": "disposable"},
            })
        check(reader, basic.root, "active", write=True)
        if enrolled:
            assert resources.command(basic.root, "inspect")["status"] == "protected"
        _, _, state = core.load_project(basic.root)
        assert state["nodes"]["RESEARCH-101"]["owner"] == "worker"
        core.pause_task(basic.root, "RESEARCH-101", "worker", "review",
                        basic.handoff_for(), mode="hold", resume_minutes=60)
        check(reader, basic.root, "active")
        done.complete_graph()
        core.close_project(done.root, "owner")
        check(reader, done.root, "completed")
        archive = core.archive_project(done.root, "owner", "compatibility")
        check(reader, Path(archive["archive"]), "archived")
        if writer == PLUGIN and (writer / "scripts/pyramid_packing.py").exists():
            import storage_46_fixtures as fixtures
            import pyramid_packing as packing
            with fixtures.basic() as export:
                fixtures.external_evidence(export.root)
                first, _ = fixtures.successive(export)
                packing.pack(export.root, first)
                check(reader, export.root / ".pyramid/archives" / first, "archived")
                print("Verified export retained a readable V3 archive", flush=True)
                import pyramid_cold as cold
                root = export.root.resolve()
                backup = shutil.copytree(cold.package(root, first), root.parent / "backup")
                preview = cold.offload(root, first, backup)
                cold.offload(root, first, backup, apply=True, exclusive=True, expected=preview["expected"])
                cold.materialize(root, first)
                check(reader, root / ".pyramid/archives" / first, "archived")
                listing = subprocess.check_output([sys.executable, "-B", reader / "scripts/pyramid.py",
                                                   "lifecycle", "--project", root, "--json"])
                assert first in [row["archive_id"] for row in json.loads(listing)["archives"]]
                subprocess.run([sys.executable, "-B", reader / "scripts/pyramid.py", "restore",
                                "--project", root, "--archive", first, "--actor", "compat",
                                "--reason", "materialized rollback"], check=True, stdout=subprocess.PIPE)
                assert core.load_project(root)[2]["lifecycle"]["restored_from"] == first
                print("Materialized archive discovered and restored by older CLI", flush=True)
        bound.implement("RESEARCH-101")
        check(reader, bound.root, "active")
        if writer == PLUGIN:
            import test_audit_diagnosis as cases
            def record(data):
                return core.audit_node(bound.root, cases.NODE, "reviewer", data["result"],
                                       bound.write("review.json", data))
            record(cases.audit([cases.finding()]))
            check(reader, bound.root, "active", expected="pending")
            record(cases.resolution())
            check(reader, bound.root, "active")
            plan = core.load_project(bound.root)[1]
            plan["intent"]["constraints"].append("Additional owner requirement")
            core.replan_project(bound.root, bound.write("change.json", plan), "owner",
                                "Owner approval in isolated fixture", True, allow_intent_change=True)
            check(reader, bound.root, "active", expected="pending")
            print("Older release reads pending, resolved and owner-revised candidate states", flush=True)
        routed.create()
        check(reader, routed.root, "active")
        print("6 cross-version reads and a cross-version claim passed", flush=True)
    finally:
        for case in (basic, done, bound, routed):
            case.tearDown()
            case.doCleanups()


def main():
    os.environ.update(PYRAMID_USAGE="off", PYTHONDONTWRITEBYTECODE="1")
    release45 = sys.argv[1:] == ["--against-45"]
    if len(sys.argv) > 1 and not release45:
        operation, plugin, project = sys.argv[1:4]
        if operation == "read":
            read_fixture(Path(plugin), Path(project), sys.argv[4], sys.argv[5])
        elif operation == "take":
            sys.path.insert(0, str(Path(plugin) / "scripts"))
            import pyramid_core
            pyramid_core.take_task(project, "worker", nid="RESEARCH-101")
        elif operation == "exercise":
            exercise(Path(plugin), Path(project))
        else:
            raise ValueError(operation)
        return
    with tempfile.TemporaryDirectory() as tmp:
        base = RELEASE_45 if release45 else BASE
        data = subprocess.check_output(["git", "archive", base, "plugins/pyramid-task"], cwd=ROOT)
        subprocess.run(["tar", "-xf", "-", "-C", tmp], input=data, check=True)
        old = Path(tmp) / "plugins/pyramid-task"
        for writer, reader in ((old, PLUGIN), (PLUGIN, old)):
            print(("4.5 writes" if release45 else "4.4 writes") if writer == old else "Candidate writes", flush=True)
            subprocess.run([sys.executable, "-B", __file__, "exercise", writer, reader], check=True)


if __name__ == "__main__":
    main()
