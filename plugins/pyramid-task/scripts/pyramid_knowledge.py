"""Bounded project-local references for an explicitly requested node."""
from __future__ import annotations

import json

from pyramid_errors import PyramidError
from pyramid_graph import node_map
from pyramid_state import canonical_sha256, context_identity


LIMIT = 8192
MAX_ITEMS = 14


def _size(value):
    return len((json.dumps(value, ensure_ascii=False, indent=2) + "\n").encode())


def _sources(plan, item, nid):
    path = f"state.json#/nodes/{nid}"
    if item.get("blocker"):
        yield "blocker", path + "/blocker", item["blocker"], "current_state"
    for key in ("last_audit", "last_result"):
        record = item.get(key)
        schema = "audit-result-v1" if key == "last_audit" else "agent-result-v1"
        if not isinstance(record, dict) or record.get("schema") != schema:
            continue
        notes = record.get("continuation_notes", [])
        if isinstance(notes, list):
            for i, note in enumerate(notes):
                if isinstance(note, str) and note.strip():
                    yield "note", f"{path}/{key}/continuation_notes/{i}", note, "recheck"
        if key == "last_audit":
            for i, check in enumerate(record.get("checks", [])):
                yield "check", f"{path}/{key}/checks/{i}", check, "recheck"

    linked = set()
    for i, ev in enumerate(plan.get("evidence", [])):
        if nid in ev.get("supports", []) or nid in ev.get("contradicts", []):
            linked.add(ev["id"])
            yield "evidence", f"plan.json#/evidence/{i}", ev, "recheck"
    for i, decision in enumerate(plan.get("decisions", [])):
        if linked.intersection(decision.get("evidence", [])):
            yield "decision", f"plan.json#/decisions/{i}", decision, "current_plan"
    for i, assumption in enumerate(plan["intent"].get("assumptions", [])):
        if isinstance(assumption, dict) and assumption.get("validation_node") == nid:
            yield "assumption", f"plan.json#/intent/assumptions/{i}", assumption, "recheck"


def knowledge(plan, state, nid):
    node = node_map(plan).get(nid)
    if not node:
        raise PyramidError(f"Unknown knowledge target: {nid}")
    item = state["nodes"][nid]
    view = {
        "schema": "pyramid-knowledge-v1", "context": context_identity(plan, state),
        "node": nid, "selection": node["selection"], "verification": item["verification"],
        "authority": "reference_only", "items": [], "omitted": 0,
    }
    for kind, source, value, freshness in _sources(plan, item, nid):
        if len(view["items"]) == MAX_ITEMS:
            view["omitted"] += 1
            continue
        entry = {"kind": kind, "source": ".pyramid/" + source, "freshness": freshness,
                 "sha256": canonical_sha256(value), "value": value}
        view["items"].append(entry)
        # Reserve space for the omission count. Never cut a source record in half.
        if _size(view) > LIMIT - 20:
            view["items"].pop()
            view["omitted"] += 1
    if _size(view) > LIMIT:
        raise PyramidError("Knowledge target identity exceeds the bounded view")
    return view
