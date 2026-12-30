"""P3B plan_commands boundary; no facade imports.

Existing control flow and canonical/history publication protocol are retained.
"""
from __future__ import annotations
from pathlib import Path
from pyramid_assurance_contracts import PROJECT_FORMAT_VERSION
from pyramid_change_io import _invalidate_assurance_for_change
from pyramid_coverage_io import coverage_status, decision
from pyramid_coverage_planning import check_coverage_decision
from pyramid_coverage_policy import coverage_applies, coverage_blockers
from pyramid_errors import PyramidError
from pyramid_model_receipts import verified_run
from pyramid_state import task_mutation_guard
from pyramid_files import load_json
from pyramid_files import project_lock
from pyramid_files import project_paths
from pyramid_files import write_json
from pyramid_graph import claim_relations
from pyramid_graph import node_map
from pyramid_history import HistoryError
from pyramid_history import ensure_intent_start
from pyramid_history import history_chronicles
from pyramid_history import history_contains_plan
from pyramid_history import history_validation_errors
from pyramid_history import record_intent_chronicle
from pyramid_plan_bundle import PlanPorts, default_ports
from pyramid_plan_bundle import _prepare_new_project_bundle
from pyramid_projection import _build_change_dossier
from pyramid_projection import _completion_report
from pyramid_projection import _dossier_markdown
from pyramid_projection import _report_markdown
from pyramid_projection import slugify
from pyramid_projection import task_packet
from pyramid_rule_transaction import publication
from pyramid_rule_io import preview_rules, settle_rules
from pyramid_rules import approval_of, event_payload
from pyramid_probe_spec import has_probes
from pyramid_state import state_contract
from pyramid_state import canonical_sha256
from pyramid_state import check_expected_version
from pyramid_state import clear_active_pause
from pyramid_state import context_identity
from pyramid_state import default_lifecycle
from pyramid_state import dependent_claims
from pyramid_state import lifecycle_state
from pyramid_state import lifecycle_status
from pyramid_state import require_active
from pyramid_storage import _persist_event
from pyramid_storage import implementation_frontier
from pyramid_storage import load_assurance_bundle
from pyramid_topology import _semantic_node
from pyramid_topology import prepare_expansion
from pyramid_topology import prepare_replan, protected_intent
from pyramid_changes import invalidate_changed_tasks
from pyramid_validation import validate_candidate
from pyramid_verification import contracts as verification_contracts
from pyramid_verification import replan_proof_bindings, uses_harness
from typing import Any
import copy


def create_project(
    project: str | Path,
    plan_path: str | Path,
    actor: str,
    force: bool = False,
    *,
    mode: str = "auto",
    baseline_path: str | Path | None = None,
    assurance_path: str | Path | None = None,
    rule_approval: dict[str, Any] | None = None,
    ports: PlanPorts | None = None,
) -> dict[str, Any]:
    ports = ports or default_ports()
    paths = project_paths(project)
    plan = load_json(Path(plan_path).expanduser().resolve())
    errors = validate_candidate(plan)
    if errors:
        raise PyramidError("Candidate plan is invalid:\n- " + "\n- ".join(errors))
    check_coverage_decision(paths["root"], plan)
    manifest, baseline, assurance = _prepare_new_project_bundle(
        paths, plan, actor, mode, baseline_path, assurance_path
    )
    with project_lock(paths):
        model_run = verified_run(paths, plan, "plan", plan)
        if paths["plan"].exists():
            if force:
                raise PyramidError("Unsafe replacement is disabled; use reset so the current plan is archived first")
            raise PyramidError(f"A Pyramid Task project already exists at {paths['meta']}; use replan or reset instead")
        history_errors = history_validation_errors(paths["meta"])
        if history_errors:
            raise PyramidError("History validation failed:\n- " + "\n- ".join(history_errors))
        try:
            recorded_plan = history_contains_plan(paths["meta"], plan["plan_id"])
        except HistoryError as exc:
            raise PyramidError(str(exc)) from exc
        if recorded_plan:
            raise PyramidError(
                f"Plan ID {plan['plan_id']} already exists in immutable intent history; "
                "use a new plan_id or restore its archive"
            )
        timestamp = ports.clock()
        rules, rule_report = settle_rules(paths["root"], plan, None, actor=actor, at=timestamp, approval=rule_approval)
        state = {
            **state_contract(plan),
            "graph_version": 1,
            "created_at": timestamp,
            "updated_at": timestamp,
            "lifecycle": default_lifecycle(),
            "nodes": {node["id"]: ports.initial_state(node, timestamp) for node in plan["nodes"]},
            **({"rules": rules} if rules else {}),
        }
        with publication(paths, plan, rules, "plan.created"):
            write_json(paths["plan"], plan)
            write_json(paths["project"], manifest)
            if baseline is not None and assurance is not None:
                write_json(paths["baseline"], baseline)
                write_json(paths["assurance"], assurance)
            event = {
                "schema": "pyramid-event-v1",
                "id": ports.event_id(),
                "at": timestamp,
                "graph_version": 1,
                "actor": actor,
                "type": "plan.created",
                "node": plan["intent"]["id"],
                "before": None,
                "after": {"plan_id": plan["plan_id"], "revision": plan["revision"]},
                "payload": {"mode": manifest["mode"], "project_format_version": PROJECT_FORMAT_VERSION, **model_run,
                            **event_payload(rule_report, rule_approval)},
            }
            _persist_event(paths, plan, state, event)
        try:
            ensure_intent_start(paths["meta"], paths["root"], plan, state, actor)
        except HistoryError as exc:
            raise PyramidError(str(exc)) from exc
    compiled = ports.compile_project(project)
    return {
        "status": "created",
        **({"warnings": warnings} if (warnings := coverage_blockers(plan)) else {}),
        "project": str(paths["root"]),
        "mode": manifest["mode"],
        "project_format_version": PROJECT_FORMAT_VERSION,
        "event": event,
        **({"rules": rule_report} if "rule_proposals" in plan else {}),
        **compiled,
    }


def _require_plan_actor(current, candidate, state, actor):
    if ((has_probes(current) or has_probes(candidate))
            and any(item.get("owner") == actor for item in state["nodes"].values())
            and protected_intent(current) != protected_intent(candidate)):
        raise PyramidError("Execute cannot change the approved specification while holding a task. "
                           "Return the proposed change to Plan.")


def expand_project(
    project: str | Path,
    proposal_path: str | Path,
    actor: str,
    *,
    apply: bool,
    approved_by: str | None = None,
    approval_reference: str | None = None,
    approved_proposal_sha256: str | None = None,
    expected_version: int | dict[str, Any] | None = None,
    ports: PlanPorts | None = None,
) -> dict[str, Any]:
    ports = ports or default_ports()
    proposal = load_json(Path(proposal_path).expanduser().resolve())
    proposal_hash = canonical_sha256(proposal)
    paths, plan, state = ports.read_project(project)
    check_expected_version(plan, state, expected_version)
    require_active(state, "expand a task")
    candidate, diff = prepare_expansion(plan, state, proposal)
    if not apply:
        return {
            "status": "preview",
            "graph_version": state["graph_version"],
            "context": context_identity(plan, state),
            "proposal_sha256": proposal_hash,
            "approval_required": True,
            "diff": diff,
        }
    if not approved_by or not approved_by.strip():
        raise PyramidError("Applying expansion requires --approved-by")
    if not approval_reference or not approval_reference.strip():
        raise PyramidError("Applying expansion requires --approval-reference")
    if not approved_proposal_sha256 or not approved_proposal_sha256.strip():
        raise PyramidError("Applying expansion requires --approved-proposal-sha256 from preview")
    if approved_proposal_sha256 != proposal_hash:
        raise PyramidError("Approved proposal hash does not match the current proposal; preview and approve again")
    with project_lock(paths):
        paths, current, state = ports.read_project(project)
        check_expected_version(current, state, expected_version)
        require_active(state, "expand a task")
        candidate, diff = prepare_expansion(current, state, proposal)
        _require_plan_actor(current, candidate, state, actor)
        target = proposal["target"]
        before = {
            "revision": current["revision"],
            "graph_version": state["graph_version"],
            "node": copy.deepcopy(node_map(current)[target]),
            "state": copy.deepcopy(state["nodes"][target]),
        }
        timestamp = ports.clock()
        model_run = {}
        if "model_policy" in current:
            _, baseline, assurance = load_assurance_bundle(paths, current)
            guard = task_mutation_guard(current, state, target, baseline, assurance)
            model_run = verified_run(paths, current, "expand", proposal, node_map(current)[target], guard)
        parent_state = state["nodes"][target]
        parent_state.update(
            {
                "execution": "planned",
                "verification": "unverified",
                "health": "clear",
                "owner": None,
                "lease_expires_at": None,
                "work_origin": None,
                "blocker": None,
                "updated_at": timestamp,
            }
        )
        candidate_by_id = node_map(candidate)
        for nid in diff["added_nodes"]:
            state["nodes"][nid] = ports.initial_state(candidate_by_id[nid], timestamp)
        invalidated = ports.invalidate_claims(
            candidate,
            state,
            target,
            f"{target} was expanded; dependent verification must follow the approved subtree.",
        )
        # Every RUN binds the complete Boolean contract. Expanding it changes
        # that digest even on sibling branches outside the ordinary closure.
        affected = {target, *diff["added_nodes"]}
        if current.get("lean_acceptance") != candidate.get("lean_acceptance"):
            for nid, item in state["nodes"].items():
                if item["verification"] == "passed" and candidate_by_id[nid]["selection"] == "primary":
                    item.update(verification="pending" if item["execution"] == "implemented" else "unverified",
                                health="at-risk", blocker="Acceptance contract changed. Refresh proof.",
                                updated_at=timestamp)
                    invalidated.append(nid)
                    affected.add(nid)
        stale_inspections = _invalidate_assurance_for_change(
            paths,
            candidate,
            affected,
            actor,
            f"Approved expansion of {target} changed assurance coverage and requires renewed impact review.",
        )
        write_json(paths["plan"], candidate)
        event = ports.commit(
            paths,
            state,
            actor=actor,
            event_type="task.expanded",
            node=target,
            before=before,
            after={
                "revision": candidate["revision"],
                "node": copy.deepcopy(candidate_by_id[target]),
                "state": copy.deepcopy(parent_state),
                "added_nodes": diff["added_nodes"],
            },
            payload={
                **model_run,
                "proposal": proposal,
                "proposal_sha256": proposal_hash,
                "approval": {
                    "approved_by": approved_by,
                    "reference": approval_reference,
                    "proposal_sha256": approved_proposal_sha256,
                },
                "diff": diff,
                "invalidated": invalidated,
                "stale_inspections": stale_inspections,
            },
        )
    compiled = ports.compile_project(project)
    paths, applied_plan, applied_state = ports.read_project(project)
    _, baseline, assurance = load_assurance_bundle(paths, applied_plan)
    return {
        "status": "applied",
        "event": event,
        "proposal_sha256": proposal_hash,
        "diff": diff,
        "invalidated": invalidated,
        "stale_inspections": stale_inspections,
        "parent": task_packet(
            applied_plan,
            applied_state,
            proposal["target"],
            baseline,
            assurance,
        ),
        **compiled,
    }


def _replan_impact(current, merged, state, diff, actor, reason):
    """Use the same contract closure for preview and locked publication."""
    current_nodes = node_map(current)
    merged_nodes = node_map(merged)
    changed_contracts = {
        nid for nid in merged_nodes if nid not in current_nodes
        or _semantic_node(current_nodes[nid]) != _semantic_node(merged_nodes[nid])
        or claim_relations(current, nid) != claim_relations(merged, nid)
    }
    if uses_harness(merged):
        for nid, node in merged_nodes.items():
            if node["selection"] != "primary":
                continue
            old_contracts = (verification_contracts(current, nid)
                             if nid in current_nodes and current_nodes[nid]["selection"] == "primary" else [])
            if old_contracts != verification_contracts(merged, nid):
                changed_contracts.add(nid)
    before, after = protected_intent(current), protected_intent(merged)
    metadata = {}
    if before != after:
        if not actor.strip() or not reason.strip():
            raise PyramidError("Intent changes require an actor and an approval reference in the reason")
        fields = sorted(k for k in before.keys() | after.keys() if before.get(k) != after.get(k))
        metadata["intent_change"] = {"fields": fields, "before_sha256": canonical_sha256(before),
                                     "after_sha256": canonical_sha256(after)}
        old = {r["id"]: r for r in before["success_evidence"]}
        new = {r["id"]: r for r in after["success_evidence"]}
        revised = {key for key in old.keys() | new.keys() if old.get(key) != new.get(key)}
        # Node contracts and links already have scoped invalidation through
        # _semantic_node, claim_relations and the dependent closure.
        global_change = bool(set(fields) - {"success_evidence", "probe_contracts", "probe_links"})
        changed_contracts.update(
            nid for nid, node in merged_nodes.items() if node["selection"] == "primary" and
            (global_change or node["kind"] == "intent" or revised.intersection(node["source_requirements"]))
        )
    stale_claims = set(changed_contracts)
    if isinstance(merged.get("coverage_gate"), dict) and merged["coverage_gate"] != current.get("coverage_gate"):
        # Existing passes cannot attest a new threshold. Keep task ownership
        # and implementation proofs intact when only the gate changes.
        stale_claims.update(nid for nid, node in merged_nodes.items()
                            if coverage_applies(merged, node)
                            and state["nodes"].get(nid, {}).get("verification") == "passed")
    for nid in sorted(stale_claims):
        stale_claims.update(dependent_claims(current, nid))
        stale_claims.update(dependent_claims(merged, nid))
    affected = changed_contracts | set(diff["changed_nodes"]) | set(diff["superseded_nodes"])
    return changed_contracts, stale_claims, affected, metadata


def replan_project(
    project: str | Path,
    plan_path: str | Path,
    actor: str,
    reason: str,
    apply: bool,
    allow_intent_change: bool = False,
    expected_version: int | dict[str, Any] | None = None,
    *,
    approved_by: str | None = None,
    approval_reference: str | None = None,
    approved_rules_sha256: str | None = None,
    ports: PlanPorts | None = None,
) -> dict[str, Any]:
    ports = ports or default_ports()
    rule_approval = approval_of(approved_by, approval_reference, approved_rules_sha256)
    candidate = load_json(Path(plan_path).expanduser().resolve())
    paths, old, state = ports.read_project(project)
    check_expected_version(old, state, expected_version)
    require_active(state, "replan")
    merged, diff = prepare_replan(old, candidate, allow_intent_change)
    check_coverage_decision(paths["root"], merged)
    if not apply:
        _, stale, affected, metadata = _replan_impact(old, merged, state, diff, actor, reason)
        manifest, _, assurance = load_assurance_bundle(paths, old)
        inspections = (invalidate_changed_tasks(assurance, affected, "Preview")
                       if manifest and manifest.get("mode") == "brownfield" and assurance is not None else [])
        rules = preview_rules(paths["root"], merged, state.get("rules"))
        return {
            **metadata,
            **({"rules": rules} if rules else {}),
            "invalidated_claims": sorted(stale),
            "stale_inspections": sorted(inspections),
            "status": "preview",
            **({"warnings": warnings} if (warnings := coverage_blockers(merged)) else {}),
            "graph_version": state["graph_version"],
            "context": context_identity(old, state),
            "diff": diff,
        }
    with project_lock(paths):
        paths, current, state = ports.read_project(project)
        check_expected_version(current, state, expected_version)
        require_active(state, "replan")
        model_run = verified_run(paths, current, "replan", candidate, guard=context_identity(current, state)["id"])
        merged, diff = prepare_replan(current, candidate, allow_intent_change)
        check_coverage_decision(paths["root"], merged)
        _require_plan_actor(current, merged, state, actor)
        before = {"revision": current["revision"], "graph_version": state["graph_version"]}
        merged_nodes = node_map(merged)
        proof_bindings = replan_proof_bindings(paths["root"], current, merged, state)
        timestamp = ports.clock()
        rules, rule_report = settle_rules(
            paths["root"], merged, state.get("rules"), actor=actor, at=timestamp, approval=rule_approval)
        next_states: dict[str, Any] = {}
        changed_contracts, stale_claims, affected_tasks, metadata = _replan_impact(
            current, merged, state, diff, actor, reason)
        for nid, node in merged_nodes.items():
            if nid not in state["nodes"]:
                next_states[nid] = ports.initial_state(node, timestamp)
                continue
            item = copy.deepcopy(state["nodes"][nid])
            if node["selection"] == "superseded":
                item["execution"] = "superseded"
                item["owner"] = None
                item["lease_expires_at"] = None
                item["work_origin"] = None
                clear_active_pause(item)
                item["health"] = "clear"
            elif nid in stale_claims:
                if item["execution"] == "working" and nid in changed_contracts:
                    item["execution"] = "planned"
                    item["owner"] = None
                    item["lease_expires_at"] = None
                item["verification"] = "pending" if item["execution"] == "implemented" else "unverified"
                item["health"] = "at-risk"
                item["blocker"] = "Replan changed this claim, its proof contract, or a prerequisite; re-audit required."
            item["updated_at"] = timestamp
            next_states[nid] = item
        prior = state.copy()
        state.pop("rule_guard_bindings", None)
        state["nodes"] = next_states
        if proof_bindings:
            state["proof_contract_bindings"] = proof_bindings
        if rules:
            from pyramid_rule_scope import claim_inputs
            state["rules"] = rules
            for item in next_states.values():
                if item["execution"] in ("working", "paused"):
                    claim_inputs(paths["root"], merged, state, item)
            from pyramid_rule_gate import independent_guards
            bindings = independent_guards(paths, current, prior, merged, state)
            if bindings:
                state["rule_guard_bindings"] = bindings
        with publication(paths, merged, rules, "plan.replanned"):
            write_json(paths["plan"], merged)
            stale_inspections = _invalidate_assurance_for_change(
                paths,
                merged,
                affected_tasks,
                actor,
                "Replan changed task contracts or graph relations; impact and inspection evidence require review.",
            )
            event = ports.commit(
                paths,
                state,
                actor=actor,
                event_type="plan.replanned",
                node=merged["intent"]["id"],
                before=before,
                after={"revision": merged["revision"]},
                payload={
                    "reason": reason,
                    "diff": diff,
                    **model_run,
                    **metadata,
                    **event_payload(rule_report, rule_approval),
                    "invalidated_claims": sorted(stale_claims),
                    "stale_inspections": stale_inspections,
                    "proof_contract_bindings": {
                        rid: binding for rid, binding in proof_bindings.items()
                        if binding.get("to_revision") == merged["revision"]
                    },
                },
            )
    compiled = ports.compile_project(project)
    return {
        "status": "applied",
        "event": event,
        "diff": diff,
        "stale_inspections": stale_inspections,
        **({"rules": rule_report} if "rule_proposals" in merged else {}),
        **({"warnings": warnings} if (warnings := coverage_blockers(merged)) else {}),
        **compiled,
    }


def close_project(
    project: str | Path,
    actor: str,
    expected_version: int | dict[str, Any] | None = None,
    *,
    ports: PlanPorts | None = None,
) -> dict[str, Any]:
    ports = ports or default_ports()
    paths = project_paths(project)
    with project_lock(paths):
        paths, plan, state = ports.read_project(project)
        check_expected_version(plan, state, expected_version)
        status = lifecycle_status(state)
        if status == "archived":
            raise PyramidError("Cannot close an archived plan; restore it first")
        if status == "completed":
            existing = [
                item
                for item in history_chronicles(paths["meta"])
                if item.get("plan_id") == plan["plan_id"]
                and item.get("outcome") == "completed"
            ]
            if existing:
                chronicle = existing[-1]
            else:
                lifecycle = lifecycle_state(state)
                report_reference = lifecycle.get("completion_report")
                dossier_reference = lifecycle.get("change_dossier")
                try:
                    chronicle = record_intent_chronicle(
                        paths["meta"],
                        paths["root"],
                        plan,
                        state,
                        actor,
                        outcome="completed",
                        reason="Backfilled from an existing completed lifecycle.",
                        report_path=(paths["root"] / report_reference) if report_reference else None,
                        dossier_path=(paths["root"] / dossier_reference) if dossier_reference else None,
                        closing_event={
                            "id": "HISTORY-BACKFILL",
                            "type": "history.backfilled",
                            "at": lifecycle.get("completed_at"),
                        },
                    )
                except HistoryError as exc:
                    raise PyramidError(str(exc)) from exc
            compiled = ports.compile_locked(project)
            return {
                "status": "completed",
                "graph_version": state["graph_version"],
                "report": lifecycle_state(state).get("completion_report"),
                "chronicle": chronicle["chronicle_id"],
                "already_completed": True,
                **compiled,
            }
        manifest, baseline, assurance = load_assurance_bundle(paths, plan)
        from pyramid_close_verify import closure_checks, current_manifest
        errors, lines = closure_checks(paths, plan, state, baseline, assurance)
        if errors:
            raise PyramidError("Plan cannot close:\n- " + "\n- ".join(errors))
        completed_at = ports.clock()
        report = _completion_report(plan, state, actor, completed_at)
        if has_probes(plan):
            report["trust_manifest"] = current_manifest(paths, plan, state, lines)
        if isinstance(plan.get("coverage_gate"), dict):
            report["line_coverage"] = dict(lines, historical=decision(lines, "pass"))
        report_id = f"FINAL-{slugify(plan['plan_id']).upper()}-R{plan['revision']}-G{state['graph_version'] + 1}"
        report_json = paths["reports"] / f"{report_id}.json"
        report_markdown = paths["reports"] / f"{report_id}.md"
        dossier: dict[str, Any] | None = None
        baseline_after: dict[str, Any] | None = None
        dossier_json: Path | None = None
        dossier_markdown: Path | None = None
        if manifest and manifest.get("mode") == "brownfield" and baseline is not None and assurance is not None:
            dossier_id = f"DOSSIER-{slugify(plan['plan_id']).upper()}-R{plan['revision']}-G{state['graph_version'] + 1}"
            dossier_json = paths["dossiers"] / f"{dossier_id}.json"
            dossier_markdown = paths["dossiers"] / f"{dossier_id}.md"
            dossier, baseline_after = _build_change_dossier(
                plan, state, baseline, assurance, actor, completed_at, dossier_id
            )
            report["change_dossier"] = str(dossier_json.relative_to(paths["root"]))
        if state.get("rules"):
            from pyramid_rule_gate import check as check_rules
            decisions = check_rules(paths["root"], plan, state)
            if decisions:
                report["rule_decisions"] = decisions
        if "trust_manifest" in report:
            # Files and private receipts can drift independently of the project lock.
            errors, _ = closure_checks(paths, plan, state, baseline, assurance)
            if errors or report["trust_manifest"] != current_manifest(paths, plan, state, lines):
                raise PyramidError("Plan cannot close. Evidence changed during closure. " + " ".join(errors))
        if coverage_status(paths, plan, state) != lines:
            raise PyramidError("Line coverage changed during close. Review and collect fresh evidence.")
        lifecycle = lifecycle_state(state)
        before = copy.deepcopy(lifecycle)
        lifecycle.update(
            {
                "status": "completed",
                "completed_at": completed_at,
                "completed_by": actor,
                "completion_report": str(report_json.relative_to(paths["root"])),
                "change_dossier": str(dossier_json.relative_to(paths["root"])) if dossier_json else None,
            }
        )
        write_json(report_json, report)
        report_markdown.parent.mkdir(parents=True, exist_ok=True)
        report_markdown.write_text(_report_markdown(report), encoding="utf-8")
        if dossier is not None and dossier_json is not None and dossier_markdown is not None and baseline_after is not None and assurance is not None:
            write_json(dossier_json, dossier)
            dossier_markdown.parent.mkdir(parents=True, exist_ok=True)
            dossier_markdown.write_text(_dossier_markdown(dossier), encoding="utf-8")
            next_assurance = copy.deepcopy(assurance)
            next_assurance["baseline_id"] = baseline_after["baseline_id"]
            next_assurance["baseline_revision"] = baseline_after["revision"]
            next_assurance["status"] = "passed"
            next_assurance["updated_at"] = completed_at
            next_assurance["updated_by"] = actor
            next_assurance["stale_reasons"] = []
            write_json(paths["baseline"], baseline_after)
            write_json(paths["assurance"], next_assurance)
        event = ports.commit(
            paths,
            state,
            actor=actor,
            event_type="plan.completed",
            node=plan["intent"]["id"],
            before=before,
            after=copy.deepcopy(lifecycle),
            payload={
                **({"close_verify_digest": report["trust_manifest"]["close_verify_digest"]}
                   if "trust_manifest" in report else {}),
                "report_json": str(report_json.relative_to(paths["root"])),
                **({"line_coverage": report["line_coverage"]["historical"]} if "line_coverage" in report else {}),
                "report_markdown": str(report_markdown.relative_to(paths["root"])),
                "change_dossier_json": str(dossier_json.relative_to(paths["root"])) if dossier_json else None,
                "change_dossier_markdown": str(dossier_markdown.relative_to(paths["root"])) if dossier_markdown else None,
            },
        )
        try:
            chronicle = record_intent_chronicle(
                paths["meta"],
                paths["root"],
                plan,
                state,
                actor,
                outcome="completed",
                reason=None,
                report_path=report_json,
                dossier_path=dossier_json,
                closing_event=event,
            )
        except HistoryError as exc:
            raise PyramidError(str(exc)) from exc
    compiled = ports.compile_project(project)
    return {
        "status": "completed",
        "event": event,
        "report": str(report_json),
        "report_markdown": str(report_markdown),
        "change_dossier": str(dossier_json) if dossier_json else None,
        "change_dossier_markdown": str(dossier_markdown) if dossier_markdown else None,
        "chronicle": chronicle["chronicle_id"],
        **compiled,
    }
