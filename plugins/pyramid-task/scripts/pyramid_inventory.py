"""A private, reference-only projection of a validated V3 commit."""
from __future__ import annotations

import re

from pyramid_errors import PyramidError
from pyramid_graph import EXECUTABLE_KINDS
from pyramid_identity import AUTHORITY, HASH, check_prior, text
from pyramid_state import canonical_sha256, context_identity

SCHEMA = "pyramid-inventory-record-v1"
# Titles and actor names are display labels, never commands or credential fields.
SENSITIVE = re.compile(
    r"[\x00-\x1f\x7f`]|\$\(|://[^/\s]+@|-----BEGIN .*PRIVATE KEY|"
    r"\b(?:password|passwd|secret|token|api[_-]?key|authorization)\s*[:=]|"
    r"\b(?:bearer\s+|gh[pousr]_|github_pat_|sk-|AKIA)[a-z0-9_./+-]{8,}", re.I)


def label(value):
    if value is None:
        return None
    return "[redacted]" if SENSITIVE.search(text(value)) else value


def reference(value):
    return None if value is None else text(value)


def unfinished(plan, state):
    """Only current executable work. Resource consumers are a separate authority."""
    rows = []
    for node in sorted(plan["nodes"], key=lambda n: n["id"]):
        item = state["nodes"][node["id"]]
        if (node["kind"] not in EXECUTABLE_KINDS or node["selection"] != "primary"
                or item["execution"] == "superseded" or item["verification"] == "passed"):
            continue
        last = item.get("last_handoff") or {}
        rows.append(dict(
            id=node["id"], execution=item["execution"], verification=item["verification"],
            owner=label(item.get("owner")), lease_expires_at=reference(item.get("lease_expires_at")),
            active_handoff_id=reference(item.get("active_handoff_id")),
            paused_by=label(item.get("paused_by")), pause_mode=item.get("pause_mode"),
            last_handoff_id=reference(last.get("id")), last_paused_by=label(last.get("paused_by"))))
    return rows


def record(observation, plan, state, entries):
    check_prior(observation)
    revision = observation["revision"]
    checkout = observation["identities"]["checkout"]
    if (not checkout or not checkout["registered"] or not revision["event"]
            or observation["identities"]["intent"]["plan_id"] != plan["plan_id"]
            or context_identity(plan, state)["id"] != revision["context_id"]):
        raise PyramidError("Unverified inventory source")
    lifecycle = state.get("lifecycle") or {}
    history = [{key: text(entry[key]) for key in ("record_id", "record_type", "plan_id", "sha256")}
               for entry in entries]
    value = dict(
        schema=SCHEMA, authority=AUTHORITY, freshness="last_known", observation=observation,
        title=label(plan["title"]), last_activity=revision["event"]["at"],
        validated_at=observation["observed_at"], archive_id=reference(lifecycle.get("archive_id")),
        restored_from=reference(lifecycle.get("restored_from")), history=history,
        unfinished=unfinished(plan, state))
    return dict(value, digest=canonical_sha256(value))


def moved_workspace(record, root):
    origin = record.get("workspace_origin") or canonical_sha256(record["observation"]["path"])
    return origin != canonical_sha256(str(root))


def carry_workspace(value, previous):
    """Remember a move for this intent without persisting the private draft or its locator."""
    if previous:
        old, new = previous["observation"], value["observation"]
        if (old["identities"]["intent"]["id"] == new["identities"]["intent"]["id"]
                and moved_workspace(previous, new["path"])):
            body = {k: v for k, v in value.items() if k != "digest"}
            body["workspace_origin"] = previous.get("workspace_origin") or canonical_sha256(old["path"])
            return dict(body, digest=canonical_sha256(body))
    return value


def check(value):
    """Detect torn or edited local records before using their identity as a prior."""
    body = dict(value)
    digest = body.pop("digest", None)
    if (body.get("schema") != SCHEMA or body.get("authority") != AUTHORITY
            or body.get("freshness") != "last_known" or canonical_sha256(body) != digest):
        raise PyramidError("Damaged inventory record")
    if "workspace_origin" in body:
        text(body["workspace_origin"], HASH)
    check_prior(body["observation"])
    return value
