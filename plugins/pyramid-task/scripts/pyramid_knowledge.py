"""Project-local, rebuildable knowledge. No inference or model dispatch here."""
import json
from pyramid_errors import PyramidError
from pyramid_files import load_json, project_lock, project_paths
from pyramid_state import canonical_sha256, check_expected_version, require_active, context_identity
from pyramid_storage import load_project, load_assurance_bundle, commit_event
from pyramid_publication import compile_project


def events(paths):
    return sorted((load_json(p) for p in paths["events"].glob("*.json")),
                  key=lambda e: e["graph_version"])


def sources(plan, log):
    refs = {e["id"]: canonical_sha256(e) for e in plan.get("evidence", [])}
    for event in log:
        if event["type"] in ("task.implemented", "audit.pass", "audit.fail", "audit.pending"):
            refs[event["id"]] = canonical_sha256(event["payload"])
    return refs


def scope(plan, baseline):
    return ({n["id"] for n in plan["nodes"]} |
            {r["id"] for r in plan["intent"]["success_evidence"]} |
            {a["id"] for a in (baseline or {}).get("assets", [])})


def require_context(plan, state, expected):
    if not expected:
        raise PyramidError("Supply the current --expected-context")
    check_expected_version(plan, state, {"context_id": expected})
    require_active(state, "record workspace evidence")


def record(root, actor, expected, note):
    paths = project_paths(root)
    with project_lock(paths):
        _, plan, state = load_project(root)
        require_context(plan, state, expected)
        _, baseline, _ = load_assurance_bundle(paths, plan)
        log = events(paths)
        refs = sources(plan, log)
        if (not actor.strip() or not isinstance(note, dict) or
                set(note) != {"kind", "text", "scope", "evidence", "supersedes"} or
                note["kind"] not in ("fact", "lesson", "assumption") or
                not isinstance(note["text"], str) or not note["text"].strip() or len(note["text"]) > 2048):
            raise PyramidError("Invalid knowledge proposal")
        prior = {e["id"] for e in log if e["type"] == "knowledge.recorded"}
        for key, allowed in (("scope", scope(plan, baseline)), ("evidence", refs), ("supersedes", prior)):
            values = note[key]
            if (not isinstance(values, list) or (key != "supersedes" and not values)
                    or any(not isinstance(v, str) or v not in allowed for v in values)
                    or len(set(values)) != len(values)):
                raise PyramidError(f"Invalid knowledge {key}")
        note = dict(note, **{k: sorted(note[k]) for k in ("scope", "evidence", "supersedes")})
        payload = {"note": note, "baseline": canonical_sha256(baseline),
                   "sources": {k: refs[k] for k in note["evidence"]}}
        if any(e["payload"] == payload for e in log):
            raise PyramidError("Duplicate knowledge proposal")
        event = commit_event(paths, state, actor=actor, event_type="knowledge.recorded",
                             node=None, before=None, after=None, payload=payload)
    compile_project(root)
    return {"id": event["id"], "context": context_identity(plan, state)}


def entries(paths, plan, baseline, log, historical):
    for e in plan.get("evidence", []):
        status = "contradictory" if e["contradicts"] else "reported"
        yield e["id"], "fact", e["claim"], e["supports"] + e["contradicts"], status, [e["id"]]
    for a in plan["intent"]["assumptions"]:
        yield a["id"], "assumption", a["statement"], [a.get("validation_node")], "unverified", []
    support = {e["id"]: e["supports"] + e["contradicts"] for e in plan["evidence"]}
    for d in plan.get("decisions", []):
        targets = [t for eid in d["evidence"] for t in support.get(eid, [])]
        if "deferral" in d:
            targets.append(d["deferral"]["node"])
        yield d["id"], "decision", d["choice"], targets, "recorded", d["evidence"]
    notes = [e for e in log if e["type"] == "knowledge.recorded"]
    retired = {k for e in notes for k in e["payload"]["note"]["supersedes"]}
    refs = sources(plan, log)
    for e in reversed(notes):
        p = e["payload"]
        n = p["note"]
        stale = (p["baseline"] != canonical_sha256(baseline) or e["plan_revision"] != plan["revision"]
                 or any(refs.get(k) != v for k, v in p["sources"].items()))
        status = "superseded" if e["id"] in retired else "stale" if stale else "proposed"
        yield e["id"], n["kind"], n["text"], n["scope"], status, n["evidence"]
    if historical:
        from pyramid_history import _records
        for h in _records(paths["meta"]):
            if h["record_type"] != "intent-chronicle":
                continue
            retired = {i for entry in h["journey"].get("lessons", []) for i in entry["note"]["supersedes"]}
            for entry in h["journey"].get("lessons", []):
                note = entry["note"]
                if entry["event"] not in retired and note["kind"] == "lesson":
                    yield (h["record_id"] + "/" + entry["event"], "lesson", note["text"],
                           [], "revalidate", note["evidence"])
            for d in h["ending_plan"].get("decisions", []):
                yield h["record_id"] + "/" + d["id"], "decision", d["choice"], [], "revalidate", d["evidence"]


def size(value):
    return len((json.dumps(value, ensure_ascii=False, indent=2) + "\n").encode())


def view(root, role="advise", focus=None, budget=8192, expected=None, historical=False):
    paths, plan, state = load_project(root)
    check_expected_version(plan, state, {"context_id": expected})
    _, baseline, _ = load_assurance_bundle(paths, plan)
    log = events(paths)
    if role in ("execute", "check") and not focus:
        raise PyramidError("Execution and review require --focus")
    if focus and focus not in scope(plan, baseline) | set(sources(plan, log)):
        raise PyramidError("Unknown knowledge focus")
    result = {"baseline_sha256": canonical_sha256(baseline) if baseline else None,
              "context": context_identity(plan, state), "role": role, "intent": plan["intent"]["id"],
              "status": state["lifecycle"]["status"], "items": [], "omitted": 0}
    rows = []
    for key, node in sorted(state["nodes"].items()):
        if node.get("blocker") and (not focus or focus == key):
            rows.append((key, "blocker", node["blocker"], [key], "current", []))
    rows.extend(entries(paths, plan, baseline, log, historical and not focus))
    provenance = {e["id"]: {"actor": e["actor"], "context": e["context_id"],
                               "supersedes": e["payload"]["note"]["supersedes"]}
                  for e in log if e["type"] == "knowledge.recorded"}
    by_node = {n["id"]: n["source_requirements"] for n in plan["nodes"]}
    result["omitted"] = len(rows)
    if size(result) > budget:
        raise PyramidError("Budget too small for context header")
    for key, kind, text, links, validity, refs in rows:
        related = set(filter(None, links))
        related.update(r for item in list(related) for r in by_node.get(item, []))
        result["omitted"] -= 1
        if focus and focus not in related and focus not in refs:
            continue
        result["items"].append({"id": key, "kind": kind, "text": text, "scope": sorted(related),
                                "validity": validity, "evidence": refs,
                                "source": provenance.get(key, "history" if validity == "revalidate" else
                                                         "state" if kind == "blocker" else "plan")})
        if size(result) > budget:
            result["items"].pop()
            result["omitted"] += 1
    if load_json(paths["head"])["context"] != result["context"]:
        raise PyramidError("Stale workspace view")
    return result
