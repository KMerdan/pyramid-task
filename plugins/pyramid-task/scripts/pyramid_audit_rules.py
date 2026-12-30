"""What `audit` asks of a result that concerns its node as it is now.

Every scan and the preview of a model change ask the same, so none of them offers a result that `audit` refuses.
Which version a result concerns is decided before, in `pyramid_check_holds.Check.receipts`.
"""
from pyramid_change_io import _assurance_audit_errors
from pyramid_coverage_io import coverage_status
from pyramid_coverage_planning import repository_coverage_blockers
from pyramid_coverage_policy import coverage_applies
from pyramid_diagnosis import pending_reason
from pyramid_errors import PyramidError, described
from pyramid_files import nested_too_deeply
from pyramid_graph import node_map
from pyramid_probe_spec import has_probes
from pyramid_verification import VerificationError
from pyramid_proof_io import _audit_proof_dependencies, _normalize_proofs
from pyramid_results import RESERVED_RULE_FIELDS, RESERVED_TRUST_FIELDS, _audit_prerequisite_errors, _validate_audit_result


def examine(paths, plan, state, nid, evidence, verdict, *, actor=None, receipt=None):
    """The evidence to record, pending reason and coverage observation. Raise when `audit` refuses the result.

    Reads only. The Lean acceptance proof is not part of it. `audit` runs that last.
    """
    try:
        if "verified_against" in evidence:
            raise PyramidError("proof_gap: only the runtime may record verification fingerprints")
        if "upstream_verdicts" in evidence:
            raise PyramidError("Only the runtime may record upstream verdicts")
        if not RESERVED_RULE_FIELDS.isdisjoint(evidence):
            raise PyramidError("Only the runtime may record project rule decisions")
        if not RESERVED_TRUST_FIELDS.isdisjoint(evidence) and has_probes(plan):
            raise PyramidError("Only the runtime may record trust decisions")
        if verdict == "pass" and state.get("rules"):
            from pyramid_probe_gate import rule_review
            from pyramid_rule_gate import check as check_rules
            rows = check_rules(paths["root"], plan, state, nid, receipt=receipt)
            rule_review(paths["root"], plan, nid, rows, actor=actor, receipt=receipt)
        if verdict == "pass" and (has_probes(plan) or "evidence_bundle" in evidence):
            from pyramid_probe_gate import check
            check(paths["root"], plan, state, nid, evidence, actor=actor, receipt=receipt)
        record, pending, lines = examined(paths, plan, state, nid, evidence, verdict)
        if pending and has_probes(plan):
            from pyramid_probe import evidence as probe_evidence
            for requirement, current in probe_evidence(paths["root"], plan, state, nid).items():
                if current["status"] == "implementation_defect":
                    raise PyramidError(f"{requirement}: implementation_defect requires repair. {current['reason']}")
        if pending and state.get("rules"):
            from pyramid_rule_scope import decisions, targets
            for current in decisions(paths["root"], plan, state, targets(plan, nid)):
                if current["status"] == "implementation_defect":
                    raise PyramidError(f"{current['id']}: implementation_defect requires repair. {current['reason']}")
        return record, pending, lines
    except VerificationError as exc:
        raise PyramidError(str(exc)) from exc
    except (PyramidError, OSError):
        raise
    except Exception as exc:  # A model wrote the result. Whatever it breaks here, nobody can record it.
        raise PyramidError(f"Invalid audit result. {described(exc)}") from exc


def examined(paths, plan, state, nid, evidence, verdict):
    if nested_too_deeply(evidence):
        raise PyramidError("Invalid audit result. It is nested too deeply")
    node, item, submitted = node_map(plan)[nid], state["nodes"][nid], evidence.get("checks")
    policy = repository_coverage_blockers(paths["root"], plan) if verdict == "pass" else []
    lines = None
    if isinstance(plan.get("coverage_gate"), dict) and coverage_applies(plan, node):
        lines = coverage_status(paths, plan, state, policy_blockers=policy)
    if verdict == "pass":
        evidence = _normalize_proofs(paths, plan, state, nid, evidence)
        errors = [*policy, *_audit_prerequisite_errors(plan, state, node, lines), *_audit_proof_dependencies(paths, plan, state, node),
                  *_assurance_audit_errors(paths, plan, state, node, evidence)]
        if errors:
            raise PyramidError("Audit prerequisites are not satisfied:\n- " + "\n- ".join(errors))
    elif evidence.get("proofs") or "evidence_bundle" in evidence:
        raise PyramidError("Record failed observations in checks; failed audits cannot publish passing proof runs")
    errors = _validate_audit_result(evidence, nid, verdict)
    if errors:
        raise PyramidError("Invalid audit result:\n- " + "\n- ".join(errors))
    if item.get("execution") == "paused":
        raise PyramidError(f"{nid} is paused; resume it before recording an audit")
    return evidence, pending_reason(node, item, evidence, submitted), lines


def refusal(paths, plan, state, nid, evidence, *, receipt=None):
    """Why `audit` would refuse this saved result, or None."""
    try:
        examine(paths, plan, state, nid, evidence, evidence.get("result"), receipt=receipt)
    except (PyramidError, OSError) as exc:
        return str(exc)
    return None
