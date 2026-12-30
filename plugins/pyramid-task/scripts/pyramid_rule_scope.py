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
from pyramid_rules import MAX_ENTRIES, MAX_RULES, compact_view, in_force, records
from pyramid_verification import _relative, digest

MAX_BYTES = 64 * 1024 * 1024


def _live(plan, state):
    for rid, chain in sorted(records(state.get("rules")).items()):
        row = chain[-1]
        if in_force(row, plan["plan_id"]) and row["authority"] != "observed" and not row["policy"]:
            yield rid, row


def has_mandatory(plan, state):
    return bool(state.get("rules")) and any(row["authority"] == "mandatory" for _, row in _live(plan, state))


def _file_inputs(root, record, candidate=()):
    """Bound both directory traversal and content hashing. Never follow redirects."""
    scope = [*record["scope"]["paths"], *candidate]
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
            if not _relative(name) or not stat.S_ISREG(info.st_mode) or size > MAX_BYTES:
                raise ValueError("Unsupported or oversized rule input")
            hashes[name] = _file_sha256(path)
    return hashes


def _snapshot(root, record, candidate=()):
    try:
        return _file_inputs(root, record, candidate)
    except (OSError, ValueError, RuntimeError):
        return None


def _observed(record, initial, current):
    """Return watched path transitions, or None when attribution is uncertain."""
    if not isinstance(initial, dict):
        # Earlier claims have only an aggregate digest. They cannot attest to particular edits.
        return {} if current is not None and initial == digest(current) else None
    before = initial["files"]
    if current is None or initial["revision"] != record["revision"]:
        return None
    return {path: digest([before.get(path), current.get(path)]) for path in before.keys() | current.keys()
            if before.get(path) != current.get(path)}


def _claim_node(plan, state, item):
    return next(node for node in plan["nodes"] if state["nodes"][node["id"]] is item)


def _attributions(plan, state, item, rid, initial, delta):
    """Bind authorized edits to overlapping observations before later work replaces a result."""
    writer = _claim_node(plan, state, item)
    if writer["selection"] != "primary" or writer["kind"] not in EXECUTABLE_KINDS:
        return
    declared = (item.get("last_result") or {}).get("changed_files") or []
    allowed = ["root/" + p.removeprefix("./") for p in writer["agent"]["allowed_write_scope"]]
    edits = [path for path in sorted(delta) if path in declared and path == path.rstrip()
             and _path_matches("root/" + path, allowed)]
    if not edits:
        return
    for nid, other in sorted(state["nodes"].items()):
        if other is item:
            continue
        watch = other.get("rule_inputs", {}).get(rid)
        changes = other.get("rule_changes")
        row = changes.get(rid) if isinstance(changes, dict) else None
        for path in edits:
            # Either task may submit first. An open watch must start
            # on the identical bytes. A closed one must attest to both endpoints.
            if (other["execution"] in {"working", "paused"} and isinstance(watch, dict)
                    and watch["revision"] == initial["revision"]
                    and watch["files"].get(path) == initial["files"].get(path)):
                started = watch["version"]
            elif (row and row["revision"] == initial["revision"] and row["version"] > initial["version"]
                  and row["observed"].get(path) == delta[path]):
                started = row["started"]
            else:
                continue
            yield digest([nid, rid, initial["revision"], started, path, delta[path]])


def _unassigned(plan, state, item, rid, revision, started, observed):
    """Keep every unaccounted edit. A later repair cannot change its historical ownership."""
    if not observed:
        return observed
    nid = _claim_node(plan, state, item)["id"]
    reported = (item.get("last_result") or {}).get("changed_files") or []
    changed = dict(observed)
    tokens = {path: digest([nid, rid, revision, started, path, value])
              for path, value in observed.items() if path not in reported}
    for peer in plan["nodes"]:
        if peer["id"] == nid or peer["selection"] != "primary" or peer["kind"] not in EXECUTABLE_KINDS:
            continue
        changes = state["nodes"][peer["id"]].get("rule_changes")
        row = changes.get(rid) if isinstance(changes, dict) else None
        if row and row.get("attributions"):
            assigned = set(row["attributions"])
            for path in set(changed).intersection(tokens, row["paths"]):
                if tokens[path] in assigned:
                    del changed[path]
    return changed


def _remember(plan, state, item, rid, record, initial, delta, *, submitted):
    if delta == {}:
        return
    changes = item.get("rule_changes", {})
    if isinstance(changes, list):
        changes = dict.fromkeys(changes)  # Legacy observations cannot be narrowed safely.
    if delta is None or (rid in changes and changes[rid] is None):
        changes[rid] = None
    else:
        prior = changes.get(rid, {})
        paths = sorted(set(prior.get("paths", [])).union(delta))
        assigned = dict.fromkeys(prior.get("attributions", []))
        if submitted:
            for key in _attributions(plan, state, item, rid, initial, delta):
                if len(assigned) >= MAX_ENTRIES:
                    break  # Further edits remain unresolved.
                assigned[key] = None
        changes[rid] = (dict(revision=record["revision"], started=initial["version"],
                             version=state["graph_version"] + 1, paths=paths, attributions=list(assigned),
                             observed=delta if submitted else {}) if len(paths) <= MAX_ENTRIES else None)
    item["rule_changes"] = changes


def claim_inputs(project, plan, state, item):
    """Keep the original baseline on retries. Freeze the old scope before watching a new one."""
    inputs = item.get("rule_inputs", {})
    for rid, record in _live(plan, state):
        initial = inputs.get(rid)
        if isinstance(initial, dict) and initial["revision"] != record["revision"]:
            chain = records(state["rules"])[rid]
            if initial["revision"] > len(chain):
                raise PyramidError(f"{rid}: watch refers to a missing rule revision")
            previous = chain[initial["revision"] - 1]
            delta = _observed(previous, initial, _snapshot(project, previous))
            delta = _unassigned(plan, state, item, rid, previous["revision"], initial["version"], delta)
            _remember(plan, state, item, rid, previous, initial, delta, submitted=False)
            del inputs[rid]
        if rid not in inputs and (record["scope"]["paths"] or record.get("probe")):
            files = _snapshot(project, record)
            inputs[rid] = None if files is None else dict(revision=record["revision"],
                                                          version=state["graph_version"], files=files)
    if inputs:
        item["rule_inputs"] = inputs
    else:
        item.pop("rule_inputs", None)


def observe_changes(project, plan, state, item):
    """Freeze changes at submission. Later unrelated work cannot expand this task."""
    previous = item.pop("rule_inputs", {})
    for rid, rule in _live(plan, state):
        if rid in previous:
            delta = _observed(rule, previous[rid], _snapshot(project, rule))
            _remember(plan, state, item, rid, rule, previous[rid], delta, submitted=True)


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


def _matches(plan, state, node, item, rid, record, assets):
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
    changes = item.get("rule_changes", {})
    if rid in changes:
        row = changes[rid] if isinstance(changes, dict) else None
        explicit = record.get("probe", {}).get("inputs", [])
        if row is None:
            yield "observed-change"
            return
        relevant = {p for p in row["paths"] if p in explicit or _path_matches(p, paths)}
        if relevant.difference(row["observed"]) or _unassigned(
                plan, state, item, rid, row["revision"], row["started"],
                {p: row["observed"][p] for p in relevant}):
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


def _candidate_paths(node, item):
    """A component selector has no paths of its own. Bind waivers to the task's inputs."""
    paths = [*node["agent"]["required_context"], *node["agent"]["allowed_write_scope"],
             *(item.get("last_result") or {}).get("changed_files", [])]
    for evidence in node["required_evidence"]:
        paths.extend(evidence.get("verification", {}).get("inputs", []))
    return sorted({name for name in paths if isinstance(name, str) and name.strip()})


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
        matches = set(_matches(plan, state, node, item, rid, record, assets))
        initial = item.get("rule_inputs", {})
        if not matches and rid not in initial:
            continue
        snapshot = _snapshot(project, record)
        if rid in initial:
            delta = _observed(record, initial[rid], snapshot)
            if delta is None or (delta and _unassigned(plan, state, item, rid, record["revision"],
                                                      initial[rid]["version"], delta)):
                matches.add("observed-change")
        if not matches:
            continue
        # Keep the comparison against the original watch independent from
        # the wider per-task binding. Otherwise an unrelated documentation
        # claim could acquire a component rule just by editing its own files.
        if record.get("allow_exception") and any(reason.startswith(
                ("whole-", "component:", "requirement:", "asset:")) for reason in matches):
            snapshot = _snapshot(project, record, _candidate_paths(node, item))
        if snapshot is None:
            matches.add("inputs-unavailable")
        else:
            snapshot = digest(snapshot)
        # A report cannot hide an earlier ruling or replay its authorization
        # against a byte-for-byte copy at a different project root.
        fingerprint = digest([native(project), native(project / ".pyramid"), plan["plan_id"], state["created_at"],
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
    if record.get("probe"):
        from pyramid_probe import rule_evidence
        result.update(rule_evidence(project, plan, state, {**record, "id": rid}, nid, fingerprint))
        if result["status"] == "passed":
            return result
        result["reason"] += f" Review probe --node {nid} --rule {rid}."
    else:
        result["reason"] = "Review an executable probe in replan before accepting this obligation."
    if record.get("allow_exception"):
        from pyramid_rule_exceptions import applicable
        grant = applicable(project, plan, state, record, nid, fingerprint)
        if grant:
            return dict(result, status="exception", proof_id=None, exception_id=grant["id"],
                        reason=grant["reason"], expires_at=grant["expires_at"])
    return result


def decisions(project, plan, state, selected):
    if not state.get("rules"):
        return []
    return [decision(project, plan, state, nid, *args)
            for nid in sorted(selected) for args in applicable_rules(project, plan, state, nid)]


def decision_blockers(plan, state, selected, rows, *, historical):
    required = {}
    for row in rows:
        if row["status"] == "advisory":
            continue
        if row["status"] not in ("passed", "exception"):
            yield f"{row['node']} {row['id']} r{row['revision']} ({row['status']}): {row['reason']}"
        else:
            required.setdefault(row["node"], []).append(row)
    if historical and required:
        for nid in sorted(selected):
            item = state["nodes"][nid]
            if item["verification"] != "passed":
                continue
            reviewed = item.get("rule_decisions", [])
            for task in targets(plan, nid):
                for row in required.get(task, []):
                    if row not in reviewed:
                        yield (f"{nid} (proof_gap): audit again against {task} {row['id']} "
                               f"r{row['revision']} with the current evidence.")


def inspection(project, plan, state, report, node_id, *, full=False):
    rows = []
    active = set()
    old = []
    for nid in targets(plan, node_id):
        item = state["nodes"][nid]
        old.extend(row for row in item.get("rule_decisions", []) if row["node"] == nid)
        for rid, record, fingerprint, reasons in applicable_rules(project, plan, state, nid):
            active.add(rid)
            outcome = decision(project, plan, state, nid, rid, record, fingerprint, reasons)
            rows.append({**outcome, "matches": reasons})
    blockers = list(decision_blockers(plan, state, targets(plan, node_id),
                              [{k: v for k, v in row.items() if k != "matches"} for row in rows],
                              historical=True))
    limit = len(rows) if full else MAX_RULES
    history_limit = len(old) if full else MAX_RULES
    visible = {row["id"] for row in rows[:limit]}
    report["rules"] = [row for row in report["rules"] if row["id"] in visible]
    report["conflicts"] = [pair for pair in report["conflicts"] if active.intersection(pair["rules"])]
    if not full:
        compact_view(report, len(active))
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


def _carry(root, rid, record):
    # Attribution and approval references are local. Only the obligation,
    # statement and provenance needed for the worker's decision travel.
    return {"id": rid, **{key: record[key] for key in (
        "revision", "authority", "scope", "statement", "obligation", "counterexamples", "conflicts_with")},
        "source_status": _source_status(root, record),
        "source": {key: record["source"][key] for key in ("kind", "location", "revision")}}


def planning_rules(paths):
    """No target exists yet. Carry durable candidates with explicit scope selectors."""
    if not paths["plan"].exists():
        return []
    from pyramid_storage import load_project
    _, plan, state = load_project(paths["root"], recover=False)
    return [_carry(paths["root"], rid, record) for rid, record in _live(plan, state)
            if record["scope"]["level"] != "intent"]


def stage_rules(root, plan, state, node_id, operation):
    """Select relevant obligations. No history lookup, model call or remote read."""
    if not state.get("rules"):
        return []
    if operation == "replan":
        return [_carry(root, rid, record) for rid, record in _live(plan, state)]
    matches = {}
    for nid in targets(plan, node_id):
        for rid, record, fingerprint, reasons in applicable_rules(root, plan, state, nid):
            if rid not in matches:
                matches[rid] = _carry(root, rid, record)
            row = matches[rid]
            if operation == "audit" and record["authority"] == "mandatory":
                current = decision(root, plan, state, nid, rid, record, fingerprint, reasons)
                row.setdefault("evidence", []).append({
                    key: current[key] for key in ("node", "fingerprint", "status", "proof_id", "exception_id")
                    if key in current
                })
    return list(matches.values())
