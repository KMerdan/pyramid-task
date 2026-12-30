"""A rule owner may excuse one specific obligation on one candidate.

Authority comes from the approved rule revision. A worker result cannot carry
a grant. The CLI uses the same explicit owner attestation boundary as replan.
"""
from __future__ import annotations

from datetime import datetime, timezone
import re

from pyramid_errors import PyramidError
from pyramid_files import parse_time, project_lock, project_paths, utc_now
from pyramid_local import native
from pyramid_rule_transaction import publication
from pyramid_rules import records
from pyramid_state import canonical_sha256, context_identity, require_active
from pyramid_storage import commit_event, load_project


def _owner(record):
    grant = record.get("authorization") or {}
    if (record.get("allow_exception") is True and record["authority"] == "mandatory"
            and record["status"] == "active" and grant.get("kind") == "owner"):
        owner = grant["approved_by"]
        if owner.strip().casefold() not in {"model", "monitor", "assistant", "worker", "check", "agent"}:
            return owner
    return None


def _project(project):
    paths = project_paths(project)
    if paths["meta"].is_symlink():
        raise PyramidError("A redirected project cannot authorize an exception")
    return canonical_sha256([native(paths["root"]), native(paths["meta"])])


def applicable(project, plan, state, record, node_id, fingerprint, *, now=None):
    """Return only a current decision. Never turn a waiver into test evidence."""
    grants = state["nodes"][node_id].get("rule_exceptions", {})
    if not grants or not _owner(record):
        return None
    current = records(state.get("rules"))
    for rid, grant in grants.items():
        if rid not in current or current[rid][-1] != record:
            continue
        if (grant["candidate_sha256"] != fingerprint or grant["revision"] != record["revision"]
                or grant["approved_by"] != _owner(record) or grant["node"] != node_id
                or grant["plan_id"] != plan["plan_id"] or grant["project_sha256"] != _project(project)):
            continue
        at = now or datetime.now(timezone.utc)
        if parse_time(grant["granted_at"]) <= at < parse_time(grant["expires_at"]):
            return {field: grant[field] for field in ("id", "reason", "expires_at")}
    return None


def add_commands(sub):
    cmd = sub.add_parser("rule-exception", help="Preview, authorize or revoke one scoped rule exception")
    cmd.add_argument("--project", required=True)
    cmd.add_argument("--rule", required=True)
    cmd.add_argument("--revision", required=True, type=int)
    cmd.add_argument("--node", required=True)
    cmd.add_argument("--actor", required=True)
    cmd.add_argument("--reason", required=True)
    action = cmd.add_mutually_exclusive_group(required=True)
    action.add_argument("--until", metavar="UTC", help="Exclusive expiry in UTC, e.g. 2030-01-01T00:00:00Z")
    action.add_argument("--revoke", metavar="ID", help="Exact identifier of the grant to revoke")
    mode = cmd.add_mutually_exclusive_group(required=True)
    mode.add_argument("--preview", action="store_true")
    mode.add_argument("--apply", action="store_true")
    cmd.add_argument("--approved-by")
    cmd.add_argument("--approval-reference", help="Opaque owner decision reference")
    cmd.add_argument("--expected-preview", help="Exact approved preview_sha256")
    cmd.add_argument("--json", action="store_true")


def _review(args, paths, plan, state, now):
    from pyramid_rule_scope import applicable_rules, _source_status

    require_active(state, "change rule exceptions")
    if not all(s.strip() and len(s) <= 2000 for s in (args.reason, args.actor)):
        raise PyramidError("An actor and a reason of 1–2000 characters are required")
    root = paths["root"]
    node = state["nodes"].get(args.node)
    if node is None:
        raise PyramidError("Unknown exception target")
    previous = node.get("rule_exceptions", {}).get(args.rule)
    decision = dict(node=args.node, rule=args.rule, revision=args.revision, plan_id=plan["plan_id"],
                    project_sha256=_project(root), reason=args.reason, actor=args.actor)
    if args.revoke is not None:
        if not previous or previous["id"] != args.revoke or previous["revision"] != args.revision:
            raise PyramidError("No matching rule exception to revoke")
        if previous["project_sha256"] != decision["project_sha256"]:
            raise PyramidError("The exception belongs to a different project")
        decision.update(action="revoke", approved_by=previous["approved_by"], revokes=args.revoke)
    else:
        expiry = parse_time(args.until)
        if (not re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", args.until)
                or expiry is None or expiry <= parse_time(now)):
            raise PyramidError("Supply a future UTC expiration as YYYY-MM-DDTHH:MM:SSZ")
        match = next((row for row in applicable_rules(root, plan, state, args.node) if row[0] == args.rule), None)
        if not match or match[1]["revision"] != args.revision:
            raise PyramidError("The requested revision does not apply to this node")
        _, record, fingerprint, reasons = match
        if not _owner(record):
            raise PyramidError("This rule does not authorize exceptions")
        if "inputs-unavailable" in reasons or _source_status(root, record) in {"missing", "changed"}:
            raise PyramidError("Reconcile the rule source and inputs before granting an exception")
        if applicable(root, plan, state, record, args.node, fingerprint, now=parse_time(now)):
            raise PyramidError("Revoke the current exception before replacing it")
        decision.update(action="grant", approved_by=_owner(record), candidate_sha256=fingerprint,
                        expires_at=args.until, scope=record["scope"], obligation=record["obligation"])
    if args.actor.strip().casefold() == decision["approved_by"].strip().casefold():
        raise PyramidError("The submitting actor cannot approve the exception")
    material = {"context": context_identity(plan, state), "decision": decision}
    return {**material, "preview_sha256": canonical_sha256(material)}, previous


def _authorize(args, preview):
    if args.expected_preview != preview["preview_sha256"]:
        raise PyramidError("Review and approve the exact current exception preview")
    if args.approved_by != preview["decision"]["approved_by"]:
        raise PyramidError("Only the rule's approving owner may authorize this decision")
    ref = args.approval_reference or ""
    if (not re.fullmatch(r"[\w#][\w.:#@+-]{0,254}", ref)
            or ref.casefold().endswith((".json", ".jsonl", ".md"))
            or ref.casefold() in {"model", "worker", "monitor", "check", "assistant", args.node.casefold()}):
        raise PyramidError("Supply a separate owner decision reference, never a result file or model output")


def run(args):
    paths = project_paths(args.project)
    if not paths["plan"].is_file() or paths["meta"].is_symlink():
        raise PyramidError("An existing project with a local .pyramid directory is required")
    if not args.apply:
        paths, plan, state = load_project(args.project, recover=False)
        preview, _ = _review(args, paths, plan, state, utc_now())
        return {"schema": "pyramid-rule-exception-v1", "status": "preview", **preview}, 0
    with project_lock(paths):
        paths, plan, state = load_project(args.project)
        now = utc_now()
        preview, previous = _review(args, paths, plan, state, now)
        _authorize(args, preview)
        item = state["nodes"][args.node]
        claims = item.setdefault("rule_exceptions", {})
        decision = preview["decision"]
        approval = dict(approval_reference=args.approval_reference, preview_sha256=preview["preview_sha256"])
        if args.revoke is not None:
            del claims[args.rule]
            if not claims:
                del item["rule_exceptions"]
            grant = None
        else:
            grant = {k: v for k, v in decision.items() if k not in ("scope", "obligation", "action")}
            grant.update(granted_at=now, **approval)
            grant["id"] = canonical_sha256(grant)
            claims[args.rule] = grant
        event_type = "rule.exception-revoked" if args.revoke else "rule.exception-granted"
        with publication(paths, plan, state["rules"], event_type):
            event = commit_event(paths, state, actor=args.actor, node=args.node, event_type=event_type,
                                 before=previous, after=grant, payload={"rule_exception": {**decision, **approval}})
    from pyramid_publication import compile_project
    compile_project(args.project)
    return {"schema": "pyramid-rule-exception-v1", "status": "revoked" if args.revoke else "granted",
            **preview, "event": event}, 0
