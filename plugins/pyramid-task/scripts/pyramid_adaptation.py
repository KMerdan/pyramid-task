"""Guard adaptive changes with observed evidence, independent review and event history."""
from pyramid_errors import PyramidError
from pyramid_files import load_json
from pyramid_diagnosis import deferrals
from pyramid_state import canonical_sha256, context_identity
from pyramid_model_receipts import verified_run


def protected(plan):
    return {k: v for k, v in plan["intent"].items() if k != "assumptions"}


def require_preservation(old, new, authorized):
    if not authorized:
        mandatory = {c["id"] for n in old["nodes"] if n["selection"] == "primary"
                     for c in n["acceptance_criteria"] if c.get("baseline_compatibility")}
        retained = {c.get("id") for n in new.get("nodes", []) if isinstance(n, dict) and n.get("selection") == "primary"
                    for c in n.get("acceptance_criteria", []) if isinstance(c, dict) and c.get("baseline_compatibility")}
        if mandatory - retained:
            raise PyramidError("Protected baseline obligation removed")
    if not authorized and deferrals(old) != deferrals(new):
        raise PyramidError("Deferral changes require explicit authorization")
    if not authorized and protected(old) != protected(new):
        raise PyramidError("Protected intent changed. Require an explicit owner decision before --allow-intent-change.")


def check_trace(plan):
    required = {r["id"] for r in plan["intent"]["success_evidence"]}
    covered = {r for n in plan["nodes"] if n["selection"] == "primary"
               and n["kind"] != "intent" for r in n["source_requirements"]}
    if required - covered:
        raise PyramidError(f"Missing active requirement coverage: {sorted(required - covered)}")


def changes(old, new, actor, reason):
    if protected(old) == protected(new) and deferrals(old) == deferrals(new):
        return {}
    if not actor.strip() or not reason.strip():
        raise PyramidError("Intent change requires actor and approval reference")
    return {"authorization": {"actor": actor, "reference": reason,
                              "deferrals": deferrals(new), "previous": protected(old), "authorized": protected(new)}}


def material(record):
    if record["type"] not in ("audit.fail", "audit.pass", "audit.pending", "task.implemented"):
        return None
    payload = record["payload"]
    data = payload.get("audit") or payload.get("result")
    if not isinstance(data, dict):
        return None
    return canonical_sha256([record["node"], record["type"], data.get("checks"),
                             data.get("acceptance_evidence"), data.get("discovered_risks")])


def checkpoint(plan, log, advice):
    if not isinstance(advice, dict) or set(advice) != {
            "evidence", "scope", "requirement", "alternatives", "benefit", "cost", "stop", "decision"}:
        raise PyramidError("Malformed advice")
    if advice["decision"] not in ("continue", "simplify", "amend", "expand", "replan", "escalate"):
        raise PyramidError("Invalid advisor decision")
    for field in ("alternatives", "benefit", "cost", "stop"):
        if not isinstance(advice[field], str) or not advice[field].strip():
            raise PyramidError(f"Missing advice {field}")
    nodes = {n["id"]: n for n in plan["nodes"] if n["selection"] == "primary"}
    facts = {e["id"]: digest for e in log if (digest := material(e))}
    for key, options in (("scope", nodes), ("evidence", facts)):
        ids = advice[key]
        if (not isinstance(ids, list) or not ids or any(not isinstance(i, str) or i not in options for i in ids)
                or len(set(ids)) != len(ids)):
            raise PyramidError(f"Invalid advice {key}")
    if not any(advice["requirement"] in nodes[n]["source_requirements"] for n in advice["scope"]):
        raise PyramidError("Advice has no requirement trace")
    fingerprints = sorted({facts[e] for e in advice["evidence"]})
    key = canonical_sha256([plan["plan_id"], sorted(advice["scope"]), fingerprints])
    history = [e["payload"]["adaptation"] for e in log if "adaptation" in e["payload"]]
    seen = {digest for h in history for digest in h["facts"] if h["disposition"] != "correct"}
    if set(fingerprints) <= seen:
        raise PyramidError("Evidence checkpoint already consumed")
    previous = [h for h in history if h["checkpoint"] == key]
    if not previous and set(fingerprints) <= {d for h in history for d in h["facts"]}:
        raise PyramidError("Do not repackage a previous checkpoint")
    if previous and (len(previous) >= 2 or previous[0]["advice"] != advice):
        raise PyramidError("Correction budget exhausted or recommendation changed")
    return {"checkpoint": key, "facts": fingerprints, "advice": advice, "attempt": len(previous) + 1}


def review_change(paths, plan, state, candidate, package, log):
    if protected(plan) != protected(candidate) or deferrals(plan) != deferrals(candidate):
        raise PyramidError("Advisor cannot redefine the authorized scope")
    if not isinstance(package, dict) or set(package) != {"advice", "review"}:
        raise PyramidError("Supply advice and independent review")
    advice, review = package["advice"], package["review"]
    receipt = checkpoint(plan, log, advice)
    if advice["decision"] not in ("replan", "simplify"):
        raise PyramidError("This recommendation does not authorize replan")
    guard = context_identity(plan, state)["id"]
    if (not isinstance(review, dict) or set(review) != {"candidate", "advice", "verdict", "reason"}
            or review["candidate"] != canonical_sha256(candidate)
            or review["advice"] != canonical_sha256(advice)
            or review["verdict"] not in ("accept", "correct", "reject")
            or not isinstance(review["reason"], str) or not review["reason"].strip()):
        raise PyramidError("Missing or mismatched independent review")
    if receipt["attempt"] == 2:
        previous = next(e["payload"]["adaptation"] for e in log
                        if e["payload"].get("adaptation", {}).get("checkpoint") == receipt["checkpoint"])
        advise_run = previous["runs"][0]
    else:
        advise_run = verified_run(paths, plan, "advise", advice, guard=guard)
    runs = [advise_run, verified_run(paths, plan, "review", review, guard=guard),
            verified_run(paths, plan, "replan", candidate, guard=guard)]
    sessions = [r["model_run"]["observation"]["session"] for r in runs if r]
    if len(sessions) != len(set(sessions)):
        raise PyramidError("Independent sessions required")
    verdict = review["verdict"]
    if verdict == "correct" and receipt["attempt"] == 2:
        verdict = "reject"
    return dict(receipt, review=review, disposition=verdict, runs=runs)

def verify_origin(paths, current):
    """Accept explicit authorizations in order. Legacy history can be partial."""
    from pyramid_history import _records
    starts = (r for r in _records(paths["meta"]) if r["record_type"] == "intent-start")
    initial = next((r["starting_plan"] for r in starts if r["plan_id"] == current["plan_id"]), None)
    if initial is None:
        return
    origin = protected(initial)
    for event in sorted((load_json(p) for p in paths["events"].glob("*.json")),
                        key=lambda e: e["graph_version"]):
        if event["type"] == "plan.replanned" and "authorization" in event["payload"]:
            auth = event["payload"]["authorization"]
            if auth["previous"] != origin:
                raise PyramidError("Broken authorization history")
            origin = auth["authorized"]
    if protected(current) != origin:
        raise PyramidError("Intent differs from authorized baseline")
