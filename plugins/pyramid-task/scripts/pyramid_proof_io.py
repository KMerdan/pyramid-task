"""Shared proof normalization/readiness reads, used by commands and queries.

No command/facade imports; underlying artifact/input validation retains its order.
"""
from __future__ import annotations
from pyramid_errors import PyramidError
from pyramid_verification import normalize_proofs, proof_readiness, VerificationError
from pyramid_graph import node_map, edges_from, edges_to, AUDIT_BLOCKING


def _normalize_proofs(paths, plan, state, nid, payload):
    try:
        return normalize_proofs(paths["root"], plan, state, nid, payload)
    except (VerificationError, OSError) as exc:
        raise PyramidError(f"Invalid harness proof: {exc}") from exc


def _proof_errors(paths, plan, state, targets=None, *, _scan=None, _historical=False):
    if plan.get("schema_version") != 2 and not state.get("rules"):
        return []
    selected = set(targets) if targets is not None else {
        node["id"] for node in plan["nodes"] if node["selection"] == "primary"
    }
    errors = []
    if state.get("rules"):
        from pyramid_rule_gate import errors as rule_errors
        errors.extend(rule_errors(paths["root"], plan, state, selected, historical=_historical or targets is None))
    if plan.get("schema_version") != 2:
        return errors
    errors.extend(f"{nid}: {blocker}" for nid in sorted(selected)
                  for blocker in proof_readiness(paths["root"], plan, state, nid, _scan=_scan)["blockers"])
    if targets is None:
        from pyramid_probe_spec import has_probes
        if has_probes(plan):
            from pyramid_probe_gate import assumption_blockers
            errors.extend(assumption_blockers(paths["root"], plan, state))
    return errors


def _audit_proof_dependencies(paths, plan, state, node, *, _scan=None):
    if plan.get("schema_version") != 2 and not state.get("rules"):
        return []
    nodes = node_map(plan)
    seen, pending = {node["id"]}, [node["id"]]
    while pending:
        current = pending.pop()
        dependencies = {edge["to"] for edge in edges_from(plan, current, AUDIT_BLOCKING | {"validated-by"})}
        dependencies.update(edge["from"] for edge in edges_to(plan, current, {"contributes-to"}))
        for target in dependencies - seen:
            if nodes[target]["selection"] == "primary":
                seen.add(target)
                pending.append(target)
    return _proof_errors(paths, plan, state, {
        target for target in seen - {node["id"]} if state["nodes"][target]["verification"] == "passed"
    }, _scan=_scan, _historical=True)
