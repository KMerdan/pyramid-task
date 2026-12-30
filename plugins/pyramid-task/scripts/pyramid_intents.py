"""Construct user-facing intent rows from a closed set of inventory observations."""
from __future__ import annotations

from collections import Counter, defaultdict

from pyramid_errors import PyramidError
from pyramid_state import canonical_sha256


def lineage(value):
    seen = value["observation"]
    origin = (seen["revision"]["ledger"] or {}).get("origin")
    genesis = seen["identities"]["intent"]["genesis"]
    return origin or (genesis or {}).get("sha256")


def eligible_copies(copies, found, saved):
    """Explicit examples and backups are evidence of a copy, never a competing live root."""
    from pathlib import Path
    from pyramid_intent_sources import classify

    count = 0
    for key in copies:
        role = found[key]["role"] if key in found else classify(Path(saved[key]["observation"]["path"]))
        if role not in ("backup", "example"):
            count += 1
    return count


def classify_copies(found, saved):
    """A common history can identify a candidate. It cannot establish a move."""
    by_origin = defaultdict(dict)
    for records in (saved, {key: item["value"] for key, item in found.items()}):
        for key, value in records.items():
            if lineage(value):
                by_origin[lineage(value)][key] = value["observation"]["revision"]["context_id"]
    contexts = {origin: Counter(group.values()) for origin, group in by_origin.items()}
    eligible = {}
    for key, item in found.items():
        copies = by_origin[lineage(item["value"])]
        if len(copies) > 1:
            totals = contexts[lineage(item["value"])]
            same = totals[copies[key]] > 1
            if len(totals) > 1:
                item["reasons"].append("divergent-copies")
            if same:
                item["reasons"].append("matching-copy")
            if key not in saved and item["role"] == "project":
                origin = lineage(item["value"])
                if origin not in eligible:
                    eligible[origin] = eligible_copies(copies, found, saved)
                if eligible[origin] > 1:
                    item["role"] = "copy-candidate"


def selector(value):
    return value["observation"]["identities"]["intent"]["id"]


def describe(item):
    value = item["value"]
    seen = value["observation"]
    plan_id = seen["identities"]["intent"]["plan_id"]
    revision = seen["revision"]
    role = item["role"]
    life = revision["lifecycle"]
    location = item["location"]
    reasons = list(item["reasons"])
    fresh = "paths" in item
    ready = item.get("closure_ready")
    unfinished = value["unfinished"]
    counts = Counter(r["execution"] for r in unfinished)
    hidden = item.get("dismissed", False)
    if hidden:
        reasons.append("dismissed-locally")
        action = "review-undismiss"
    elif role != "project":
        reasons.append(role)
        action = "review-candidate"
    elif not fresh:
        action = "locate-source-or-backup"
    elif location == "moved":
        reasons.append("verified-move")
        action = "review-relink"
    elif life != "active":
        action = "review-restore" if life == "archived" else "inspect-history"
    elif ready:
        reasons.append("ready-to-close")
        action = "review-close"
    elif counts["paused"]:
        reasons.append("paused")
        action = "inspect-continuation"
    elif counts["working"]:
        reasons.append("working")
        action = "inspect-lease"
    elif counts["implemented"] or not unfinished:
        reasons.append("verification-pending")
        action = "inspect-audit"
    else:
        reasons.append("unfinished")
        action = "inspect-ready"
    return dict(
        selector=selector(value), plan_id=plan_id, title=value["title"][:256], path=seen["path"],
        role=role, lifecycle=life, location=location, freshness="verified" if fresh else "last_known",
        active=role == "project" and life == "active" and fresh,
        possible_orphan="possible-orphan" in reasons, dismissed=hidden,
        graph_version=revision["graph_version"], last_activity=value["last_activity"],
        validated_at=value["validated_at"], closure_ready=ready, archive_id=value["archive_id"],
        closure_cycles=sum(r["record_type"] == "intent-chronicle" and r["plan_id"] == plan_id
                           for r in value["history"]),
        unfinished_count=len(unfinished), paused_count=counts["paused"],
        reasons=list(dict.fromkeys(reasons)), next_action=action)


def rows(item):
    row = describe(item)
    yield row
    # One project-local history row per intent. Repeated closures are cycles.
    history = Counter(e["plan_id"] for e in item["value"]["history"]
                      if e["record_type"] == "intent-chronicle" and e["plan_id"] != row["plan_id"])
    project = item["value"]["observation"]["identities"]["project"]["id"]
    for plan_id, count in history.items():
        yield dict(row, selector=canonical_sha256(["history", project, plan_id]),
                   plan_id=plan_id, title=None, dismissed=False, role="history", lifecycle="historical", active=False,
                   graph_version=None, last_activity=None, closure_ready=False, archive_id=None,
                   closure_cycles=count, unfinished_count=0, paused_count=0, possible_orphan=False,
                   reasons=["historical"] + [r for r in row["reasons"] if r == "newer-than-index"],
                   next_action="inspect-history")


def select(rows, query):
    matches = [row for row in rows if row["selector"] == query]
    if not matches:
        matches = [row for row in rows if row["plan_id"] == query]
    if len(matches) != 1:
        raise PyramidError("Missing or ambiguous intent. Use one exact selector from intents --all. "
                           "For newer work, use intents show SELECTOR --root DIR or reconcile with "
                           "intents discover --root DIR --apply")
    return matches[0]


def attention(row):
    return not row["dismissed"] and row["role"] != "history" and (
        row["lifecycle"] == "active" or bool(row["reasons"]))


def diagnose(found, coverage):
    for item in found.values():
        seen = item["value"]["observation"]
        if item["location"] == "absent" and seen["revision"]["lifecycle"] == "active":
            if (not coverage.gaps and item["role"] == "project"
                    and not {"matching-copy", "divergent-copies"}.intersection(item["reasons"])):
                item["reasons"].append("possible-orphan")
            else:
                item["reasons"].append("loss-unconfirmed")
