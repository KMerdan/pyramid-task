"""Re-evaluate approved rule obligations at the same boundaries as other proof.

Reads only. A verdict records the decision for every covered implementation so
a new probe or exception cannot silently replace the proof a reviewer saw.
"""
from pyramid_errors import PyramidError
from pyramid_projection import task_packet
from pyramid_rule_scope import MAX_RULES, decision_blockers, decisions, stage_rules, targets
from pyramid_state import canonical_sha256


def errors(project, plan, state, selected, *, historical):
    rows = decisions(project, plan, state, selected)
    return list(decision_blockers(plan, state, selected, rows, historical=historical))


def check(project, plan, state, nid=None, *, receipt=None):
    """Check one proposed verdict (or every recorded verdict for closure)."""
    selected = targets(plan, nid)
    rows = decisions(project, plan, state, selected)
    verified = set(selected) - {nid}
    failures = list(decision_blockers(plan, state, verified, rows, historical=True))
    if failures:
        raise PyramidError("Unresolved project rules:\n- " + "\n- ".join(failures))
    if receipt is not None:
        current = stage_rules(project, plan, state, nid, "audit")
        if receipt.get("project_rules_sha256") != (canonical_sha256(current) if current else None):
            raise PyramidError("Check reviewed different project rules or evidence. Request a fresh audit.")
    return rows


def guard(project, plan, state, nid, original):
    """Also bind external audit approvals to locally observed, off-graph proof."""
    if state.get("rules"):
        rows = decisions(project, plan, state, targets(plan, nid))
        if rows:
            return "GUARD-AUDIT-" + canonical_sha256([original, rows])[:32].upper()
    return original


def packet(project, plan, state, nid, baseline, assurance, frontier):
    """Fresh full local packet. Routed recipients use the separate disclosure budget."""
    value = task_packet(plan, state, nid, baseline, assurance, frontier)
    if state.get("rules"):
        current = stage_rules(project, plan, state, nid, "audit")
        if current:
            value["project_rules"] = current[:MAX_RULES]
            if len(current) > MAX_RULES:
                value["project_rules_omitted"] = len(current) - MAX_RULES
                value["project_rules_next_action"] = f"Before review, inspect --rules {nid} --full"
            guards = value["mutation_guards"]
            guards["audit"] = guard(project, plan, state, nid, guards["audit"])
    return value
