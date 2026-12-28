"""Best-effort counts for completed routed node stages. Never used to accept evidence."""
from __future__ import annotations

from pyramid_errors import PyramidError
from pyramid_files import load_json, write_json
from pyramid_state import canonical_sha256

FIELDS = ("work", "review", "audit", "focused", "with_findings", "rounds", "last_review_work")


def activity_summary(paths, plan, state):
    from pyramid_model_activity import activity_summary as read_activity
    return read_activity(paths, plan, state)


def activity_path(paths, plan_id, policy_hash, nid):
    return paths["meta"] / "model-runs" / "activity" / (canonical_sha256([plan_id, policy_hash, nid]) + ".json")


def counts(path):
    if path.resolve() != path or (path.exists() and (not path.is_file() or path.stat().st_size > 4096)):
        raise PyramidError("Unsafe local activity counter path")
    if not path.exists():
        return None
    record = load_json(path)
    if (record.keys() != {*FIELDS, "guard", "schema"} or record["schema"] != "pyramid-activity-v1"
            or not isinstance(record["guard"], str)
            or any(type(record[k]) is not int or record[k] < 0 for k in FIELDS)):
        raise PyramidError("Invalid local activity counters")
    return record


def advance(record, binding, artifact, focused):
    """Reviews without intervening work share one round, even for parallel helpers."""
    op = binding["operation"]
    result = dict(record or dict.fromkeys(FIELDS, 0))
    result["schema"] = "pyramid-activity-v1"
    result[op] += 1
    if op != "audit" and result.get("guard") != binding["guard"]:
        result.update(guard=binding["guard"], rounds=0, last_review_work=0)
    result.setdefault("guard", "")
    if op == "review":
        result["focused"] += int(focused)
        if isinstance(artifact.get("findings"), list) and artifact["findings"]:
            result["with_findings"] += 1
            if not result["rounds"] or result["work"] != result["last_review_work"]:
                result["rounds"] += 1
                result["last_review_work"] = result["work"]
    return result


def record_stage(paths, binding, artifact, focused=False):
    """Called under the publication lock. Failed telemetry must never trigger a retry."""
    if not binding.get("node") or binding["operation"] not in ("work", "review", "audit"):
        return
    try:
        path = activity_path(paths, binding["plan_id"], binding["policy_sha256"], binding["node"])
        write_json(path, advance(counts(path), binding, artifact, focused))
    except (OSError, PyramidError, ValueError, RuntimeError):
        return


def activity_view(paths, plan, nid, guard):
    try:
        record = counts(activity_path(paths, plan["plan_id"], canonical_sha256(plan["model_policy"]), nid))
    except (OSError, PyramidError, ValueError, RuntimeError):
        return None
    if not record:
        return None
    rounds = record["rounds"] if record["guard"] == guard else 0
    return {**{key: record[key] for key in FIELDS[:5]}, "rounds": rounds, "triage": rounds >= 2}
