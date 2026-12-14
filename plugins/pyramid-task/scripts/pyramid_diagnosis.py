"""Deterministic routing for opt-in audit diagnoses on existing V3 nodes."""
from pyramid_errors import PyramidError


CLASSES = (
    "implementation_defect", "proof_gap", "planning_defect", "proposition_defect",
    "axiom_conflict", "external_prerequisite", "interruption",
)


def _text(value):
    return isinstance(value, str) and bool(value.strip())


def diagnosis_errors(check):
    if "failure_class" not in check:
        return []
    kind = check["failure_class"]
    facts = check.get("missing_facts")
    if (kind not in CLASSES or check.get("result") != "failed"
            or not all(_text(check.get(k)) for k in ("criterion", "source", "resume_when"))
            or not isinstance(facts, list) or not all(map(_text, facts))
            or (kind == "proof_gap" and not facts)):
        return ["Invalid check diagnosis, missing evidence or resume condition"]
    return []


def pending_reason(node, item, audit, submitted_checks):
    """Run after ordinary validation. Only explicit follow-up checks can resolve a finding."""
    prior = (item.get("last_audit") or {}).get("checks") or []
    diagnosed = any("failure_class" in c and not diagnosis_errors(c) for c in prior)
    unresolved = {c["id"]: c for c in prior if diagnosed and c.get("result") == "failed"}
    checks = {c["id"]: c for c in audit["checks"]}
    explicit = {c["id"] for c in submitted_checks or []}
    for cid, previous in unresolved.items():
        check = checks.get(cid)
        if cid not in explicit or not check:
            raise PyramidError(f"Explicitly account for unresolved check {cid}")
        if check.get("result") == "passed":
            if not set(check["evidence"]).difference(previous["evidence"]):
                raise PyramidError(f"Supply resolution evidence for {cid}")
        elif "failure_class" in previous and "failure_class" not in check:
            raise PyramidError(f"Retain the diagnosis for unresolved check {cid}")
    criteria = {c["id"] for c in node["acceptance_criteria"]}
    findings = []
    for check in checks.values():
        if "failure_class" in check:
            if check["criterion"] not in criteria:
                raise PyramidError(f"Unknown criterion for {check['id']}")
            findings.append(check)
    if not findings or any(c["result"] == "failed" and
                           c.get("failure_class", "implementation_defect") == "implementation_defect"
                           for c in checks.values()):
        return None
    if item["execution"] != "implemented" or item.get("owner") or item["verification"] == "failed":
        raise PyramidError("Pending evidence requires an unowned implementation without a prior failure")
    if item.get("last_audit") == audit:
        raise PyramidError("Unchanged pending audit")
    return " | ".join(f"{c['id']} {c['failure_class']} ({c['source']}): {c['resume_when']}"
                      for c in findings)
