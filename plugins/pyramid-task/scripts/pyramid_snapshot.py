"""Allowlisted, bounded observer values. No raw query, event or error leaves this boundary."""
from __future__ import annotations

import re

from pyramid_state import canonical_sha256
from pyramid_worker_usage import FIELDS, MAX_TOTAL, SCAN_LIMIT, SOURCE, valid_counts

SCHEMA = "pyramid-snapshot-v1"
ROW_LIMIT = 16
MAX_BYTES = 65536
EVENT_TYPES = {
    "plan.created", "plan.replanned", "plan.archived", "plan.restored", "plan.completed",
    "plan.models-reselected", "rule.exception-granted", "rule.exception-revoked",
    "task.taken", "task.reclaimed-expired", "task.paused", "task.resumed", "task.amended",
    "task.reopened", "task.expanded", "task.implemented", "task.blocked", "task.at-risk",
    "task.clear", "task.release", "audit.pending", "audit.pass", "audit.fail",
    "assurance.baseline-assessed", "assurance.impact-updated", "coverage.collected",
}
COVERAGE_REASONS = {
    "off", "unspecified", "policy_mismatch", "missing", "invalid", "stale", "baseline_unavailable",
    "command_failed", "tests_failed", "tests_skipped", "incomplete", "empty", "below_minimum",
    "no_applicable_lines", "passed",
}


class Unsupported(ValueError):
    """Unrecognized producer data must never become a valid observation."""


def require(condition):
    if not condition:
        raise Unsupported()


def pick(record, *fields):
    return {key: record[key] for key in fields}


def count(value):
    return type(value) is int and value >= 0


def producer_fields(record, *keys):
    require(isinstance(record, dict) and all(key in record for key in keys))
    return pick(record, *keys)


def coverage_view(plan, status, floor_blocked):
    gate = plan.get("coverage_gate")
    applicable = "required" if floor_blocked or isinstance(gate, dict) else "off" if gate == "off" else "unspecified"
    policy = gate if isinstance(gate, dict) else {}
    result = dict(applicability=applicable, scope=policy.get("scope"), minimum=policy.get("minimum"),
                  repository_blocked=floor_blocked)
    if "line_coverage" not in status:
        return dict(result, current=dict(valid=None, reason="unsupported", evidence_ref=None,
                                         covered=None, total=None),
                    historical=dict(verdict=None, writer=None, evidence_ref=None))
    data = status["line_coverage"]
    require(isinstance(data, dict) and data.get("schema") == "pyramid-coverage-status-v1"
            and all(key in data and data[key] == result[key] for key in ("applicability", "scope", "minimum"))
            and type(data["minimum"]) is type(result["minimum"]))
    current = producer_fields(data.get("current"), "valid", "reason", "evidence_ref", "covered", "total")
    historical = producer_fields(data.get("historical"), "verdict", "writer", "evidence_ref")
    for item in (current, historical):
        ref = item["evidence_ref"]
        require(ref is None or (isinstance(ref, str) and re.fullmatch(r"sha256:[0-9a-f]{64}", ref)))
    if historical["writer"] is None:
        require(historical["verdict"] is None and historical["evidence_ref"] is None)
    else:
        require(historical["writer"] == "pyramid-coverage-v1" and historical["verdict"] in ("pass", "fail")
                and (historical["verdict"] == "fail" or historical["evidence_ref"]))

    valid, reason = current["valid"], current["reason"]
    covered, total = current["covered"], current["total"]
    require(isinstance(reason, str) and reason in COVERAGE_REASONS
            and all(n is None or count(n) for n in (covered, total)))
    if applicable == "required":
        require(type(valid) is bool and reason not in ("off", "unspecified")
                and valid == (reason in ("passed", "no_applicable_lines")))
    else:
        require(valid is None and reason == applicable and current["evidence_ref"] is None
                and covered is None and total is None and historical["writer"] is None)
    if floor_blocked:
        require(reason in ("policy_mismatch", "invalid"))
    if valid:
        require(current["evidence_ref"] and count(covered) and count(total) and covered <= total)
        if reason == "no_applicable_lines":
            require(result["scope"] == "changed" and total == 0)
        else:
            require(total > 0 and covered * 100 >= result["minimum"] * total)
    return dict(result, current=current, historical=historical)


def activity_view(data):
    if data is None:
        return dict(status="unsupported", attempt_count=None, result_count=None,
                    unlinked_count=None, truncated=False)
    result = producer_fields(data, "status", "attempt_count", "result_count", "unlinked_count", "truncated")
    status = result["status"]
    attempts, results, unlinked = result["attempt_count"], result["result_count"], result["unlinked_count"]
    require(data.get("schema") == "pyramid-model-activity-v1"
            and isinstance(data.get("plan_ref"), str) and re.fullmatch(r"[a-f0-9]{64}", data["plan_ref"])
            and status in ("available", "empty", "partial", "unavailable")
            and (attempts is None if status == "unavailable" else count(attempts))
            and count(results) and count(unlinked) and unlinked <= results
            and type(result["truncated"]) is bool)
    if status == "empty":
        require(not (attempts or results or result["truncated"]))
    elif status == "available":
        require((attempts or results) and not unlinked)
    if "worker_usage" in data:
        usage = producer_fields(data["worker_usage"], "source", "turns", *FIELDS)
        require(status in ("available", "partial") and usage["source"] == SOURCE
                and count(usage["turns"]) and 1 <= usage["turns"] <= min(attempts, SCAN_LIMIT)
                and valid_counts(usage, MAX_TOTAL))
        result["worker_usage"] = usage
    return result


def project(status, parallel, continuation, proofs, coverage, activity, evidence_revision, *,
            unknown_checkpoints=()):
    omitted = {}

    def rows(key, items):
        if len(items) > ROW_LIMIT:
            omitted[key] = len(items) - ROW_LIMIT
        return items[:ROW_LIMIT]

    summary = pick(status, "intent", "outcome", "lifecycle", "verification_mode")
    summary["progress"] = pick(status["progress"], "executable", "implemented", "primary",
                               "verified", "gates", "passed_gates")
    for name in ("ready", "working", "paused", "blocked"):
        summary[name] = rows(name, status[name])
    summary["gates"] = [pick(g, "id", "verification") for g in rows("gates", status["gates"])]
    focus = status["focus"]
    readiness = dict(closure_ready=status["closure_ready"], closure_blockers=len(status["closure_blockers"]),
                     focus=None if not focus else dict(target=focus["target"], ready=focus["ready"],
                                                       blockers=len(focus["blockers"]),
                                                       refresh_inspections=len(focus["refresh_inspection_ids"])))
    frontier = pick(parallel, "max_agents", "candidate_count", "parallel_task_count")
    frontier["groups"] = []
    for group in rows("groups", parallel["groups"]):
        # Never present an incomplete group as a safe parallel batch.
        if len(group["task_ids"]) > ROW_LIMIT:
            omitted["groups"] = omitted.get("groups", 0) + 1
            continue
        frontier["groups"].append(pick(group, "task_ids", "recommended_subagents", "isolation", "join_gate"))
    frontier["serial"] = [item["task"] for item in rows("serial", parallel["serial_tasks"])]
    revision = [continuation, unknown_checkpoints] if unknown_checkpoints else continuation
    revisions = dict(continuation=canonical_sha256(revision), evidence=evidence_revision,
                     activity=canonical_sha256(activity))
    visible = rows("continuation", continuation or [])
    if continuation is None or unknown_checkpoints:
        omitted["continuation"] = None
    if activity["status"] in ("partial", "unavailable") or activity["truncated"]:
        omitted["activity"] = None
    return dict(context=status["context"], status=summary, readiness=readiness, frontier=frontier,
                continuation=dict(authority="reference_only", nodes=visible),
                evidence=dict(proofs=rows("proofs", proofs), line_coverage=coverage),
                activity=activity, revisions=revisions, omitted=omitted)


class EventPage:
    """Bind a checkpoint to a validated event digest, worktree and plan generation."""

    def __init__(self, binding, after, limit):
        self.binding = binding
        self.after = after
        self.limit = limit
        self.cursor = after
        self.found = False
        self.more = False
        self.items = []
        self.tip = None

    def visit(self, event, digest):
        self.tip = (event, digest)
        if self.more:
            return
        token = "v1." + canonical_sha256([self.binding, digest])
        if self.after is None:
            self.cursor = token
        elif not self.found:
            self.found = token == self.after
        elif len(self.items) == self.limit:
            self.more = True
        else:
            require(event["schema"] == "pyramid-event-v1" and event["type"] in EVENT_TYPES
                    and re.fullmatch(r"CTX-[A-F0-9]{32}", event["context_id"])
                    and (event["node"] is None or re.fullmatch(r"[A-Z][A-Z0-9-]{0,127}", event["node"])))
            self.items.append(dict(pick(event, "graph_version", "plan_revision", "context_id", "type", "node"),
                                   sha256=digest, previous_sha256=event["previous_event_sha256"]))
            self.cursor = token
