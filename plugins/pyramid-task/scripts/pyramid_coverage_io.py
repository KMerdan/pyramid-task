"""Read verified event evidence without invoking the approved coverage command."""
from __future__ import annotations

import re

from pyramid_coverage_inputs import candidate
from pyramid_coverage_planning import _verify_base, repository_coverage_blockers
from pyramid_coverage_policy import coverage_applies
from pyramid_coverage_reports import result_reason
from pyramid_errors import PyramidError
from pyramid_files import load_json
from pyramid_state import canonical_sha256

WRITER = "pyramid-coverage-v1"
UNKNOWN = {"writer": None, "verdict": None, "evidence_ref": None}
PASSING = {"passed", "no_applicable_lines"}


def decision(status, verdict):
    return {"writer": WRITER, "verdict": verdict, "evidence_ref": status["current"]["evidence_ref"]}


def _events(paths, plan, state):
    """Use committed records only. A new reader cannot certify an older writer."""
    record = history = None
    applicable = {node["id"] for node in plan["nodes"] if coverage_applies(plan, node)}
    for path in paths["events"].glob("*.json"):
        event = load_json(path)
        if event.get("plan_id") != plan["plan_id"] or event["graph_version"] > state["graph_version"]:
            continue
        kind = event["type"]
        if kind == "coverage.collected":
            if not record or event["graph_version"] > record["graph_version"]:
                record = event
        elif kind == "plan.completed" or (kind in ("audit.pass", "audit.fail") and event["node"] in applicable):
            if not history or event["graph_version"] > history["graph_version"]:
                history = event
    previous = history["payload"].get("line_coverage") if history else None
    historical = UNKNOWN.copy()
    if isinstance(previous, dict) and previous.get("writer") == WRITER:
        ref = previous.get("evidence_ref")
        verdict = "fail" if history["type"] == "audit.fail" else "pass"
        if (previous.get("verdict") == verdict
                and ((verdict == "fail" and ref is None)
                     or (isinstance(ref, str) and re.fullmatch("sha256:[0-9a-f]{64}", ref)))):
            historical = dict(writer=WRITER, verdict=verdict, evidence_ref=ref)
    return (record["payload"].get("coverage_evidence") if record else None), historical


def _reason(root, gate, record, current):
    if record is None:
        return "missing"
    if not isinstance(record, dict) or record.get("schema") != WRITER:
        return "invalid"
    current["evidence_ref"] = "sha256:" + canonical_sha256(record)
    if record["policy_sha256"] != canonical_sha256(gate) or record["base"] != gate.get("base"):
        return "stale"
    if gate.get("base"):
        try:
            _verify_base(root, gate["base"])
        except PyramidError:
            return "baseline_unavailable"
    if record["inputs_sha256"] != candidate(root, gate)[0]:
        return "stale"
    if record["reason"] == "stale":
        return "stale"
    reason = result_reason(gate, record)
    if reason != record["reason"]:
        return "invalid"
    if reason in PASSING:
        if (any(not isinstance(record[key], str) or not re.fullmatch("[0-9a-f]{64}", record[key])
                for key in ("report_sha256", "junit_sha256"))
                or any(type(v) is not int or v < 0 for v in (record["command_exit"], *record["tests"].values(),
                    record["covered"], record["total"], record["project_total"]))
                or not record["covered"] <= record["total"] <= record["project_total"]
                or (gate["scope"] == "project" and record["total"] != record["project_total"])):
            return "invalid"
    current.update(covered=record["covered"], total=record["total"])
    return reason


def coverage_status(paths, plan, state, *, policy_blockers=None):
    """Read-only projection for a loaded, head-validated project. No lock or implicit collection."""
    root = paths["root"]
    if policy_blockers is None:
        policy_blockers = repository_coverage_blockers(root, plan)
    gate = plan.get("coverage_gate")
    choice = "off" if gate == "off" else "unspecified"
    current = dict(valid=None, reason=choice, covered=None, total=None, evidence_ref=None)
    status = dict(schema="pyramid-coverage-status-v1", applicability=choice, scope=None, minimum=None,
                  current=current, historical=UNKNOWN.copy())
    if policy_blockers:
        status["applicability"] = "required"
        current.update(valid=False, reason="policy_mismatch")
    if isinstance(gate, dict):
        status.update(applicability="required", scope=gate["scope"], minimum=gate["minimum"])
        try:
            record, status["historical"] = _events(paths, plan, state)
            if not policy_blockers:
                reason = _reason(root, gate, record, current)
                current.update(valid=reason in PASSING, reason=reason)
        except (OSError, PyramidError, KeyError, TypeError, ValueError, RecursionError):
            current.update(valid=False, reason="invalid")
    return status
