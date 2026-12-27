"""What `audit` asks of a result that concerns its node as it is now.

Every scan and the preview of a model change ask the same, so none of them offers a result that `audit` refuses.
Which version a result concerns is decided before, in `pyramid_check_holds.Check.receipts`.
"""
from pyramid_change_io import _assurance_audit_errors
from pyramid_diagnosis import pending_reason
from pyramid_errors import PyramidError, described
from pyramid_files import nested_too_deeply
from pyramid_graph import node_map
from pyramid_proof_io import _audit_proof_dependencies, _normalize_proofs
from pyramid_results import _audit_prerequisite_errors, _validate_audit_result


def examine(paths, plan, state, nid, evidence, verdict):
    """The evidence to record, and why the node stays pending if it does. Raise when `audit` refuses the result.

    Reads only. The Lean acceptance proof is not part of it. `audit` runs that last.
    """
    try:
        return examined(paths, plan, state, nid, evidence, verdict)
    except (PyramidError, OSError):
        raise
    except Exception as exc:  # A model wrote the result. Whatever it breaks here, nobody can record it.
        raise PyramidError(f"Invalid audit result. {described(exc)}") from exc


def examined(paths, plan, state, nid, evidence, verdict):
    if nested_too_deeply(evidence):
        raise PyramidError("Invalid audit result. It is nested too deeply")
    node, item, submitted = node_map(plan)[nid], state["nodes"][nid], evidence.get("checks")
    if verdict == "pass":
        evidence = _normalize_proofs(paths, plan, state, nid, evidence)
        errors = [*_audit_prerequisite_errors(plan, state, node), *_audit_proof_dependencies(paths, plan, state, node),
                  *_assurance_audit_errors(paths, plan, state, node, evidence)]
        if errors:
            raise PyramidError("Audit prerequisites are not satisfied:\n- " + "\n- ".join(errors))
    elif evidence.get("proofs"):
        raise PyramidError("Record failed observations in checks; failed audits cannot publish passing proof runs")
    errors = _validate_audit_result(evidence, nid, verdict)
    if errors:
        raise PyramidError("Invalid audit result:\n- " + "\n- ".join(errors))
    if item.get("execution") == "paused":
        raise PyramidError(f"{nid} is paused; resume it before recording an audit")
    return evidence, pending_reason(node, item, evidence, submitted)


def refusal(paths, plan, state, nid, evidence):
    """Why `audit` would refuse this saved result, or None."""
    try:
        examine(paths, plan, state, nid, evidence, evidence.get("result"))
    except (PyramidError, OSError) as exc:
        return str(exc)
    return None
