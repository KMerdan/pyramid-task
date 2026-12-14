"""Pure, closed-world validator for the resource declaration protocol."""
from __future__ import annotations

import re

from pyramid_errors import PyramidError

KINDS = ("git.worktree", "docker.container", "docker.network", "docker.image",
         "docker.volume", "temporary", "service", "other")
CHOICES = {
    "kind": KINDS,
    "ownership": ("created-exclusive", "created-shared", "borrowed", "external", "unknown"),
    "scope": ("execution", "task", "intent", "project", "shared"),
    "recovery": ("disposable", "regenerate", "recreate-from-git", "rebuild",
                 "restore-from-archive", "unique", "unknown"),
    "operation": ("reserved", "active", "uncertain", "pending", "failed"),
}
PARTS = {"id", "kind", "owner", "intent", "task", "execution", "scope", "ownership",
         "recovery", "evidence", "identity", "consumers", "operation", "reason"}
TOKEN = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9._-]{0,95}")
HASH = re.compile(r"[0-9a-f]{64}")


def require(condition, message="Invalid local resource record"):
    if not condition:
        raise PyramidError(message)


def token(value):
    require(isinstance(value, str) and TOKEN.fullmatch(value), "Expected an opaque ID")
    return value


def digest(value):
    require(isinstance(value, str) and HASH.fullmatch(value), "Expected a SHA-256 binding")
    return value


def validate(record):
    require(isinstance(record, dict) and record.keys() == PARTS)
    for key, choices in CHOICES.items():
        require(record[key] in choices, "Unsupported resource " + key)
    for key in ("id", "owner", "intent", "reason"):
        token(record[key])
    if record["scope"] == "execution" or record["execution"] is not None:
        token(record["execution"])
    if record["scope"] == "task" or record["task"] is not None:
        token(record["task"])
    for key in ("identity", "evidence"):
        if record[key] is not None:
            digest(record[key])
    holders = record["consumers"]
    require(isinstance(holders, list) and len(holders) <= 256)
    require(sorted({token(actor) for actor in holders}) == holders)
    if record["operation"] == "reserved":
        require(record["identity"] is None and holders == [record["owner"]])
    elif record["operation"] != "uncertain":
        digest(record["identity"])
    if record["operation"] in ("failed", "pending"):
        require(not holders)


def claim(record):
    if record["operation"] in ("reserved", "uncertain"):
        return "unknown"
    return "held" if record["consumers"] else "released"


def confirm(item, native):
    native = digest(native)
    require(item["identity"] in (None, native), "Native identity changed")
    item["identity"] = native


def observe(records, actor, observation):
    """Accept one trusted host observation, with no implicit authorization."""
    require(isinstance(observation, dict) and observation.keys() ==
            {"resource_id", "identity", "result", "receipt"})
    rid = token(observation["resource_id"])
    digest(observation["receipt"])
    require(rid in records and records[rid]["owner"] == actor, "Unknown resource owner")
    item = records[rid]
    result, native = observation["result"], observation["identity"]
    if result == "not-created":
        require(item["identity"] is None and native is None and item["consumers"] == [actor])
        del records[rid]
        return 0
    if result == "offline":
        require(native == item["identity"])
        item["operation"] = "uncertain"
    elif result == "present":
        confirm(item, native)
        require(all(r is item or r["identity"] != native for r in records.values()),
                "Duplicate native resource")
        item["operation"] = "active"
        if not item["consumers"]:
            item["consumers"] = [actor]
    elif result == "removed":
        require(not item["consumers"] and item["identity"] == digest(native)
                and item["operation"] in ("pending", "failed", "uncertain", "active"),
                "Cannot retire a held or mismatched resource")
        del records[rid]
        return 1
    else:
        raise PyramidError("Unsupported observation")
    validate(item)
    return 0


def transition(records, action, actor, rid, values, plan, nodes):
    """Only explicit requests change ownership. Cleanup receipts are separate."""
    if action == "register":
        require(rid not in records, "Resource already registered")
        fields = {"scope", "kind", "ownership", "recovery", "reason"}
        require(fields <= values.keys() <= fields | {"evidence", "execution", "task"})
        if values.get("task") is not None:
            require(token(values["task"]) in nodes, "Unknown resource task")
        records[rid] = dict({"evidence": None, "execution": None, "task": None}, **values,
                            id=rid, intent=plan["plan_id"], owner=actor, consumers=[actor],
                            identity=None, operation="reserved")
    else:
        require(rid in records, "Unknown resource")
        item = records[rid]
        if action == "hold":
            require(values.keys() == {"identity"})
            require(item["operation"] in ("reserved", "active"), "Reconcile before reusing")
            require(item["operation"] != "reserved" or actor == item["owner"],
                    "Only the creator can confirm a reservation")
            confirm(item, values["identity"])
            item["consumers"] = sorted(set(item["consumers"]) | {actor})
            item["operation"] = "active"
        elif action == "release":
            require(values.keys() == {"identity", "reason"})
            require(actor in item["consumers"] and item["operation"] == "active",
                    "Only an active consumer can release its hold")
            confirm(item, values["identity"])
            item["consumers"].remove(actor)
            item["reason"] = token(values["reason"])
        else:
            raise PyramidError("Unsupported resource action")
    validate(records[rid])
    identities = [x["identity"] for x in records.values() if x["identity"]]
    require(len(identities) == len(set(identities)), "Attach consumers to the same resource ID")
