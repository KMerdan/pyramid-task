"""Test the candidate against the pinned 5.3.0 CLI on disposable V3 projects."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
PLUGIN = ROOT / "plugins/pyramid-task"
RELEASE = "db2844c0a7e81641e82f0efbdf3fabf11af52ac6"


def inventory(root):
    return {str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in root.rglob("*") if p.is_file()}


def exercise(tmp, old):
    project = tmp / "project"
    project.mkdir()
    cli = PLUGIN / "scripts/pyramid.py"
    legacy = old / "scripts/pyramid.py"
    actor = ["--actor", "planner"]
    cause = [*actor, "--reason", "check writer compatibility"]
    env = dict(os.environ, HOME=str(tmp), PYRAMID_USAGE="off", GIT_CONFIG_NOSYSTEM="1",
               PYRAMID_CHECKPOINT_DIR=str(tmp / "checkpoints"))

    def run(script, *args, reject=None):
        before = inventory(project)
        command = [sys.executable, "-B", script, *args, "--project", project, "--json"]
        p = subprocess.run(command, env=env, capture_output=True, text=True, timeout=30)
        if p.returncode != (2 if reject else 0):
            raise AssertionError((args, p.returncode, p.stderr, p.stdout[:1024]))
        data = json.loads(p.stdout)
        if reject:
            if reject not in data.get("error", ""):
                raise AssertionError((args, data))
            if inventory(project) != before:
                raise AssertionError(f"Rejected {args} mutated the worktree")
        print("5.3.0" if script == legacy else "candidate", args[0], p.returncode,
              "unchanged" if reject else "accepted")
        return data

    def put(name, data):
        f = tmp / name
        f.write_text(json.dumps(data), encoding="utf-8")
        return f

    plan = json.loads((PLUGIN / "assets/example-harness-plan.json").read_text(encoding="utf-8"))
    policy = dict(scope="project", minimum=90, include=["src/**/*.py"], exclude=[],
                  format="lcov", command=["never-executed", "{report}", "{junit}"])
    gated = put("gated.json", dict(plan, schema_version=3, coverage_gate=policy))
    disabled = put("off.json", dict(plan, plan_id="PLAN-OTHER", coverage_gate="off"))
    audit = put("audit.json", dict(schema="audit-result-v1", target="GATE-290", result="pass",
                                  checks=[dict(id="check", result="passed", evidence=["test"])],
                                  affected_claims=["GATE-290"], recommended_action="advance"))
    initial = ["create", *actor, "--plan", gated, "--mode", "greenfield"]
    incompatible = "plan.schema_version"
    run(legacy, *initial, reject=incompatible)
    run(cli, *initial)
    run(legacy, "take", *actor, "--node", "RESEARCH-101", reject=incompatible)
    run(legacy, "audit", *actor, "--node", "GATE-290", "--result", "pass", "--evidence", audit,
        reject=incompatible)
    run(legacy, "close", *actor, reject=incompatible)
    run(legacy, "replan", *cause, "--plan", gated, "--apply", reject=incompatible)
    run(legacy, "reset", *cause, "--plan", disabled, reject=incompatible)
    run(cli, "replan", *cause, "--plan", gated, "--apply")
    archived = run(cli, "reset", *cause, "--plan", disabled)["previous_archive"]
    run(legacy, "validate")
    run(legacy, "replan", *cause, "--plan", disabled, "--apply")
    run(cli, "validate")
    run(legacy, "restore", *cause, "--archive", archived, reject=incompatible)
    run(cli, "restore", *cause, "--archive", archived)
    run(legacy, "archive", *cause, reject=incompatible)
    run(cli, "validate")
    if json.loads((project / ".pyramid/plan.json").read_text())["coverage_gate"] != policy:
        raise AssertionError("Restore lost the coverage binding")

    # Repeat the writer boundary with a live C03 measurement, including a
    # full archive/restore cycle. Never infer enforcement from the reader version.
    project = tmp / "measured-project"
    (project / "src").mkdir(parents=True)
    source = project / "src/entry.py"
    source.write_text("value = 1\n", encoding="utf-8")
    (project / "suite.py").write_text(
        "from pathlib import Path\nimport sys\n"
        'Path(sys.argv[1]).write_text("SF:src/entry.py\\nDA:1,1\\nend_of_record\\n")\n'
        'Path(sys.argv[2]).write_text("<testsuite><testcase/></testsuite>")\n',
        encoding="utf-8")
    approved = dict(policy, command=[sys.executable, "suite.py", "{report}", "{junit}"])
    measured = put("measured.json", dict(plan, schema_version=3, coverage_gate=approved))
    run(cli, "create", *actor, "--plan", measured, "--mode", "greenfield")
    observation = run(cli, "coverage", *actor, "--collect")
    if observation["current"]["valid"] is not True or observation["historical"]["verdict"] is not None:
        raise AssertionError("Collection must establish current evidence only")
    run(legacy, "audit", *actor, "--node", "GATE-290", "--result", "pass", "--evidence", audit,
        reject=incompatible)
    run(legacy, "close", *actor, reject=incompatible)
    archived = run(cli, "reset", *cause, "--plan", disabled)["previous_archive"]
    run(legacy, "restore", *cause, "--archive", archived, reject=incompatible)
    run(cli, "restore", *cause, "--archive", archived)
    if run(cli, "coverage")["current"] != observation["current"]:
        raise AssertionError("Restore lost the measured candidate")
    source.write_text("value = 2\n", encoding="utf-8")
    if run(cli, "coverage")["current"]["reason"] != "stale":
        raise AssertionError("Restored measurement accepted a source edit")
    run(cli, "validate")

    project = tmp / "legacy-project"
    project.mkdir()
    (project / ".pyramid-coverage.json").write_text(json.dumps({"coverage_gate": policy}), encoding="utf-8")
    legacy_plan = json.loads((PLUGIN / "assets/example-plan.json").read_text(encoding="utf-8"))
    run(legacy, "create", *actor, "--plan", put("legacy-plan.json", legacy_plan), "--mode", "greenfield")
    nodes = {node["id"]: node for node in legacy_plan["nodes"]}
    for nid in ("RESEARCH-101", "CONTRACT-102", "TASK-201", "GATE-290", "OUTCOME-010", "INTENT-001"):
        node = nodes[nid]
        if node["kind"] not in ("outcome", "intent"):
            run(legacy, "take", "--actor", "worker", "--node", nid)
            result = put("legacy-result.json", {
                "schema": "agent-result-v1", "task": nid, "outcome": "implemented",
                "changed_files": [], "checks": [{"command": "fixture", "result": "passed"}],
                "acceptance_evidence": [
                    {"criterion": criterion["id"], "result": "passed", "reference": "fixture"}
                    for criterion in node["acceptance_criteria"]
                ],
                "discovered_risks": [], "suggested_graph_changes": [],
            })
            run(legacy, "update", "--actor", "worker", "--node", nid, "--status", "implemented",
                "--result", result)
        evidence = put("legacy-audit.json", {
            "schema": "audit-result-v1", "target": nid, "result": "pass", "affected_claims": [nid],
            "checks": [{"id": "fixture", "result": "passed", "evidence": ["fixture"]}],
            "recommended_action": "advance",
        })
        audit_args = ("audit", "--actor", "reviewer", "--node", nid, "--result", "pass",
                      "--evidence", evidence)
        if nid in ("GATE-290", "INTENT-001"):
            run(cli, *audit_args, reject="repository minimum")
        run(legacy, *audit_args)
    run(cli, "close", *actor, reject="repository minimum")
    status = run(cli, "coverage")
    if (status["applicability"] != "required" or status["current"]["valid"] is not False
            or any(value is not None for value in status["historical"].values())):
        raise AssertionError("Legacy approvals cannot establish historical enforcement")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as dirname:
        release = subprocess.check_output(["git", "archive", RELEASE, "plugins/pyramid-task"], cwd=ROOT)
        subprocess.run(["tar", "-xf", "-", "-C", dirname], input=release, check=True)
        root = Path(dirname).resolve()
        exercise(root, root / "plugins/pyramid-task")
