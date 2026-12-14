"""Check-level diagnosis. Preserve legacy failure routing unless fully classified."""
from pyramid_errors import PyramidError


CLASSES = ("implementation_defect", "proof_gap", "proposition_defect", "planning_defect",
           "external_prerequisite", "interruption", "axiom_conflict")


def text(value):
    return isinstance(value, str) and bool(value.strip())


def criterion_errors(criterion):
    if not isinstance(criterion.get("baseline_compatibility", False), bool):
        return ["baseline_compatibility must be boolean"]
    if not set(criterion).intersection(("kind", "witness_pos", "witness_neg", "oracle_assumptions")):
        return []
    if (criterion.get("kind") not in ("axiom", "proposition", "evidence")
            or not all(text(criterion.get(k)) for k in ("witness_pos", "witness_neg"))
            or criterion["witness_pos"].strip() == criterion["witness_neg"].strip()
            or not isinstance(criterion.get("oracle_assumptions", []), list)
            or not all(text(t) for t in criterion.get("oracle_assumptions", []))):
        return ["Supply a gate kind, distinct witnesses and explicit oracle assumptions"]
    return []


def valid_deferral(d):
    return (isinstance(d, dict) and set(d) == {"obligation", "scope", "owner", "reason", "recheck"}
            and all(text(v) for v in d.values()))


def deferrals(plan):
    return {d["id"]: d for d in plan["decisions"] if "deferral" in d}


def diagnose(node, item, audit):
    checks = audit["checks"]
    allowed = {c["id"] for c in node["acceptance_criteria"]}
    findings = []
    for check in checks:
        kind = check.get("failure_class")
        if "criterion" in check and (not text(check["criterion"]) or check["criterion"] not in allowed):
            raise PyramidError("Unknown diagnostic criterion")
        if "failure_class" not in check:
            if check["result"] == "unrun" or any(k in check for k in ("missing_facts", "resume_when")):
                raise PyramidError("Missing failure class")
            continue
        if (kind not in CLASSES or check["result"] == "passed" or check.get("criterion") not in allowed
                or not text(check.get("source")) or not text(check.get("resume_when"))
                or not isinstance(check.get("missing_facts"), list)
                or not all(text(v) for v in check["missing_facts"])
                or (kind == "implementation_defect" and check["result"] != "failed")
                or (kind == "proof_gap" and not check["missing_facts"])):
            raise PyramidError("Invalid diagnostic or missing evidence prerequisite")
        findings.append(check)
    previous = item.get("last_audit") or {}
    pending = {c["id"] for c in previous.get("checks", []) if "failure_class" in c}
    if pending - {c["id"] for c in checks}:
        raise PyramidError("Account for every unresolved diagnostic check")
    if not findings:
        return None
    if any(c["result"] == "failed" and c.get("failure_class", "implementation_defect") == "implementation_defect"
           for c in checks):
        return None
    if item["execution"] != "implemented" or item.get("owner") or item.get("verification") == "failed":
        raise PyramidError("Pending diagnosis requires an unowned implementation without a prior failure")
    if previous == audit:
        raise PyramidError("Unchanged diagnostic already recorded")
    return " | ".join(f'{c["id"]} {c["failure_class"]} ({c["source"]}): {c["resume_when"]}' for c in findings)
