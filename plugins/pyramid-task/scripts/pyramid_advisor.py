"""Read-only trigger projection and auditable advice dispositions."""
from pyramid_adaptation import checkpoint, material, review_change
from pyramid_errors import PyramidError
from pyramid_files import project_lock, project_paths
from pyramid_knowledge import events, require_context
from pyramid_model_receipts import verified_run
from pyramid_publication import compile_project
from pyramid_state import canonical_sha256, context_identity
from pyramid_storage import commit_event, load_project


def signals(root):
    paths, plan, state = load_project(root)
    log = events(paths)
    history = []
    used = set()
    for e in log:
        entry = e["payload"].get("adaptation")
        if entry:
            used.update(entry["facts"])
            history.append({"id": e["id"], "decision": entry["advice"]["decision"],
                            "disposition": entry["disposition"], "attempt": entry["attempt"]})
    current = {}
    failures = {}
    for e in log:
        digest = material(e)
        if not digest or digest in used:
            continue
        result = e["payload"].get("result") or e["payload"].get("audit", {})
        trigger = None
        if result.get("suggested_graph_changes"):
            trigger = "graph-change"
        if e["type"] == "audit.fail":
            if e["node"] in failures and failures[e["node"]] != digest:
                trigger = "repeated-failure"
            failures[e["node"]] = digest
        if any(c.get("failure_class") in ("planning_defect", "proposition_defect", "axiom_conflict")
               for c in result.get("checks", [])):
            trigger = "contract"
        if trigger:
            current[digest] = {"event": e["id"], "node": e["node"], "trigger": trigger}
    if state["lifecycle"]["status"] != "active":
        current.clear()
    return {"context": context_identity(plan, state), "signals": list(current.values()),
            "recent": history[-10:], "omitted": max(0, len(history) - 10)}


def record_advice(root, actor, expected, advice, review=None, candidate=None):
    paths = project_paths(root)
    with project_lock(paths):
        _, plan, state = load_project(root)
        require_context(plan, state, expected)
        if not actor.strip():
            raise PyramidError("Specify an actor")
        log = events(paths)
        entry = checkpoint(plan, log, advice)
        if advice["decision"] in ("replan", "simplify"):
            if candidate is None or review is None:
                raise PyramidError("Review and candidate required")
            entry = review_change(paths, plan, state, candidate, {"advice": advice, "review": review}, log)
            if entry["disposition"] == "accept":
                raise PyramidError("Submit accepted changes through replan --advice")
        else:
            if review is not None or candidate is not None:
                raise PyramidError("Unexpected candidate or review")
            run = verified_run(paths, plan, "advise", advice, guard=expected)
            entry.update(disposition="recorded", runs=[run])
        event = commit_event(paths, state, actor=actor, event_type="advice.recorded", node=None,
                             before=None, after=None, payload={"adaptation": entry})
    compile_project(root)
    return {"id": event["id"], "disposition": entry["disposition"], "context": context_identity(plan, state)}


def digests(advice, candidate):
    return {"advice": canonical_sha256(advice), "candidate": canonical_sha256(candidate)}
