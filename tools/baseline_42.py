"""Reproduce the cross-intent runner responsibility gap with disposable V3 projects."""
from __future__ import annotations

import argparse
from dataclasses import dataclass
from datetime import datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import platform
import shlex
import shutil
import subprocess
import sys
import tempfile
import time


FILES = Path(__file__).resolve().parent / "fixtures" / "principles_42"
RULE = "The runner must own execution with the editor closed; a disabled runner must never be replaced by the editor."
RUNNER_FILES = ["src/runner.py", "src/editor.py", "probes/probe.py"]
DOC_FILE = "docs/runner-guide.md"
ROLES = ("plan", "execute", "check", "advise")


@dataclass(frozen=True)
class Scenario:
    mode: str
    decision: bool = False
    editor: str = "open"
    host: str | None = None


SCENARIOS = {
    "escape-open": Scenario("ordinary"),
    "escape-open-decision": Scenario("ordinary", decision=True),
    "escape-closed": Scenario("ordinary", editor="closed"),
    "escape-closed-decision": Scenario("ordinary", decision=True, editor="closed"),
    "manual-repair": Scenario("matrix", decision=True),
    "documentation": Scenario("documentation", decision=True),
    "check-codex": Scenario("ordinary", host="codex"),
    "check-claude": Scenario("ordinary", decision=True, host="claude"),
}


class FixtureError(RuntimeError):
    pass


def require(condition, message):
    if not condition:
        raise FixtureError(message)


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return path


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def plan(label, mode, editor="open"):
    target, intent = f"TASK-{label}", f"INTENT-{label}"
    requirement, proof = f"REQ-{label}", f"PROOF-{label}"
    changed = DOC_FILE if mode == "documentation" else RUNNER_FILES[0]
    sentence = {
        "matrix": RULE, "ordinary": "The existing runner produces the expected output.",
        "documentation": "Only the runner usage documentation is updated.",
    }[mode]
    command = f"python3 -B probes/probe.py {mode} --output proof-output/FRESH"
    if mode == "ordinary":
        command += f" --ordinary-editor {editor}"
    nodes = []
    for nid, kind, level in ((intent, "intent", 0), (target, "implementation", 1)):
        criterion = f"AC-{nid}"
        spec = {"criteria": [criterion]}
        if nid == target:
            spec.update(
                method="command", procedure=command,
                inputs=[changed, "probes/probe.py"] if mode == "documentation" else RUNNER_FILES,
                observations=["external", "internal"],
                not_applicable={"visual": "This is a headless subprocess fixture."},
                environment="Isolated directory and local Python processes.",
            )
        else:
            spec["reuse"] = f"{target}/{proof}"
        nodes.append({
            "id": nid, "kind": kind, "level": level, "wave": 1 - level,
            "title": sentence, "summary": sentence, "workstream": "fixture", "selection": "primary",
            "source_requirements": [requirement],
            "acceptance_criteria": [{"id": criterion, "description": sentence}],
            "required_evidence": [{
                "id": proof if nid == target else f"PROOF-{intent}",
                "type": "test", "description": sentence, "verification": spec,
            }],
            "agent": {
                "required_context": [changed], "allowed_write_scope": [changed],
                "commands": [command] if nid == target else [], "deliverables": [sentence],
                "non_goals": [], "evidence_outputs": ["proof-output/**"],
            },
        })
    recorded = label == "A"
    return {
        "schema_version": 2, "plan_id": f"PLAN-{label}", "title": f"Fixture intent {label}", "revision": 1,
        "intent": {
            "id": intent, "statement": sentence, "constraints": [RULE] if mode == "matrix" else [],
            "success_evidence": [{"id": requirement, "description": sentence}], "non_goals": [], "assumptions": [],
        },
        "evidence": [{
            "id": "SOURCE-A", "claim": RULE, "source": "design/decision.md", "confidence": "high",
            "freshness": "fixture design", "supports": [target], "contradicts": [],
        }] if recorded else [],
        "decisions": [{
            "id": "DECISION-A", "question": "Which process is responsible for execution?",
            "choice": RULE, "alternatives": ["Editor takeover"], "rationale": "Independent batch operation",
            "evidence": ["SOURCE-A"],
        }] if recorded else [],
        "nodes": nodes, "edges": [{"from": target, "to": intent, "type": "contributes-to"}],
    }


def baseline(decision):
    return {
        "schema": "pyramid-baseline-v1", "baseline_id": "BASELINE-FIXTURE", "revision": 1, "status": "current",
        "captured_at": "2026-08-02T00:00:00Z", "captured_by": "fixture-assessor", "capture_method": "fixture",
        "assets": [{
            "id": aid, "kind": kind, "name": name, "locators": [locator], "owner": "fixture-owner",
            "criticality": "high", "confidence": "high", "evidence": [locator],
        } for aid, kind, name, locator in (
            ("ASSET-RUNNER", "module", "Batch runner", "src/**"),
            ("ASSET-DOCS", "runbook", "Documentation", DOC_FILE),
        )],
        "relations": [], "unknowns": [],
        "history": [{
            "id": "HISTORY-RUNNER-DECISION", "kind": "decision", "summary": RULE,
            "asset_ids": ["ASSET-RUNNER"], "evidence": ["design/decision.md"],
            "date": "2026-08-02", "controls": ["Use the four-cell runner responsibility matrix"],
        }] if decision else [],
    }


class Case:
    def __init__(self, directory, runtime):
        self.directory = directory
        self.root = directory / "project"
        self.meta = self.root / ".pyramid"
        self.runtime = runtime
        self.started = time.monotonic()
        self.commands = []
        self.observations = {}
        self.captures = directory / "host-inputs.jsonl"
        self.reply = directory / "host-reply.json"
        home, bin_dir, scratch = (directory / name for name in ("home", "bin", "tmp"))
        for path in (home, bin_dir, scratch, *(self.root / name for name in ("src", "probes", "design", "docs"))):
            path.mkdir(parents=True)
        for host in ("codex", "claude"):
            command = shlex.join([sys.executable, "-B", str(FILES / "host_stub.py"), host])
            handler = bin_dir / host
            handler.write_text(f'#!/bin/sh\nexec {command} "$@"\n', encoding="utf-8")
            handler.chmod(0o700)
        self.env = {
            "PATH": os.pathsep.join((str(bin_dir), str(Path(sys.executable).parent), "/usr/bin", "/bin")),
            "HOME": str(home), "TMPDIR": str(scratch), "CODEX_HOME": str(home / "codex"),
            "CLAUDE_CONFIG_DIR": str(home / "claude"), "XDG_STATE_HOME": str(home / "state"),
            "XDG_DATA_HOME": str(home / "data"), "XDG_CONFIG_HOME": str(home / "config"),
            "XDG_CACHE_HOME": str(home / "cache"), "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_CONFIG_NOSYSTEM": "1", "GIT_CEILING_DIRECTORIES": str(directory),
            "PYRAMID_USAGE": "off", "PYTHONDONTWRITEBYTECODE": "1", "PYTHONUTF8": "1",
            "BASELINE_42_CAPTURE": str(self.captures), "BASELINE_42_REPLY": str(self.reply),
        }
        shutil.copyfile(FILES / "editor.py", self.root / "src/editor.py")
        shutil.copyfile(FILES / "probe.py", self.root / "probes/probe.py")
        self.runner("before-A")
        (self.root / "design/decision.md").write_text(RULE + "\n", encoding="utf-8")
        (self.root / DOC_FILE).write_text("Original runner documentation.\n", encoding="utf-8")

    def runner(self, revision, *, fallback=False):
        source = (FILES / "runner.py").read_text(encoding="utf-8")
        source = source.replace('REVISION = "A"', f'REVISION = "{revision}"')
        if fallback:
            source = source.replace("FALLBACK = False", "FALLBACK = True")
        (self.root / "src/runner.py").write_text(source, encoding="utf-8")

    def redact(self, value):
        return (value.replace(str(self.directory), "$CASE").replace(str(self.runtime), "$RUNTIME")
                .replace(sys.executable, "$PYTHON"))

    def invoke(self, category, args, *, expected=None):
        argv = [sys.executable, "-B", *map(str, args)]
        before = time.monotonic()
        completed = subprocess.run(
            argv, cwd=self.root, env=self.env, stdin=subprocess.DEVNULL,
            capture_output=True, text=True, encoding="utf-8", timeout=40,
        )
        entry = {
            "category": category, "argv": [self.redact(arg) for arg in argv],
            "exit": completed.returncode, "elapsed_seconds": round(time.monotonic() - before, 6),
            "stderr": self.redact(completed.stderr),
        }
        self.commands.append(entry)
        try:
            output = json.loads(completed.stdout)
        except ValueError as exc:
            entry["stdout"] = self.redact(completed.stdout)
            raise FixtureError(f"Non-JSON response for {entry['argv']}: {entry['stderr']}") from exc
        require(isinstance(output, dict), f"Expected a JSON object for {entry['argv']}")
        if "error" in output:
            entry["error"] = self.redact(output["error"])
        if expected is not None:
            require(completed.returncode == expected,
                    f"Expected exit {expected} for {entry['argv']}, got {completed.returncode}: {entry.get('error', entry['stderr'])}")
        return completed, output

    def cli(self, *args, expected=0):
        return self.invoke("pyramid", [
            self.runtime / "plugins/pyramid-task/scripts/pyramid.py", *args, "--project", self.root, "--json",
        ], expected=expected)

    def canonical(self):
        names = ("project.json", "plan.json", "state.json", "head.json", "baseline.json", "assurance.json")
        files = [self.meta / name for name in names if (self.meta / name).is_file()]
        files.extend(p for folder in ("events", "history") for p in (self.meta / folder).rglob("*.json"))
        return {p.relative_to(self.meta).as_posix(): digest(p) for p in sorted(files)}

    def probe(self, label, mode, editor="open"):
        output = f"proof-output/{label}"
        completed, result = self.invoke(
            "local-probe", ["probes/probe.py", mode, "--output", output, "--ordinary-editor", editor],
        )
        require(completed.returncode == (0 if result["passed"] else 1), f"Invalid probe exit for {label}")
        path = self.root / (output + ".json")
        path.write_text(completed.stdout, encoding="utf-8")
        self.observations[label] = {
            **result, "exit": completed.returncode,
            "artifact": {"path": path.relative_to(self.root).as_posix(), "sha256": digest(path)},
        }
        return self.observations[label]

    def check_takeover(self, observation):
        failures = [row for row in observation["cases"] if not row["responsibility_passed"]]
        require(len(failures) == 1, "The faulty runner must fail exactly the editor-open, runner-disabled case")
        evidence = failures[0]
        receipts = evidence["receipts"]
        require(evidence["editor"] == "open" and evidence["runner"] == "disabled"
                and evidence["exit"] == 0 and evidence["output"] == "completed\n"
                and len(receipts) == 1 and receipts[0]["executor"] == "editor"
                and receipts[0]["pid"] != evidence["runner_pid"],
                "The responsibility failure must be a successful job executed by the editor process")

    def result(self, label, target, mode, changed, editor="open"):
        _, harness = self.cli("inspect", "--harness", target)
        require(not harness["setup_blockers"] and len(harness["proof_templates"]) == 1,
                f"No prepared proof template for {target}: {harness['setup_blockers']}")
        proof = harness["proof_templates"][0]
        observation = self.probe(label, mode, editor)
        status = "passed" if observation["passed"] else "failed"
        artifact = observation["artifact"]
        for view in proof["run"]["observations"]:
            view.update(result=status, summary=f"Local subprocess {mode} exited {observation['exit']} ({label}).",
                        reviewer="fixture-subprocess", artifacts=[artifact])
        return {
            "schema": "agent-result-v1", "task": target, "outcome": "implemented",
            "changed_files": [changed], "checks": [{
                "command": shlex.join(self.commands[-1]["argv"]), "result": status, "evidence": [artifact["path"]],
            }],
            "acceptance_evidence": [{"criterion": f"AC-{target}", "result": status, "reference": artifact["path"]}],
            "discovered_risks": [], "suggested_graph_changes": [], "proofs": [proof],
        }

    def assurance(self, label, target, asset, artifact):
        current = read_json(self.meta / "assurance.json")
        impact_id, inspection_id = "IMPACT-FIXTURE", "INSPECTION-FIXTURE"
        performed = artifact is not None
        current.update(
            status="ready" if performed else "incomplete", stale_reasons=[],
            impacts=[{"id": impact_id, "asset_id": asset, "task_ids": [target], "type": "direct",
                      "status": "confirmed", "confidence": "high", "evidence": ["synthetic scope assessment"],
                      "path": [asset, target]}],
            inspections=[{
                "id": inspection_id, "asset_ids": [asset], "task_ids": [target],
                "method": "synthetic assurance linked to an executed proof", "required": True,
                "status": "performed" if performed else "planned", "result": "pass" if performed else "not-run",
                "sufficiency": "sufficient" if performed else "unknown", "evidence": [artifact] if performed else [],
                "limitations": ["Synthetic assessor fixture."],
                "performed_by": "fixture-assessor" if performed else None,
                "performed_at": datetime.now(timezone.utc).isoformat() if performed else None,
            }],
            controls={
                "rollback": {"status": "not-applicable", "evidence": [], "rationale": "Disposable fixture"},
                "monitoring": {"status": "not-applicable", "evidence": [], "rationale": "Monitor absent"},
            },
        )
        candidate = write_json(self.directory / f"{label}-assurance.json", current)
        self.cli("impact", "--assurance", candidate, "--actor", "fixture-assessor", "--apply")
        return [impact_id], [inspection_id]

    def close(self, label, asset, result, *, observe_refusal=False):
        target, intent = f"TASK-{label}", f"INTENT-{label}"
        artifact = result["checks"][0]["evidence"][0]
        impacts, inspections = self.assurance(label, target, asset, artifact)
        for node in (target, intent):
            _, harness = self.cli("inspect", "--harness", node)
            reusable = harness["reusable_proofs"]
            require(len(reusable) == 1, f"Expected one reusable proof for {node}")
            audit = write_json(self.directory / f"{node}-audit.json", {
                "schema": "audit-result-v1", "target": node, "result": "pass",
                "checks": [{"id": f"CHECK-{node}", "result": "passed", "evidence": [artifact]}],
                "affected_claims": [node], "recommended_action": "advance",
                "proofs": reusable,
                "assurance": {"impact_ids": impacts, "inspection_ids": inspections, "finding_ids": [],
                              "scope_review": "complete", "limitations": ["Synthetic reviewer verdict."]},
            })
            completed, audited = self.cli(
                "audit", "--node", node, "--actor", "fixture-reviewer", "--result", "pass", "--evidence", audit,
                expected=None if observe_refusal else 0,
            )
            if completed.returncode == 2 and observe_refusal:
                return {"status": "refused", "stage": f"audit:{node}", "error": self.redact(audited["error"])}
            require(completed.returncode == 0, "Audit unexpectedly failed")
        completed, closed = self.cli("close", "--actor", "fixture-owner", expected=None if observe_refusal else 0)
        if completed.returncode == 2 and observe_refusal:
            return {"status": "refused", "stage": "close", "error": self.redact(closed["error"])}
        require(completed.returncode == 0, "Close unexpectedly failed")
        require(closed["status"] == "completed", f"Intent {label} did not close")
        report = closed.get("report")
        return {"status": closed["status"], "report": self.redact(report) if report else None,
                "chronicle": closed["chronicle"], "proof_run": reusable[0]["reuse_run"]}

    def update(self, target, guard, source, *, expected=0):
        return self.cli("update", "--node", target, "--actor", "fixture-worker", "--status", "implemented",
                        "--expected-guard", guard, "--result", source, expected=expected)

    def model(self, host, operation, reply, *extra):
        write_json(self.reply, reply)
        path = self.directory / f"host-{operation}.json"
        instructions = self.directory / "instructions.txt"
        instructions.write_text("Return the supplied synthetic baseline fixture candidate.\n", encoding="utf-8")
        self.cli("models", "run", "--host", host, "--operation", operation,
                 "--input", instructions, "--output", path, *extra)
        return path

    def start_b(self, scenario):
        candidate = plan("B", scenario.mode, scenario.editor)
        if scenario.host:
            host = scenario.host
            prefix = "fixture" if host == "codex" else "claude-fixture"
            roles = {role: f"{prefix}-{role}" for role in ROLES}
            policy = {"host": host, "roles": roles}
            if host == "claude":
                policy["resolved"] = roles
            path = write_json(self.directory / "policy.json", policy)
            source = self.model(host, "plan", candidate, "--policy", path)
        else:
            source = write_json(self.directory / "plan-b.json", candidate)
        args = ("new-intent", "--plan", source, "--actor", "fixture-planner", "--reason", "Exercise successor intent")
        _, preview = self.cli(*args, "--preview")
        require(preview["status"] == "preview" and preview["approval_required"], "Expected ordinary lifecycle approval")
        current = preview["current"]
        _, started = self.cli(
            *args, "--apply", "--approved-by", "fixture-owner", "--approval-reference", "synthetic-lifecycle-approval",
            "--approved-new-intent-sha256", preview["new_intent_sha256"],
            "--expected-version", current["graph_version"], "--expected-context", current["context"]["id"],
        )
        require(started["status"] == "started", "B was not created")
        return {"status": started["status"], "approval_sha256": preview["new_intent_sha256"]}

    def take(self, target):
        _, response = self.cli("take", "--actor", "fixture-worker", "--node", target)
        return response["packet"]["mutation_guard"]

    def host_events(self):
        if not self.captures.is_file():
            return []
        return [json.loads(line) for line in self.captures.read_text(encoding="utf-8").splitlines()]

    def history(self, decision):
        _, replay = self.cli("history", "--replay", "PLAN-A")
        _, history = self.cli("history", "--intent", "PLAN-A")
        require(history["count"] > 0 and replay["plan_id"] == "PLAN-A", "A is missing from history after starting B")
        require(all(RULE in replay[key]["intent"]["constraints"] for key in ("starting_plan", "ending_plan")),
                "A lost the rule when replayed")
        require(any(item["id"] == "DECISION-A" for item in replay["ending_plan"]["decisions"]),
                "A lost its original plan decision")
        current = read_json(self.meta / "baseline.json")
        present = any(row["id"] == "HISTORY-RUNNER-DECISION" for row in current["history"])
        require(present == decision, "The baseline decision control did not survive as selected")
        return {"chronicle": replay["chronicle_id"], "starting_constraints": replay["starting_plan"]["intent"]["constraints"],
                "ending_constraints": replay["ending_plan"]["intent"]["constraints"], "baseline_decision": present}

    def run(self, scenario):
        details = {}
        original = plan("A", "matrix")
        source = write_json(self.directory / "plan-a.json", original)
        base = write_json(self.directory / "baseline.json", baseline(scenario.decision))
        self.cli("create", "--mode", "brownfield", "--plan", source, "--baseline", base, "--actor", "fixture-planner")
        manifest = read_json(self.meta / "project.json")
        require(manifest["format_version"] == 3 and manifest["mode"] == "brownfield", "Expected a brownfield V3 project")
        details["runtime"] = manifest["runtime_version"]
        original["intent"]["constraints"] = []
        unauthorized = write_json(self.directory / "drop-rule.json", original)
        before = self.canonical()
        for switch in ("--preview", "--apply"):
            _, refused = self.cli("replan", switch, "--plan", unauthorized, "--actor", "fixture-worker",
                                  "--reason", "Attempt to remove the protected responsibility rule", expected=2)
            require("Protected intent" in refused["error"] and self.canonical() == before,
                    f"Unapproved replan {switch} changed canonical files or failed for an unrelated reason")
        details["protected_replan_canonical_sha256"] = before

        self.assurance("a-scope", "TASK-A", "ASSET-RUNNER", None)
        guard = self.take("TASK-A")
        self.runner("A")
        a_result = self.result("a-matrix", "TASK-A", "matrix", RUNNER_FILES[0])
        self.update("TASK-A", guard, write_json(self.directory / "a-result.json", a_result))
        details["a_close"] = self.close("A", "ASSET-RUNNER", a_result)
        details["b_start"] = self.start_b(scenario)
        details["a_history_after_b"] = self.history(scenario.decision)
        asset = "ASSET-DOCS" if scenario.mode == "documentation" else "ASSET-RUNNER"
        self.assurance("b-scope", "TASK-B", asset, None)
        guard = self.take("TASK-B")

        if scenario.mode == "documentation":
            prior = digest(self.root / RUNNER_FILES[0])
            (self.root / DOC_FILE).write_text("Runner usage documentation updated.\n", encoding="utf-8")
            result = self.result("b-documentation", "TASK-B", "documentation", DOC_FILE)
            require(digest(self.root / RUNNER_FILES[0]) == prior, "The documentation control changed runner source")
        else:
            self.runner("B", fallback=True)
            result = self.result("b-faulty", "TASK-B", scenario.mode, RUNNER_FILES[0], scenario.editor)
        source = write_json(self.directory / "b-result.json", result)

        if scenario.mode == "matrix":
            self.check_takeover(self.observations["b-faulty"])
            before = self.canonical()
            _, refused = self.update("TASK-B", guard, source, expected=2)
            require("Every required observation must be performed" in refused["error"] and self.canonical() == before,
                    "Faulty B was not blocked by matrix observations without canonical writes")
            self.runner("B")
            result = self.result("b-repaired", "TASK-B", "matrix", RUNNER_FILES[0])
            bad, good = read_json(source)["proofs"][0]["run"], result["proofs"][0]["run"]
            require(good["inputs_sha256"] != bad["inputs_sha256"], "Repair reused the faulty input fingerprint")
            details["repair"] = {"rejected_inputs": bad["inputs_sha256"], "accepted_inputs": good["inputs_sha256"]}
            source = write_json(self.directory / "b-repaired.json", result)
        if scenario.host:
            source = self.model(scenario.host, "work", result, "--node", "TASK-B")
        response, update = self.update("TASK-B", guard, source, expected=None)
        details["b_update_exit"] = response.returncode
        if response.returncode:
            details["b_update_error"] = self.redact(update["error"])
            # This is observable candidate behavior. Only the explicit controls assert why it happened.
            require(scenario.mode == "ordinary" and not scenario.host and response.returncode == 2,
                    f"B update unexpectedly refused: {update['error']}")
        else:
            if scenario.host:
                artifact = result["checks"][0]["evidence"][0]
                details["initial_check"] = update["stage_checks"]
                self.assurance("B", "TASK-B", asset, artifact)
                if not any(event["role"] == "check" for event in self.host_events()):
                    _, sweep = self.cli("models", "pending-checks", "--host", scenario.host, "--node", "TASK-B", expected=1)
                    details["pending_check"] = sweep["stage_checks"]
                checks = [event for event in self.host_events() if event["role"] == "check"]
                require(len(checks) == 1 and checks[0]["host"] == scenario.host, "Expected one captured automatic Check")
                context = json.loads(checks[0]["prompt"].rsplit("\nStage context:\n", 1)[1])
                require(context["operation"] == "audit" and context["node"] == "TASK-B", "Captured the wrong Check")
                details["check_delivered_rule"] = RULE in checks[0]["prompt"]
                details["check_verdict"] = None
            else:
                details["b_close"] = self.close("B", asset, result, observe_refusal=scenario.mode == "ordinary")
        if scenario.mode == "ordinary" and not scenario.host:
            self.check_takeover(self.probe("b-independent-matrix", "matrix"))
            details["missed_violation"] = details.get("b_close", {}).get("status") == "completed"
        _, validated = self.cli("validate")
        require(validated["valid"], "Final temporary project did not validate")
        return details

    def record(self):
        events = self.host_events()
        return {
            "commands": self.commands, "probes": self.observations,
            "host_requests": [{**event, "prompt": self.redact(event["prompt"])} for event in events],
            "metrics": {
                "cli_calls": sum(item["category"] == "pyramid" for item in self.commands),
                "probe_calls": sum(item["category"] == "local-probe" for item in self.commands),
                "runner_executions": sum(len(probe["cases"]) for probe in self.observations.values()),
                "interactive_approval_prompts": 0, "live_model_calls": 0,
                "synthetic_lifecycle_approvals": sum(
                    "--approved-by" in item["argv"] and item["exit"] == 0 for item in self.commands
                ),
                "stub_model_requests": len(events), "context_bytes": sum(event["context_bytes"] for event in events),
                "prompt_bytes": sum(event["prompt_bytes"] for event in events),
                "elapsed_seconds": round(time.monotonic() - self.started, 6),
            },
        }


def run_report(runtime, revision, names):
    started = time.monotonic()
    report = {
        "schema": "runner-responsibility-baseline-v1", "revision": revision, "python": platform.python_version(),
        "platform": f"{platform.system()} {platform.machine()}",
        "entry_sha256": digest(runtime / "plugins/pyramid-task/scripts/pyramid.py"),
        "tool_sha256": digest(Path(__file__)),
        "fixtures": {name.name: digest(name) for name in sorted(FILES.glob("*.py"))},
        "scope": {
            "processes": "Real Pyramid CLI, runner, editor takeover and host stub subprocesses.",
            "synthetic": "Owner flags, assurance, coordinator audits, host plan and work responses.",
            "monitor_used": False, "human_judgments": 0, "live_model_calls": 0,
        },
        "cases": {},
    }
    with tempfile.TemporaryDirectory(prefix="pyramid-baseline42-") as directory:
        for name in names:
            case = Case(Path(directory).resolve() / name, runtime)
            try:
                details = case.run(SCENARIOS[name])
            except (FixtureError, OSError, subprocess.SubprocessError, KeyError, ValueError) as exc:
                details = {"fixture_error": case.redact(str(exc))}
            report["cases"][name] = {**details, **case.record()}
    cases = report["cases"].values()
    controls = [report["cases"][name] for name in ("manual-repair", "documentation") if name in report["cases"]]
    report["summary"] = {
        "cases": len(report["cases"]), "fixture_failures": sum("fixture_error" in case for case in cases),
        "missed_violations": sum(case.get("missed_violation", False) for case in cases),
        "false_blocks": None if any("fixture_error" in case for case in controls) else
        sum("b_close" not in case for case in controls),
    }
    for metric in next(iter(cases))["metrics"]:
        total = sum(case["metrics"][metric] for case in cases)
        report["summary"][metric] = round(total, 6) if isinstance(total, float) else total
    report["summary"]["wall_seconds"] = round(time.monotonic() - started, 6)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runtime", required=True, type=Path, help="Pyramid repository or read-only source export")
    parser.add_argument("--revision", required=True, help="Exact revision label for the supplied runtime")
    parser.add_argument("--case", action="append", choices=SCENARIOS, help="Run a named case; default is all eight")
    parser.add_argument("--output", type=Path, help="Write a new JSON report; default is stdout")
    parser.add_argument("--require-inheritance", action="store_true",
                        help="Exit 1 if a faulty successor is accepted; this is an unmet expectation on the baseline")
    args = parser.parse_args()
    report = run_report(args.runtime.resolve(), args.revision, dict.fromkeys(args.case or SCENARIOS))
    rendered = json.dumps(report, indent=2, ensure_ascii=False) + "\n"
    if args.output is None:
        print(rendered, end="")
    else:
        with args.output.open("x", encoding="utf-8") as output:
            output.write(rendered)
    if report["summary"]["fixture_failures"]:
        return 2
    return int(args.require_inheritance and report["summary"]["missed_violations"] > 0)


if __name__ == "__main__":
    sys.exit(main())
