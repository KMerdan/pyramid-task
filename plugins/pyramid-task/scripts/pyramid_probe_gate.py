"""Decision boundary for execution evidence. No probe is launched by a read or audit."""
from __future__ import annotations

from pyramid_errors import PyramidError
from pyramid_files import listed, load_json, project_paths
from pyramid_graph import node_map
from pyramid_probe import contributors, evidence
from pyramid_probe_spec import has_probes, placeholder, spec_lint
from pyramid_storage import implementation_frontier
from pyramid_trust import claim, judgment_only, propagate
from pyramid_verification import VerificationError, contracts


def _implementations(root, plan, *owners):
    paths = project_paths(root)
    frontier = implementation_frontier(paths)
    workers = contributors(plan, *owners, include_reuse=True)
    if not workers:
        raise VerificationError("proof_gap: no contributing implementation to review")
    for key in workers:
        if key not in frontier:
            raise VerificationError(f"proof_gap: missing implementation for {key}")
        event = load_json(paths["events"] / (frontier[key]["event_id"] + ".json"))
        yield event


def _workers(root, plan, nid):
    owners = {s["owner"].split("/")[0] for s in contracts(plan, nid)}
    return _implementations(root, plan, nid, *owners)


def _independent(plan, workers, reviewers, actor, receipt):
    if "model_policy" in plan:
        if reviewers != {"check"}:
            raise VerificationError("proof_gap: routed endorsements require the Check role")
        if receipt is not None:
            session = receipt.get("observation", {}).get("session")
            if not session or receipt.get("binding", {}).get("role") != "check":
                raise VerificationError("proof_gap: missing independent Check session")
            for event in workers:
                work = event["payload"].get("model_run", {})
                previous = work.get("observation", {}).get("session")
                if not previous or previous == session:
                    raise VerificationError("proof_gap: Check requires a fresh session separate from Execute")
    else:
        if actor is not None and reviewers != {actor}:
            raise VerificationError("proof_gap: review must identify the submitting actor")
        actors = {event["actor"].strip().casefold() for event in workers}
        if any(name.strip().casefold() in actors for name in reviewers):
            raise VerificationError("proof_gap: the implementer cannot endorse their own work")


def _reviewers(root, plan, nid, reviewers, actor, receipt):
    _independent(plan, _workers(root, plan, nid), reviewers, actor, receipt)


def rule_review(root, plan, nid, decisions, *, actor, receipt):
    """Only an actual endorsement of a mandatory execution needs this check."""
    owners = {row["node"] for row in decisions if row["status"] == "passed" and row.get("proof_id")}
    if not owners:
        return
    if "model_policy" in plan:
        if receipt is None:
            raise VerificationError("proof_gap: missing independent Check session")
        reviewers = {"check"}
    else:
        if not isinstance(actor, str) or not actor.strip():
            raise VerificationError("proof_gap: identify an independent reviewer")
        reviewers = {actor}
    # An aggregate may also depend on tasks outside the rule's own scope.
    _independent(plan, _implementations(root, plan, nid, *owners), reviewers, actor, receipt)


def check(root, plan, state, nid, audit=None, *, actor=None, receipt=None):
    """Check a candidate or historical endorsement against current host receipts."""
    strict = has_probes(plan)
    expected = evidence(root, plan, state, nid) if strict else {}
    if strict and audit is not None:
        if actor is not None and (not isinstance(actor, str) or not actor.strip()):
            raise VerificationError("proof_gap: identify an independent reviewer")
        if "model_policy" in plan and actor is not None and not receipt:
            raise VerificationError("proof_gap: missing independent Check session")
    if not expected:
        if audit is not None and "evidence_bundle" in audit:
            raise VerificationError("proof_gap: unexpected execution evidence")
        if strict and audit is not None and (actor is not None or receipt is not None):
            reviewers = {"check"} if "model_policy" in plan else {actor}
            _reviewers(root, plan, nid, reviewers, actor, receipt)
        return
    for key, current in expected.items():
        if current["status"] != "passed":
            raise VerificationError(f"{key}: {current['status']}: {current['reason']}")
    if audit is None:
        return  # Readiness checks execution. A later audit must still endorse it.
    entries = audit.get("evidence_bundle")
    if not isinstance(entries, list) or len(entries) != len(expected):
        raise VerificationError("proof_gap: independently endorse every execution in evidence_bundle")
    reviewers = set()
    for entry in entries:
        if (not isinstance(entry, dict) or set(entry) != {"requirement", "proof_id", "reviewer", "adequacy"}
                or not isinstance(entry["requirement"], str) or entry["requirement"] not in expected
                or entry["proof_id"] != expected.pop(entry["requirement"])["proof_id"]
                or placeholder(entry["adequacy"]) or len(entry["adequacy"]) > 2000
                or placeholder(entry["reviewer"]) or len(entry["reviewer"]) > 200):
            raise VerificationError("proof_gap: supply an exact execution ID and explain adequacy for each probe")
        reviewers.add(entry["reviewer"])
    _reviewers(root, plan, nid, reviewers, actor, receipt)


def upstream(plan, state, nid):
    """Only prior conclusions used by this node contribute to the guard."""
    from pyramid_graph import AUDIT_BLOCKING, edges_from, edges_to
    from pyramid_verification import digest

    deps = {e["to"] for e in edges_from(plan, nid, AUDIT_BLOCKING | {"validated-by"})}
    deps.update(e["from"] for e in edges_to(plan, nid, {"contributes-to"}))
    nodes = node_map(plan)
    return {key: digest(state["nodes"][key].get("last_audit"))
            for key in sorted(deps) if nodes[key]["selection"] == "primary"}


def dispatch_errors(paths, plan, state, node):
    """Apply the existing start edges and revalidate only their upstream conclusions."""
    from pyramid_graph import AUDIT_BLOCKING, START_BLOCKING, edges_from
    from pyramid_proof_io import _proof_errors

    from pyramid_rule_scope import has_mandatory

    probes = has_probes(plan)
    if not probes and not has_mandatory(plan, state):
        return []
    if probes:
        errors = spec_lint(plan)
        if errors:
            return errors
    kinds = AUDIT_BLOCKING if node["kind"] == "audit" else START_BLOCKING
    pending = {edge["to"] for edge in edges_from(plan, node["id"], kinds)}
    required = set()
    while pending:
        nid = pending.pop()
        required.add(nid)
        pending.update(upstream(plan, state, nid).keys() - required)
    blockers = [f"{nid} is no longer verified" for nid in sorted(required)
                if state["nodes"][nid]["verification"] != "passed"]
    if blockers:
        return blockers
    if probes:
        return _proof_errors(paths, plan, state, required, _historical=True)
    from pyramid_rule_gate import errors as rule_errors
    return rule_errors(paths["root"], plan, state, required, historical=True)


def require_current_dependencies(paths, plan, state, node):
    errors = dispatch_errors(paths, plan, state, node)
    if errors:
        raise PyramidError(f"{node['id']} requires current dependency evidence. " + " ".join(errors))


def _audits(root):
    """Look up the committed actor and Check receipt, never fields in worker JSON."""
    latest = {}
    for path in listed(project_paths(root)["events"], ".json"):
        event = load_json(path)
        if event["type"] == "audit.pass":
            nid = event["node"]
            if nid not in latest or event["graph_version"] > latest[nid]["graph_version"]:
                latest[nid] = event
    return latest


def _reviewed(root, plan, state, events, nid):
    record = state["nodes"][nid]
    audit = record.get("last_audit")
    event = events.get(nid)
    if (record["verification"] != "passed" or not audit or not event or not event.get("actor")
            or event["payload"].get("audit") != audit or audit.get("upstream_verdicts") != upstream(plan, state, nid)):
        raise VerificationError(f"proof_gap: {nid} needs an independent audit of the current dependency verdicts")
    check(root, plan, state, nid, audit, actor=event["actor"], receipt=event["payload"].get("model_run"))
    return event


def _waivers(root, plan, state, item):
    """A current owner exception for the exact rule and every named claim."""
    from pyramid_rule_scope import decisions
    from pyramid_rules import records

    rule = item["validity"]
    rid = rule["acceptance_rule"]
    history = records(state.get("rules")).get(rid)
    if not history or history[-1]["statement"] != item["statement"]:
        return []
    linked = set(rule["linked_nodes"])
    approved = {row["node"]: row["exception_id"] for row in decisions(root, plan, state, linked)
                if row["id"] == rid and row["status"] == "exception"
                and row in state["nodes"][row["node"]].get("rule_decisions", [])}
    return sorted(approved.values()) if approved.keys() == linked else []


def assumptions(root, plan, state, *, _events=None):
    """Only a current, independently reviewed validation can discharge an assumption."""
    from datetime import datetime, timezone
    import hashlib

    root = project_paths(root)["root"]
    rows = []
    nodes = node_map(plan)
    checked = {}
    for item in plan["intent"]["assumptions"]:
        rule = item.get("validity", {})
        node = item.get("validation_node")
        record = state["nodes"].get(node, {})
        proofs = [e["proof_id"] for e in (record.get("last_audit") or {}).get("evidence_bundle", [])
                  if e["requirement"] == rule.get("requirement")]
        exceptions = _waivers(root, plan, state, item) if "acceptance_rule" in rule else []
        status = "accepted" if exceptions else "unverified"
        if record.get("verification") == "passed" and proofs:
            if node not in checked:
                if _events is None:
                    _events = _audits(root)
                try:
                    _reviewed(root, plan, state, _events, node)
                    qualified = not judgment_only(nodes[node], contracts(plan, node)) and not any(
                        row["status"] == "exception" for row in record.get("rule_decisions", []))
                    checked[node] = "probe_reviewed" if qualified else "unverified"
                except (VerificationError, OSError):
                    checked[node] = "stale"
            status = checked[node]
        elif rule.get("requirement") and record.get("verification") == "failed":
            status = "refuted"
        for name, expected in rule.get("files", {}).items():
            path = root / name
            try:
                if (path.resolve() != path or not path.is_file() or path.stat().st_size > 32 * 1024 * 1024
                        or hashlib.sha256(path.read_bytes()).hexdigest() != expected):
                    status = "stale"
            except (RuntimeError, OSError):
                status = "stale"
        if "review_by" in rule:
            try:
                deadline = datetime.strptime(rule["review_by"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
                if deadline <= datetime.now(timezone.utc):
                    status = "expired"
            except ValueError:
                status = "expired"
        rows.append({"id": item["id"], "status": status, "validation_node": node,
                     "effect": rule.get("effect", "scoping"), "proof_ids": proofs,
                     "requirement": rule.get("requirement"), "exception_ids": exceptions,
                     "linked_nodes": rule.get("linked_nodes", [node] if node else [])})
    return rows


def assumption_blockers(root, plan, state):
    return _blocking_rows(assumptions(root, plan, state))


def _blocking_rows(rows):
    return [f"{item['id']}: invalidating assumption is {item['status']}. Review its validation and triggers."
            for item in rows
            if item["effect"] == "invalidating" and item["status"] != "probe_reviewed"]


def trust_manifest(root, plan, state, *, line_coverage_ref=None):
    """Only publish a manifest whose exact assumption observations support closure."""
    from pyramid_verification import digest

    events = _audits(root)
    nodes = {}
    for node in plan["nodes"]:
        if node["selection"] != "primary":
            continue
        nid = node["id"]
        try:
            event = _reviewed(root, plan, state, events, nid)
        except (VerificationError, OSError) as exc:
            raise PyramidError(f"Plan cannot close: {exc}") from exc
        audit = state["nodes"][nid]["last_audit"]
        machine = {entry["requirement"]: entry["proof_id"] for entry in audit.get("evidence_bundle", [])}
        exceptions = sorted(d["exception_id"] for d in state["nodes"][nid].get("rule_decisions", [])
                            if d.get("status") == "exception")
        nodes[nid] = claim(node, contracts(plan, nid), event, machine, exceptions, upstream(plan, state, nid),
                           digest(audit))
    rows = assumptions(root, plan, state, _events=events)
    summary = {"schema": "pyramid-trust-manifest-v2", "plan_sha256": digest(plan), "nodes": nodes,
               "trust": propagate(nodes, rows),
               "review_identity": "separate_check_session" if "model_policy" in plan else "declared_actor",
               "assumptions": rows,
               "uncovered": [
                   "Faithfulness of criteria, target selection, mocks and test assertions to user intent.",
                   "OS user, runtime and interpreter, external services and undeclared inputs.",
                   "Assumption validation scope and reviewer identity beyond recorded observations."]}
    if line_coverage_ref is not None:
        summary["line_coverage_ref"] = line_coverage_ref
    errors = _blocking_rows(summary["assumptions"])
    if errors:
        raise PyramidError("Plan cannot close:\n- " + "\n- ".join(errors))
    return {**summary, "close_verify_digest": digest(summary)}
