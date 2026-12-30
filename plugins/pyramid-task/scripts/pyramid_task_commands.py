"""Complete task operations under the existing storage/publication protocol.

TaskPorts are immutable named bindings for existing reader/clock/compile seams.
Defaults use concrete lower modules; no facade import or global rebinding.
"""
from __future__ import annotations
import copy
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable
from pyramid_errors import PyramidError
from pyramid_coverage_io import coverage_status, decision
from pyramid_coverage_planning import repository_coverage_blockers
import pyramid_submission_scope as submission_scope
from pyramid_audit_rules import examine
from pyramid_rule_scope import claim_inputs, has_mandatory, observe_changes
import pyramid_rule_gate as rules
from pyramid_check_holds import audit_binding, locate
from pyramid_model_receipts import verified_run
from pyramid_stage_runner import checks_after_commit
from pyramid_stage_context import DEFAULT_CONTEXT_BYTES
from pyramid_files import project_paths, project_lock, load_json, write_json, utc_now, parse_time, _handoff_identifier
from pyramid_storage import load_project, load_assurance_bundle, implementation_frontier, commit_event
from pyramid_publication import compile_project, _compile_project_locked
from pyramid_state import (require_active, check_expected_guard, check_expected_version, task_mutation_guard,
    audit_mutation_guard, canonical_sha256, context_identity, lifecycle_status, lifecycle_state,
    invalidate_dependent_claims as invalidate_claim_values)
from pyramid_graph import node_map, availability, EXECUTABLE_KINDS, start_blockers
from pyramid_handoff import _validate_handoff_draft, _handoff_record_errors, _handoff_path, _handoff_markdown
from pyramid_handoff_io import _handoff_fingerprint, _handoff_drift
from pyramid_change_io import (_record_scope_drift, _invalidate_inspections_for_actual_change,
    _invalidate_assurance_for_change)
from pyramid_changes import _path_matches
from pyramid_results import RESERVED_RULE_FIELDS, RESERVED_TRUST_FIELDS, _validate_agent_result
from pyramid_proof_io import _normalize_proofs
from pyramid_probe_spec import has_probes, spec_lint, work_spec_errors
from pyramid_amendment import prepare_amendment
from pyramid_parallel import _task_scopes, _scope_is_broad_or_external
from pyramid_assurance_rules import asset_ids_for_file
from pyramid_validation import validate_plan
from pyramid_verification import VerificationError, validate_amendment_inputs


@dataclass(frozen=True)
class TaskPorts:
    read_project: Callable
    compile_project: Callable
    compile_locked: Callable
    clock: Callable
    date_type: type
    commit: Callable
    handoff_id: Callable
    record_drift: Callable
    invalidate_claims: Callable
    parse_time: Callable


def _invalidate_claims(plan, state, origin, reason):
    return invalidate_claim_values(plan, state, origin, reason, timestamp=utc_now())


def default_ports() -> TaskPorts:
    return TaskPorts(load_project, compile_project, _compile_project_locked, utc_now,
                     datetime, commit_event, _handoff_identifier, _record_scope_drift,
                     _invalidate_claims, parse_time)


def take_task(
    project: str | Path,
    actor: str,
    nid: str | None = None,
    take_next: bool = False,
    lease_minutes: int = 120,
    expected_version: int | dict[str, Any] | None = None,
    expected_guard: str | None = None,
    *,
    scope_check: bool = False,
    ports: TaskPorts | None = None,
) -> dict[str, Any]:
    ports = ports or default_ports()
    paths = project_paths(project)
    with project_lock(paths):
        paths, plan, state = ports.read_project(project)
        require_active(state, "take work")
        nodes = node_map(plan)
        if take_next:
            ready = [node for node in plan["nodes"] if availability(plan, state, node) in {"ready", "needs-rework"}]
            ready.sort(key=lambda item: (availability(plan, state, item) != "needs-rework", item["wave"], item["level"], item["id"]))
            if not ready:
                raise PyramidError("No ready executable task is available")
            nid = ready[0]["id"]
            if has_probes(plan) or has_mandatory(plan, state):
                from pyramid_probe_gate import dispatch_errors
                # Fall through to the precise first blocker if none are current.
                nid = next((candidate["id"] for candidate in ready
                            if not dispatch_errors(paths, plan, state, candidate)), nid)
        if not nid or nid not in nodes:
            raise PyramidError(f"Unknown node: {nid}")
        _, baseline, assurance = load_assurance_bundle(paths, plan)
        if expected_guard is not None:
            check_expected_guard(
                task_mutation_guard(plan, state, nid, baseline, assurance),
                expected_guard,
                "task",
            )
        else:
            check_expected_version(plan, state, expected_version)
        node = nodes[nid]
        item = state["nodes"][nid]
        expired = item["execution"] == "working" and ports.parse_time(item.get("lease_expires_at")) and ports.parse_time(item.get("lease_expires_at")) <= ports.date_type.now(timezone.utc)
        current_availability = "ready" if expired else availability(plan, state, node)
        if current_availability not in {"ready", "needs-rework"}:
            raise PyramidError(f"{nid} is {current_availability}, not ready or awaiting rework")
        if has_probes(plan) or has_mandatory(plan, state):
            from pyramid_probe_gate import require_current_dependencies
            require_current_dependencies(paths, plan, state, node)
        if scope_check:
            submission_scope.reserve(paths, plan, nid)
        before = copy.deepcopy(item)
        claim_inputs(paths["root"], plan, state, item)
        item["work_origin"] = (
            item["execution"]
            if item["execution"] in {"planned", "needs-rework"}
            else item.get("work_origin") or "planned"
        )
        item["execution"] = "working"
        item["owner"] = actor
        item["lease_expires_at"] = (ports.date_type.now(timezone.utc) + timedelta(minutes=lease_minutes)).isoformat().replace("+00:00", "Z")
        item["health"] = "clear"
        item["blocker"] = None
        item["updated_at"] = ports.clock()
        event = ports.commit(
            paths,
            state,
            actor=actor,
            event_type="task.taken" if not expired else "task.reclaimed-expired",
            node=nid,
            before=before,
            after=copy.deepcopy(item),
            payload={"lease_minutes": lease_minutes},
        )
    ports.compile_project(project)
    paths, plan, state = ports.read_project(project)
    _, baseline, assurance = load_assurance_bundle(paths, plan)
    frontier = implementation_frontier(paths)
    return {
        "status": "taken",
        "event": event,
        "packet": rules.packet(paths["root"], plan, state, nid, baseline, assurance, frontier),
    }


def pause_task(
    project: str | Path,
    nid: str,
    actor: str,
    reason: str,
    handoff_path: str | Path,
    *,
    mode: str = "hold",
    resume_minutes: int = 60,
    expected_version: int | dict[str, Any] | None = None,
    expected_guard: str | None = None,
    ports: TaskPorts | None = None,
) -> dict[str, Any]:
    """Pause an owned task and persist a complete, immutable continuation record."""
    ports = ports or default_ports()
    if mode not in {"hold", "handoff"}:
        raise PyramidError("pause mode must be hold or handoff")
    if not reason.strip():
        raise PyramidError("pause requires a non-empty reason")
    if mode == "hold" and resume_minutes < 1:
        raise PyramidError("resume-minutes must be positive for a hold pause")
    draft = load_json(Path(handoff_path).expanduser().resolve())
    draft_errors = _validate_handoff_draft(draft)
    if draft_errors:
        raise PyramidError("Invalid handoff draft:\n- " + "\n- ".join(draft_errors))
    paths = project_paths(project)
    with project_lock(paths):
        paths, plan, state = ports.read_project(project)
        require_active(state, "pause work")
        nodes = node_map(plan)
        if nid not in nodes:
            raise PyramidError(f"Unknown node: {nid}")
        _, baseline, assurance = load_assurance_bundle(paths, plan)
        if expected_guard is not None:
            check_expected_guard(
                task_mutation_guard(plan, state, nid, baseline, assurance),
                expected_guard,
                "task",
            )
        else:
            check_expected_version(plan, state, expected_version)
        node = nodes[nid]
        item = state["nodes"][nid]
        if node["kind"] not in EXECUTABLE_KINDS:
            raise PyramidError(f"{nid} is not an executable task")
        if item.get("execution") != "working" or item.get("owner") != actor:
            raise PyramidError(f"{actor} must hold an active lease for {nid} before pausing it")
        expires_at = ports.parse_time(item.get("lease_expires_at"))
        if expires_at is not None and expires_at <= ports.date_type.now(timezone.utc):
            raise PyramidError(f"{nid} has an expired lease and cannot be paused by its former owner")

        pause_time = ports.clock()
        deadline = (
            (ports.date_type.now(timezone.utc) + timedelta(minutes=resume_minutes)).isoformat().replace("+00:00", "Z")
            if mode == "hold"
            else None
        )
        handoff_id = ports.handoff_id(nid)
        handoff = {
            "schema": "pyramid-handoff-v1",
            "id": handoff_id,
            "plan_id": plan["plan_id"],
            "task": nid,
            "graph_version": state["graph_version"] + 1,
            "actor": actor,
            "pause_mode": mode,
            "reason": reason,
            "created_at": pause_time,
            "resume_deadline": deadline,
            "summary": draft["summary"].strip(),
            "progress": copy.deepcopy(draft["progress"]),
            "changed_files": copy.deepcopy(draft["changed_files"]),
            "changed_assets": copy.deepcopy(draft["changed_assets"]),
            "checks": copy.deepcopy(draft["checks"]),
            "decisions": copy.deepcopy(draft["decisions"]),
            "assumptions": copy.deepcopy(draft["assumptions"]),
            "blockers": copy.deepcopy(draft["blockers"]),
            "risks": copy.deepcopy(draft["risks"]),
            "next_steps": copy.deepcopy(draft["next_steps"]),
            "recommended_first_action": draft["recommended_first_action"].strip(),
            "context_references": copy.deepcopy(draft["context_references"]),
            "external_session_refs": copy.deepcopy(draft["external_session_refs"]),
            "running_resources": copy.deepcopy(draft["running_resources"]),
            "fingerprint": _handoff_fingerprint(paths),
        }
        handoff_errors = _handoff_record_errors(handoff, plan_id=plan["plan_id"], nid=nid)
        if handoff_errors:
            raise PyramidError("Generated handoff is invalid:\n- " + "\n- ".join(handoff_errors))
        handoff_json = _handoff_path(paths, handoff_id)
        handoff_markdown = handoff_json.with_suffix(".md")
        write_json(handoff_json, handoff)
        handoff_markdown.write_text(_handoff_markdown(handoff), encoding="utf-8")

        before = copy.deepcopy(item)
        item["execution"] = "paused"
        item["owner"] = actor if mode == "hold" else None
        item["lease_expires_at"] = deadline if mode == "hold" else None
        item["active_handoff_id"] = handoff_id
        item["paused_at"] = pause_time
        item["paused_by"] = actor
        item["pause_mode"] = mode
        item["resume_deadline"] = deadline
        item["last_handoff"] = {
            "id": handoff_id,
            "paused_at": pause_time,
            "paused_by": actor,
            "mode": mode,
            "resumed_at": None,
            "resumed_by": None,
        }
        item["updated_at"] = pause_time
        event = ports.commit(
            paths,
            state,
            actor=actor,
            event_type="task.paused",
            node=nid,
            before=before,
            after=copy.deepcopy(item),
            payload={
                "reason": reason,
                "mode": mode,
                "resume_deadline": deadline,
                "handoff_id": handoff_id,
                "handoff_path": str(handoff_json.relative_to(paths["root"])),
                "handoff_sha256": canonical_sha256(handoff),
            },
        )
    compiled = ports.compile_project(project)
    paths, plan, state = ports.read_project(project)
    _, baseline, assurance = load_assurance_bundle(paths, plan)
    frontier = implementation_frontier(paths)
    return {
        "status": "paused",
        "event": event,
        "packet": rules.packet(paths["root"], plan, state, nid, baseline, assurance, frontier),
        "handoff": {
            "id": handoff_id,
            "json": str(handoff_json),
            "markdown": str(handoff_markdown),
            "resume_deadline": deadline,
        },
        **compiled,
    }


def resume_task(
    project: str | Path,
    nid: str,
    actor: str,
    *,
    handoff_id: str | None = None,
    lease_minutes: int = 120,
    accept_stale: bool = False,
    takeover: bool = False,
    for_recovery: bool = False,
    expected_version: int | dict[str, Any] | None = None,
    ports: TaskPorts | None = None,
) -> dict[str, Any]:
    """Resume a paused task only after its recorded continuation context is checked."""
    ports = ports or default_ports()
    if lease_minutes < 1:
        raise PyramidError("lease-minutes must be positive")
    paths = project_paths(project)
    with project_lock(paths):
        paths, plan, state = ports.read_project(project)
        check_expected_version(plan, state, expected_version)
        require_active(state, "resume work")
        nodes = node_map(plan)
        if nid not in nodes:
            raise PyramidError(f"Unknown node: {nid}")
        item = state["nodes"][nid]
        if item.get("execution") != "paused":
            raise PyramidError(f"{nid} is not paused")
        active_handoff_id = item.get("active_handoff_id")
        if not isinstance(active_handoff_id, str):
            raise PyramidError(f"{nid} has no active handoff record")
        if handoff_id and handoff_id != active_handoff_id:
            raise PyramidError(f"{handoff_id} is not the active handoff for {nid}")
        handoff = load_json(_handoff_path(paths, active_handoff_id))
        errors = _handoff_record_errors(handoff, plan_id=plan["plan_id"], nid=nid)
        if errors:
            raise PyramidError("Invalid active handoff:\n- " + "\n- ".join(errors))

        mode = handoff.get("pause_mode")
        deadline = ports.parse_time(handoff.get("resume_deadline"))
        if mode == "hold" and actor != item.get("paused_by"):
            if deadline is None or deadline > ports.date_type.now(timezone.utc) or not takeover:
                raise PyramidError(
                    f"{nid} is held by {item.get('paused_by')}; only that actor may resume it before its deadline"
                )
        if item.get("health") == "blocked" and not for_recovery:
            raise PyramidError(
                f"{nid} is blocked; use --for-recovery to resume ownership for blocker resolution. "
                "Recovery preserves the blocker and all resume guards."
            )
        blocked_by = start_blockers(plan, state, nodes[nid])
        if blocked_by:
            raise PyramidError(f"{nid} cannot resume because dependencies are not verified: {', '.join(blocked_by)}")
        if has_probes(plan) or has_mandatory(plan, state):
            from pyramid_probe_gate import require_current_dependencies
            require_current_dependencies(paths, plan, state, nodes[nid])
        drift = _handoff_drift(paths, state, handoff)
        if drift and not accept_stale:
            return {
                "status": "stale-handoff",
                "task": nid,
                "handoff_id": active_handoff_id,
                "drift": drift,
                "next_action": "Review the changed graph or worktree, then resume with --accept-stale if the handoff remains safe.",
            }

        before = copy.deepcopy(item)
        resumed_at = ports.clock()
        item["execution"] = "working"
        item["owner"] = actor
        item["lease_expires_at"] = (
            ports.date_type.now(timezone.utc) + timedelta(minutes=lease_minutes)
        ).isoformat().replace("+00:00", "Z")
        item["active_handoff_id"] = None
        item["paused_at"] = None
        item["paused_by"] = None
        item["pause_mode"] = None
        item["resume_deadline"] = None
        item["last_handoff"] = {
            "id": active_handoff_id,
            "paused_at": handoff["created_at"],
            "paused_by": handoff["actor"],
            "mode": handoff["pause_mode"],
            "resumed_at": resumed_at,
            "resumed_by": actor,
            "accepted_stale_drift": drift,
        }
        item["updated_at"] = resumed_at
        event = ports.commit(
            paths,
            state,
            actor=actor,
            event_type="task.resumed",
            node=nid,
            before=before,
            after=copy.deepcopy(item),
            payload={
                "handoff_id": active_handoff_id,
                "handoff_sha256": canonical_sha256(handoff),
                "lease_minutes": lease_minutes,
                "takeover": takeover,
                "for_recovery": for_recovery,
                "accepted_stale_drift": drift,
            },
        )
    ports.compile_project(project)
    paths, plan, state = ports.read_project(project)
    _, baseline, assurance = load_assurance_bundle(paths, plan)
    frontier = implementation_frontier(paths)
    packet = rules.packet(paths["root"], plan, state, nid, baseline, assurance, frontier)
    packet["handoff"] = {
        "id": active_handoff_id,
        "path": str(_handoff_path(paths, active_handoff_id)),
        "summary": handoff["summary"],
        "progress": handoff["progress"],
        "changed_files": handoff["changed_files"],
        "changed_assets": handoff["changed_assets"],
        "assumptions": handoff["assumptions"],
        "checks": handoff["checks"],
        "decisions": handoff["decisions"],
        "blockers": handoff["blockers"],
        "risks": handoff["risks"],
        "next_steps": handoff["next_steps"],
        "recommended_first_action": handoff["recommended_first_action"],
        "context_references": handoff["context_references"],
        "external_session_refs": handoff["external_session_refs"],
        "running_resources": handoff["running_resources"],
        "accepted_stale_drift": drift,
    }
    return {"status": "resumed", "event": event, "packet": packet}


def update_task(
    project: str | Path,
    nid: str,
    actor: str,
    status: str,
    reason: str | None = None,
    result_path: str | Path | None = None,
    expected_version: int | dict[str, Any] | None = None,
    expected_guard: str | None = None,
    *,
    scope_check: bool = False,
    ports: TaskPorts | None = None,
    check_context_bytes: int = DEFAULT_CONTEXT_BYTES,
) -> dict[str, Any]:
    ports = ports or default_ports()
    if status not in {"implemented", "blocked", "at-risk", "clear", "release"}:
        raise PyramidError(f"Unsupported update status: {status}")
    paths = project_paths(project)
    result = load_json(Path(result_path).expanduser().resolve()) if result_path else None
    if isinstance(result, dict) and not RESERVED_RULE_FIELDS.isdisjoint(result):
        raise PyramidError("Only the runtime may record project rule decisions")
    with project_lock(paths):
        paths, plan, state = ports.read_project(project)
        require_active(state, "update work")
        if isinstance(result, dict) and not RESERVED_TRUST_FIELDS.isdisjoint(result) and has_probes(plan):
            raise PyramidError("Only the runtime may record trust decisions")
        nodes = node_map(plan)
        if nid not in nodes:
            raise PyramidError(f"Unknown node: {nid}")
        _, baseline, assurance = load_assurance_bundle(paths, plan)
        if expected_guard is not None:
            check_expected_guard(
                task_mutation_guard(plan, state, nid, baseline, assurance),
                expected_guard,
                "task",
            )
        else:
            check_expected_version(plan, state, expected_version)
        item = state["nodes"][nid]
        if item.get("execution") == "paused":
            raise PyramidError(f"{nid} is paused; resume it before recording an update")
        if item.get("owner") != actor:
            raise PyramidError(f"{actor} does not own {nid}")
        if has_probes(plan) and isinstance(result, dict):
            errors = work_spec_errors(result)
            if status == "implemented":
                errors.extend(spec_lint(plan))
            if errors:
                raise PyramidError("Invalid Execute submission: " + " ".join(errors))
        before = copy.deepcopy(item)
        scope_record = None
        if scope_check and status != "implemented":
            raise PyramidError("--scope-check requires implemented status")
        scope_drift: list[str] = []
        assurance_invalidated: list[str] = []
        stale_inspections: list[str] = []
        model_run = {}
        if status == "implemented":
            if item["execution"] != "working":
                raise PyramidError(f"{nid} must be working before it can be implemented")
            if result is None:
                raise PyramidError("implemented requires --result agent-result-v1 JSON")
            if "model_policy" in plan:
                guard = task_mutation_guard(plan, state, nid, baseline, assurance)
                model_run = verified_run(paths, plan, "work", result, nodes[nid], guard)
            result = _normalize_proofs(paths, plan, state, nid, result)
            errors = _validate_agent_result(result, nodes[nid])
            if errors:
                raise PyramidError("Invalid agent result:\n- " + "\n- ".join(errors))
            scope_record = submission_scope.review(paths, plan, nodes[nid], result, scope_check)
            item.pop("rule_exceptions", None)
            item["execution"] = "implemented"
            item["verification"] = "pending"
            item["health"] = "clear"
            item["blocker"] = None
            item["owner"] = None
            item["lease_expires_at"] = None
            item["work_origin"] = None
            item["last_result"] = result
            observe_changes(paths["root"], plan, state, item)
            scope_drift, assurance_invalidated = ports.record_drift(
                paths, plan, state, nid, result, actor
            )
            stale_inspections = _invalidate_inspections_for_actual_change(
                paths, plan, nid, result, actor
            )
        elif status == "blocked":
            if not reason:
                raise PyramidError("blocked requires --reason")
            item["health"] = "blocked"
            item["blocker"] = reason
            item["last_result"] = result
        elif status == "at-risk":
            if not reason:
                raise PyramidError("at-risk requires --reason")
            item["health"] = "at-risk"
            item["blocker"] = reason
        elif status == "clear":
            item["health"] = "clear"
            item["blocker"] = None
        elif status == "release":
            if item["execution"] != "working":
                raise PyramidError(f"{nid} is not working")
            scope_record = submission_scope.review(paths, plan, nodes[nid], None, False)
            origin = item.get("work_origin") or "planned"
            item["execution"] = origin
            if origin == "needs-rework":
                item["verification"] = "failed"
                item["health"] = "at-risk"
                item["blocker"] = item.get("blocker") or "Rework was released before repair."
            else:
                item["verification"] = "unverified"
                item["health"] = "clear"
                item["blocker"] = None
            item["owner"] = None
            item["lease_expires_at"] = None
            item["work_origin"] = None
        item["updated_at"] = ports.clock()
        event = ports.commit(
            paths,
            state,
            actor=actor,
            event_type=f"task.{status}",
            node=nid,
            before=before,
            after=copy.deepcopy(item),
            payload={
                "reason": reason,
                **model_run,
                "result": result,
                "scope_drift": scope_drift,
                "assurance_invalidated": assurance_invalidated,
                "stale_inspections": stale_inspections,
            },
        )
        if scope_record is not None:
            submission_scope.retire(scope_record)
    ports.compile_project(project)
    paths, plan, state = ports.read_project(project)
    _, baseline, assurance = load_assurance_bundle(paths, plan)
    frontier = implementation_frontier(paths)
    response = {
        "status": status,
        "event": event,
        "packet": rules.packet(paths["root"], plan, state, nid, baseline, assurance, frontier),
        "scope_drift": scope_drift,
        "assurance_invalidated": assurance_invalidated,
        "stale_inspections": stale_inspections,
    }
    if model_run and status == "implemented":
        response["stage_checks"] = checks_after_commit(project, event, nid, check_context_bytes)
    return response


def audit_node(
    project: str | Path,
    nid: str,
    actor: str,
    result_value: str,
    evidence_path: str | Path,
    expected_version: int | dict[str, Any] | None = None,
    expected_guard: str | None = None,
    *,
    ports: TaskPorts | None = None,
) -> dict[str, Any]:
    ports = ports or default_ports()
    if result_value not in {"pass", "fail"}:
        raise PyramidError("audit result must be pass or fail")
    evidence = load_json(Path(evidence_path).expanduser().resolve())
    paths = project_paths(project)
    with project_lock(paths):
        paths, plan, state = ports.read_project(project)
        require_active(state, "record an audit")
        nodes = node_map(plan)
        if nid not in nodes:
            raise PyramidError(f"Unknown node: {nid}")
        _, baseline, assurance = load_assurance_bundle(paths, plan)
        frontier = implementation_frontier(paths)
        if expected_guard is not None:
            check_expected_guard(
                rules.guard(paths["root"], plan, state, nid,
                            audit_mutation_guard(plan, state, nid, baseline, assurance, frontier)),
                expected_guard,
                "audit",
            )
        else:
            check_expected_version(plan, state, expected_version)
        model_run = {}
        if "model_policy" in plan:
            binding = audit_binding(plan, state, nid, baseline, assurance, frontier, project=paths["root"])
            check = locate(paths, binding, plan=plan, state=state, frontier=frontier, older=())
            model_run = verified_run(paths, plan, "audit", evidence, nodes[nid], check.binding["guard"])
            receipt = next(check.receipts(model_run["model_run"]), None)
            if not receipt:
                if check.refused_legacy(model_run["model_run"]):
                    raise PyramidError(check.ledger.unproven(nid))
                raise PyramidError(f"{nid} has changed since this Check was sent, for example by a rework, another "
                                   "verdict or a restore. Run models run --operation audit with the current packet.")
            model_run["model_run"] = receipt
        submitted = evidence
        evidence, pending, lines = examine(paths, plan, state, nid, submitted, result_value,
                                           actor=actor, receipt=model_run.get("model_run"))
        item = state["nodes"][nid]
        if result_value == "pass" and has_probes(plan):
            from pyramid_probe_gate import upstream
            from pyramid_close_verify import verified_against
            from pyramid_verification import VerificationError
            accepted = evidence
            evidence = dict(accepted, upstream_verdicts=upstream(plan, state, nid))
            try:
                evidence["verified_against"] = verified_against(paths["root"], plan, state, nid, evidence)
            except VerificationError as exc:
                raise PyramidError(str(exc)) from exc
        if result_value == "pass" and "lean_acceptance" in plan:
            from pyramid_acceptance import applicability, verify
            scope = applicability(plan)
            if nid in scope["formal"]:
                model_run["lean_acceptance"] = verify(plan, paths["root"], state, nid, evidence)
            else:
                model_run["standard_acceptance"] = scope["standard"][nid]
        before = copy.deepcopy(item)
        if state.get("rules") and result_value == "pass":
            decisions = rules.check(paths["root"], plan, state, nid, receipt=model_run.get("model_run"))
            if decisions:
                item["rule_decisions"] = decisions
                model_run["rule_decisions"] = decisions
            else:
                item.pop("rule_decisions", None)
        elif state.get("rules"):
            # Keep failed execution IDs in the event even if the next attempt
            # replaces the current receipt. Never publish them as an approval.
            from pyramid_rule_scope import decisions as observed, targets
            outcomes = observed(paths["root"], plan, state, targets(plan, nid))
            if outcomes:
                model_run["rule_decisions"] = outcomes
        if result_value == "pass" and has_probes(plan):
            # The project lock does not freeze working files or private receipts.
            # Recheck the original submission after Lean and all rule decisions.
            current = examine(paths, plan, state, nid, submitted, result_value,
                              actor=actor, receipt=model_run.get("model_run"))
            if current != (accepted, pending, lines):
                raise PyramidError("proof_gap: the reviewed evidence changed during audit")
        invalidated: list[str] = []
        stale_inspections: list[str] = []
        item["verification"] = "passed" if result_value == "pass" else "failed"
        item["health"] = "clear" if result_value == "pass" else "at-risk"
        item["blocker"] = None if result_value == "pass" else "Audit failed; repair, approved expansion, or replan is required."
        if pending:
            item["verification"] = "pending"
            item["blocker"] = pending
        if result_value == "fail":
            if not pending and nodes[nid]["kind"] in EXECUTABLE_KINDS:
                item.pop("rule_exceptions", None)
                item["execution"] = "needs-rework"
                item["owner"] = None
                item["lease_expires_at"] = None
                item["work_origin"] = None
            invalidated = ports.invalidate_claims(
                plan,
                state,
                nid,
                f"Evidence for {nid} failed; dependent verification is stale.",
            )
            stale_inspections = _invalidate_assurance_for_change(
                paths,
                plan,
                {nid},
                actor,
                f"Audit failure for {nid} invalidated prior inspection evidence.",
            )
        if result_value == "pass":
            # Lean and rule checks can outlive the measured inputs or repository policy.
            policy = repository_coverage_blockers(paths["root"], plan)
            if policy or (lines and coverage_status(paths, plan, state, policy_blockers=policy) != lines):
                raise PyramidError("Line coverage changed during audit. Review the policy and collect fresh evidence.")
        item["last_audit"] = evidence
        item["updated_at"] = ports.clock()
        event = ports.commit(
            paths,
            state,
            actor=actor,
            event_type="audit.pending" if pending else f"audit.{result_value}",
            node=nid,
            before=before,
            after=copy.deepcopy(item),
            payload={
                **model_run,
                "audit": evidence,
                **({"line_coverage": decision(lines, result_value)} if lines and not pending else {}),
                "invalidated": invalidated,
                "stale_inspections": stale_inspections,
            },
        )
    ports.compile_project(project)
    paths, plan, state = ports.read_project(project)
    _, baseline, assurance = load_assurance_bundle(paths, plan)
    frontier = implementation_frontier(paths)
    response = {
        "status": "pending" if pending else result_value,
        "event": event,
        "packet": rules.packet(paths["root"], plan, state, nid, baseline, assurance, frontier),
        "invalidated": invalidated,
        "stale_inspections": stale_inspections,
    }
    if "model_run" in model_run and result_value == "pass":
        response["stage_checks"] = checks_after_commit(project, event)
    if result_value == "pass" and nid == plan["intent"]["id"]:
        response["next_action"] = "close"
    return response


def amend_task(
    project: str | Path,
    proposal_path: str | Path,
    actor: str,
    apply: bool = False,
    expected_amendment: str | None = None,
    *,
    ports: TaskPorts | None = None,
) -> dict[str, Any]:
    """Extend one live owner's implementation context without replacing its contract."""
    ports = ports or default_ports()
    proposal = load_json(Path(proposal_path).expanduser().resolve())
    paths = project_paths(project)
    with project_lock(paths):
        paths, plan, state = ports.read_project(project)
        require_active(state, "amend work")
        try:
            candidate, additions = prepare_amendment(plan, proposal)
        except ValueError as exc:
            raise PyramidError(str(exc)) from exc
        nid = proposal["task"]
        nodes = node_map(plan)
        node, item = nodes[nid], state["nodes"][nid]
        if node["kind"] not in EXECUTABLE_KINDS or node["selection"] != "primary":
            raise PyramidError("Only primary executable tasks can be amended")
        if item["execution"] != "working" or item.get("owner") != actor:
            raise PyramidError("Only the working task owner may amend; resume or claim first")
        expiry = ports.parse_time(item.get("lease_expires_at"))
        if expiry is None or expiry <= ports.date_type.now(timezone.utc):
            raise PyramidError("Amendment requires an unexpired ownership lease")
        manifest, baseline, assurance = load_assurance_bundle(paths, plan)
        for value in additions["allowed_write_scope"] + additions["required_context"]:
            path = paths["root"] / value
            if not path.is_file() or path.resolve() != path or not path.resolve().is_relative_to(paths["root"]):
                raise PyramidError(f"Amendments require existing, non-symlink repository files: {value}")
        writes = additions["allowed_write_scope"]
        for value in writes:
            if _path_matches(value, node["agent"]["allowed_write_scope"]):
                raise PyramidError(f"Write path is already permitted; no amendment needed: {value}")
        if writes and node["agent"].get("effect") == "evidence-only":
            raise PyramidError("Evidence-only write-scope changes require replan")
        try:
            validate_amendment_inputs(paths["root"], candidate, nid, writes)
        except VerificationError as exc:
            raise PyramidError(str(exc)) from exc
        for other_id, other in nodes.items():
            if other_id == nid or state["nodes"][other_id]["execution"] not in {"working", "paused"}:
                continue
            scopes = _task_scopes(other)
            # Amendments name existing files. Only scheduling must compare two
            # patterns whose future matches cannot be enumerated.
            if writes and (not scopes or any(map(_scope_is_broad_or_external, scopes))
                           or any(_path_matches(path, scopes) for path in writes)):
                raise PyramidError(f"Amendment conflicts with active task {other_id}; resolve ownership first")
        if writes and manifest and manifest.get("mode") == "brownfield":
            mapped = {
                impact["asset_id"] for impact in (assurance or {}).get("impacts", [])
                if nid in impact.get("task_ids", []) and impact.get("status") != "dismissed"
            }
            for value in writes:
                assets = set(asset_ids_for_file(baseline or {}, value))
                if not assets or not assets.issubset(mapped):
                    raise PyramidError(f"Amendment {value} needs impact mapping before extending scope")
        errors = validate_plan(candidate)
        if errors:
            raise PyramidError("Invalid amendment candidate:\n- " + "\n- ".join(errors))
        amendment_id = "AMEND-" + canonical_sha256({
            "context": context_identity(plan, state), "proposal": proposal, "actor": actor,
            "baseline": baseline, "assurance": assurance,
        })
        response = {
            "status": "preview", "task": nid, "context": context_identity(plan, state),
            "amendment_id": amendment_id, "additions": additions,
            "reason": proposal["reason"], "boundary_review": proposal["boundary_review"],
            "warnings": ["Boundary review is an agent assertion, not runtime proof of unchanged authority or sufficient verification."]
                        + (["Scope additions conservatively stale affected brownfield inspections."] if writes else []),
        }
        if not apply:
            return response
        if not expected_amendment or expected_amendment != amendment_id:
            raise PyramidError("Stale or missing amendment preview token; preview again before applying")
        before = {field: copy.deepcopy(node["agent"][field]) for field in additions}
        write_json(paths["plan"], candidate)
        stale = _invalidate_assurance_for_change(
            paths, candidate, {nid}, actor, f"Task {nid} write scope amended; review affected evidence."
        ) if writes else []
        item["updated_at"] = ports.clock()
        event = ports.commit(
            paths, state, actor=actor, event_type="task.amended", node=nid,
            before=before,
            after={field: node_map(candidate)[nid]["agent"][field] for field in additions},
            payload={"reason": proposal["reason"], "amendment": proposal,
                     "amendment_id": amendment_id, "stale_inspections": stale},
        )
        ports.compile_locked(project)
        _, baseline, assurance = load_assurance_bundle(paths, candidate)
        response.update({
            "status": "applied", "context": context_identity(candidate, state),
            "event": event, "stale_inspections": stale,
            "mutation_guard": task_mutation_guard(candidate, state, nid, baseline, assurance),
            "owner": item["owner"], "lease_expires_at": item["lease_expires_at"],
            "graph_version": state["graph_version"],
        })
        return response


def reopen_node(
    project: str | Path,
    nid: str,
    actor: str,
    reason: str,
    evidence_path: str | Path | None = None,
    expected_version: int | dict[str, Any] | None = None,
    *,
    ports: TaskPorts | None = None,
) -> dict[str, Any]:
    ports = ports or default_ports()
    if not reason.strip():
        raise PyramidError("reopen requires a non-empty reason")
    evidence: dict[str, Any] | None = None
    evidence_reference: str | None = None
    if evidence_path:
        resolved = Path(evidence_path).expanduser().resolve()
        evidence = load_json(resolved)
        evidence_reference = str(resolved)
    paths = project_paths(project)
    with project_lock(paths):
        paths, plan, state = ports.read_project(project)
        check_expected_version(plan, state, expected_version)
        status = lifecycle_status(state)
        if status == "archived":
            raise PyramidError("Cannot reopen work in an archived plan; restore it first")
        nodes = node_map(plan)
        if nid not in nodes:
            raise PyramidError(f"Unknown node: {nid}")
        node = nodes[nid]
        if node["kind"] not in EXECUTABLE_KINDS:
            raise PyramidError(f"{nid} is not executable; reopen the affected executable claim or replan")
        if node["selection"] != "primary":
            raise PyramidError(f"{nid} is not on the primary path")
        item = state["nodes"][nid]
        if item["execution"] in {"working", "paused"}:
            raise PyramidError(f"{nid} has active working or paused context; resolve it before reopening")
        lifecycle = lifecycle_state(state)
        before = {"node": copy.deepcopy(item), "lifecycle": copy.deepcopy(lifecycle)}
        item.pop("rule_exceptions", None)
        reactivated = status == "completed"
        if reactivated:
            lifecycle.update(
                {
                    "status": "active",
                    "completed_at": None,
                    "completed_by": None,
                    "completion_report": None,
                    "change_dossier": None,
                }
            )
        timestamp = ports.clock()
        item.update(
            {
                "execution": "needs-rework",
                "verification": "failed",
                "health": "at-risk",
                "owner": None,
                "lease_expires_at": None,
                "work_origin": None,
                "blocker": reason,
                "updated_at": timestamp,
                "last_reopen": {
                    "at": timestamp,
                    "actor": actor,
                    "reason": reason,
                    "evidence": evidence_reference,
                },
            }
        )
        invalidated = ports.invalidate_claims(
            plan,
            state,
            nid,
            f"{nid} was reopened; dependent verification must be repeated.",
        )
        stale_inspections = _invalidate_assurance_for_change(
            paths,
            plan,
            {nid},
            actor,
            f"{nid} was reopened; prior change-assurance evidence is stale.",
        )
        event = ports.commit(
            paths,
            state,
            actor=actor,
            event_type="task.reopened",
            node=nid,
            before=before,
            after={"node": copy.deepcopy(item), "lifecycle": copy.deepcopy(lifecycle)},
            payload={
                "reason": reason,
                "evidence_path": evidence_reference,
                "evidence": evidence,
                "invalidated": invalidated,
                "stale_inspections": stale_inspections,
                "plan_reactivated": reactivated,
            },
        )
    compiled = ports.compile_project(project)
    paths, plan, state = ports.read_project(project)
    _, baseline, assurance = load_assurance_bundle(paths, plan)
    frontier = implementation_frontier(paths)
    return {
        "status": "reopened",
        "event": event,
        "invalidated": invalidated,
        "stale_inspections": stale_inspections,
        "plan_reactivated": reactivated,
        "packet": rules.packet(paths["root"], plan, state, nid, baseline, assurance, frontier),
        **compiled,
    }
