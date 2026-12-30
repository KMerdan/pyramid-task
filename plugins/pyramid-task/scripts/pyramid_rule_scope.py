"""Resolve current project obligations locally from an already validated plan and state.

Scopes come from approved revisions, never a worker-supplied list of rules. A
claim remembers the scoped inputs so that an undeclared change can widen scope.
Only the implementation itself owns a proof; its consumers inspect that proof.
"""
from __future__ import annotations

import os
from pathlib import Path, PurePosixPath
import re
import stat

from pyramid_assurance_rules import asset_ids_for_file
from pyramid_changes import _path_matches
from pyramid_errors import PyramidError
from pyramid_files import _file_sha256, load_json
from pyramid_graph import AUDIT_BLOCKING, EXECUTABLE_KINDS, node_map
from pyramid_local import native
from pyramid_parallel import _patterns_overlap, _task_assets, _task_scopes
from pyramid_rules import in_force, records
from pyramid_verification import digest

MAX_ENTRIES = 4096
MAX_BYTES = 64 * 1024 * 1024
MAX_RULES = 64


def _live(plan, state):
    for rid, chain in sorted(records(state.get("rules")).items()):
        row = chain[-1]
        if in_force(row, plan["plan_id"]) and row["authority"] != "observed" and not row["policy"]:
            yield rid, row


def _file_inputs(root, record):
    """Bound both directory traversal and content hashing. Never follow redirects."""
    scope = record["scope"]["paths"]
    explicit = record.get("probe", {}).get("inputs", [])
    todo, seen, hashes = [], set(), {}
    size = 0
    for pattern in (*scope, *explicit):
        path = PurePosixPath(pattern)
        if path.is_absolute() or ".." in path.parts or "\\" in pattern:
            raise ValueError("Invalid project-relative rule scope")
        base = root
        for part in path.parts:
            if re.search(r"[*?\[]", part):
                break
            base /= part
        todo.append(base)
    while todo:
        path = todo.pop()
        if path in seen:
            continue
        if len(seen) >= MAX_ENTRIES:
            raise ValueError("Too many entries in rule scope")
        seen.add(path)
        rel = path.relative_to(root)
        if {".pyramid", ".git", "__pycache__"}.intersection(rel.parts) or rel.parts[:2] == ("docs", "tasks"):
            continue
        if path.resolve() != path:
            raise ValueError("Linked rule input")
        try:
            info = path.lstat()
        except FileNotFoundError:
            continue
        if stat.S_ISDIR(info.st_mode):
            with os.scandir(path) as entries:
                for entry in entries:
                    if len(todo) + len(seen) >= MAX_ENTRIES:
                        raise ValueError("Too many entries in rule scope")
                    todo.append(path / entry.name)
            continue
        name = rel.as_posix()
        if name in explicit or _path_matches(name, scope):
            size += info.st_size
            if not stat.S_ISREG(info.st_mode) or size > MAX_BYTES:
                raise ValueError("Unsupported or oversized rule input")
            hashes[name] = _file_sha256(path)
    return digest(hashes)


def _snapshot(root, record):
    try:
        return _file_inputs(root, record)
    except (OSError, ValueError, RuntimeError):
        return None


def claim_inputs(project, plan, state, item):
    """Don't reset an earlier observation when a worker changes or retries."""
    inputs = item.get("rule_inputs", {})
    for rid, record in _live(plan, state):
        if rid not in inputs and (record["scope"]["paths"] or record.get("probe")):
            inputs[rid] = _snapshot(project, record)
    if inputs:
        item["rule_inputs"] = inputs


def observe_changes(project, plan, state, item):
    """Freeze changes at submission. Later unrelated work cannot expand this task."""
    previous = item.pop("rule_inputs", {})
    changes = set(item.get("rule_changes", []))
    for rid, rule in _live(plan, state):
        if rid in previous and (previous[rid] is None or previous[rid] != _snapshot(project, rule)):
            changes.add(rid)
    if changes:
        item["rule_changes"] = sorted(changes)


def _affected_assets(project, node, item):
    assurance_file = project / ".pyramid/assurance.json"
    if not assurance_file.exists():
        return _task_assets(node, None)
    assets = _task_assets(node, load_json(assurance_file))
    baseline = load_json(project / ".pyramid/baseline.json")
    for path in (item.get("last_result") or {}).get("changed_files", []):
        if isinstance(path, str):
            assets.update(asset_ids_for_file(baseline, path))
    return assets


def _matches(node, item, rid, record, assets):
    scope = record["scope"]
    components, paths = scope["components"], scope["paths"]
    if not components and not paths:
        yield "whole-" + scope["level"]
    for component in components:
        if component in (node["id"], node["workstream"]):
            yield "component:" + component
        if component in node["source_requirements"]:
            yield "requirement:" + component
        if component in assets:
            yield "asset:" + component
    for pattern in paths:
        for declared in _task_scopes(node):
            if _patterns_overlap(declared, pattern):
                yield "planned:" + declared
        for path in node["agent"].get("required_context", []):
            if isinstance(path, str) and _path_matches(path, [pattern]):
                yield "context:" + path
        for path in (item.get("last_result") or {}).get("changed_files", []):
            if isinstance(path, str) and _path_matches(path, [pattern]):
                yield "changed:" + path
    if rid in item.get("rule_changes", []):
        yield "observed-change"


def _source_status(project, record):
    source = record["source"]
    if source["kind"] != "document":
        return "unchecked"
    from pyramid_rule_io import _documents
    current = _documents(project, [source["location"]], commits=False)[source["location"]]
    if current is None:
        return "missing"
    return "same" if source["verified"] and current["revision"] == source["revision"] else "changed"


def applicable_rules(project, plan, state, node_id):
    """Return (id, record, candidate SHA-256, match reasons) for one direct task."""
    project = Path(project).resolve()
    node = node_map(plan).get(node_id)
    if node is None:
        raise PyramidError(f"Unknown rule target: {node_id}")
    if node["selection"] != "primary" or node["kind"] not in EXECUTABLE_KINDS or "rules" not in state:
        return []
    item = state["nodes"][node_id]
    assets, obligations = _affected_assets(project, node, item), []
    for rid, record in _live(plan, state):
        matches = set(_matches(node, item, rid, record, assets))
        initial = item.get("rule_inputs", {})
        if not matches and rid not in initial:
            continue
        snapshot = _snapshot(project, record)
        if rid in initial and (snapshot is None or snapshot != initial[rid]):
            matches.add("observed-change")
        if not matches:
            continue
        if snapshot is None:
            matches.add("inputs-unavailable")
        # A report cannot hide an earlier ruling or replay its authorization
        # against a byte-for-byte copy at a different project root.
        fingerprint = digest([native(project / ".pyramid"), plan["plan_id"], state["created_at"],
                              state.get("lifecycle", {}).get("restored_from"), node, rid, record,
                              snapshot, item.get("last_result"), item.get("last_reopen")])
        obligations.append((rid, record, fingerprint, sorted(matches)))
    return obligations


def probe_binding(project, plan, state, node_id, rule_id):
    for rid, record, fingerprint, reasons in applicable_rules(project, plan, state, node_id):
        if rid == rule_id and record["authority"] == "mandatory" and "probe" in record:
            if "inputs-unavailable" in reasons or _source_status(Path(project).resolve(), record) in {"changed", "missing"}:
                raise PyramidError(f"{rid} source or inputs unavailable. Review inspect --rules before running.")
            return {**record, "id": rid}, fingerprint
    raise PyramidError(f"No applicable approved probe for {rule_id} on {node_id}")


def targets(plan, node_id):
    """Traverse the same contributing and required claims used for evidence."""
    if not node_id:
        return sorted(n["id"] for n in plan["nodes"] if n["selection"] == "primary")
    nodes = node_map(plan)
    if node_id not in nodes:
        raise PyramidError(f"Unknown rule target: {node_id}")
    pending, seen = [node_id], set()
    adjacency = {}
    for edge in plan["edges"]:
        if edge["type"] == "contributes-to":
            adjacency.setdefault(edge["to"], []).append(edge["from"])
        elif edge["type"] in AUDIT_BLOCKING | {"validated-by"}:
            adjacency.setdefault(edge["from"], []).append(edge["to"])
    while pending:
        nid = pending.pop()
        if nid in seen or nodes[nid]["selection"] != "primary":
            continue
        seen.add(nid)
        pending.extend(adjacency.get(nid, ()))
    return sorted(seen)


def decision(project, plan, state, nid, rid, record, fingerprint, reasons):
    """Return the fresh decision, never a worker claim or earlier verdict."""
    result = dict(node=nid, id=rid, revision=record["revision"], fingerprint=fingerprint,
                  proof_id=None, status="advisory", reason="Carry this decision into planning and review.")
    if record["authority"] != "mandatory":
        return result
    result["status"] = "proof_gap"
    if _source_status(project, record) in ("changed", "missing"):
        return dict(result, reason="Review the changed or missing policy source before acceptance.")
    if "inputs-unavailable" in reasons:
        return dict(result, reason="Check inaccessible, redirected or oversized inputs and narrow the approved scope.")
    if not record.get("probe"):
        return dict(result, reason="Review an executable probe in replan before accepting this obligation.")
    return dict(result, reason=f"Check the approved probe for {rid} on {nid}.")


def inspection(project, plan, state, report, node_id, *, full=False):
    rows = []
    active = set()
    old = []
    for nid in targets(plan, node_id):
        item = state["nodes"][nid]
        old.extend(item.get("rule_decisions", []))
        for rid, record, fingerprint, reasons in applicable_rules(project, plan, state, nid):
            active.add(rid)
            outcome = decision(project, plan, state, nid, rid, record, fingerprint, reasons)
            rows.append({**outcome, "matches": reasons})
    blockers = [f"{row['node']} {row['id']} ({row['status']}): {row['reason']}" for row in rows
                if row["status"] not in ("advisory", "passed", "exception")]
    limit = len(rows) if full else MAX_RULES
    history_limit = len(old) if full else MAX_RULES
    visible = {row["id"] for row in rows[:limit]}
    report["rules"] = [row for row in report["rules"] if row["id"] in visible]
    report["conflicts"] = [pair for pair in report["conflicts"] if active.intersection(pair["rules"])]
    report["applicability"] = {
        "target": node_id, "current": rows[:limit], "omitted": max(0, len(rows) - limit),
        "historical": old[:history_limit], "historical_omitted": max(0, len(old) - history_limit),
        "change_information": "reported" if isinstance(
            (state["nodes"][node_id].get("last_result") or {}).get("changed_files"), list) else "unreported",
        "blockers": blockers[:limit], "blockers_omitted": max(0, len(blockers) - limit),
        "next_action": "Read --full for omitted obligations." if len(rows) > limit else
                       (blockers[0] if blockers else "Continue with normal verification."),
    }
    return report
