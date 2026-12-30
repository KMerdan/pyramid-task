"""Read one V3 generation and recheck independently mutable observation sources."""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import replace
import json
import re
import stat

import pyramid_activity
import pyramid_checkpoint_io as store
from pyramid_checkpoint import continuation_nodes
from pyramid_coverage_planning import repository_coverage_blockers
from pyramid_files import fcntl, load_json, present, project_paths, utc_now
from pyramid_identity_io import listing, redirected
from pyramid_local import native
from pyramid_parallel import DEFAULT_MAX_AGENTS
from pyramid_queries import default_ports, inspect_project
from pyramid_snapshot import (MAX_BYTES, ROW_LIMIT, SCHEMA, EventPage, Unsupported, activity_view,
                              coverage_view, pick, project, require)
from pyramid_state import canonical_sha256, context_identity
from pyramid_storage import event_chain_validation_errors, load_project
from pyramid_storage_plan import pin
from pyramid_verification import ProofInspection, VerificationError, contracts, proof_readiness, uses_harness

READ_ERRORS = (OSError, ValueError, KeyError, TypeError, RuntimeError, AttributeError, IndexError, OverflowError)


def failure(state, reason):
    return dict(schema=SCHEMA, state=state, reason=reason, observed_at=utc_now(),
                capabilities=dict(snapshot=True, events=False, proofs=False, line_coverage=False, activity=False)), 2


def identity(paths):
    result = []
    for key in ("root", "meta", "lock", "head", "plan", "state", "project", "baseline", "assurance"):
        try:
            info = paths[key].lstat()
        except FileNotFoundError:
            result.append(None)
            continue
        require(stat.S_ISDIR(info.st_mode) if key in ("root", "meta") else stat.S_ISREG(info.st_mode))
        result.append((info.st_dev, info.st_ino, info.st_mtime_ns, info.st_ctime_ns))
    return result


@contextmanager
def read_generation(paths):
    # Project writers and checkpoint publication take LOCK_EX on this same file.
    # A copied V3 project may have no lock. In that case verify that none appeared.
    require(fcntl is not None)
    before = identity(paths)
    with pin(paths["root"]):
        if paths["lock"].exists():
            with pin(paths["lock"]):
                yield
        else:
            yield
        if before != identity(paths):
            raise RuntimeError("binding changed")


def read_project(paths):
    # Check the same canonical boundaries as identity discovery before either
    # sample. A shared reader must never attempt recovery or upgrade its lock.
    meta = paths["meta"]
    require(stat.S_ISDIR(meta.lstat().st_mode))
    names = listing(meta)
    require(not names.get("model-runs") and not redirected(meta, names))
    if present(meta / "local-v1/switch.json"):
        raise RuntimeError("unfinished storage transaction")
    return load_project(paths["root"], recover=False)


def checkpoints(paths, plan, state):
    # Get public handoff flags first. Limit private reads to the visible rows,
    # the selected workspace and its legacy slot. Never search the inventory.
    rows = [dict(pick(row, "node", "execution", "verification", "health", "lease_active", "checkpoint_id"),
                 has_handoff=bool(row["handoff_id"])) for row in continuation_nodes(None, state)]
    unknown = []
    for row in rows[:ROW_LIMIT]:
        node = row["node"]
        try:
            folder = store.workspace(paths, plan)
            digest = store.latest(folder, node)
            status, _ = store.availability(paths, plan, node)
            if status == "absent" and digest is None:
                continue
            if status == "available" and digest and store.latest(folder, node) == digest:
                row["checkpoint_id"] = digest
                continue
        except READ_ERRORS:
            pass
        unknown.append(node)
    return rows, unknown


def proof_rows(root, plan, state, scan):
    if not uses_harness(plan):
        return []
    rows = []
    for node in plan["nodes"]:
        if node["selection"] != "primary" or not node["required_evidence"]:
            continue
        nid = node["id"]
        item = state["nodes"][nid]
        recorded = any((item.get(key) or {}).get("proofs") for key in ("last_result", "last_audit"))
        # Record the candidate even before the first RUN or after a stale RUN.
        for spec in contracts(plan, nid):
            try:
                scan.snapshot(root, plan, spec)
            except (OSError, VerificationError):
                pass  # The native proof check below owns the verdict.
        ready = proof_readiness(root, plan, state, nid, _scan=scan)["ready"]
        rows.append(dict(node=nid, verification=item["verification"],
                         freshness="current" if ready else "stale" if recorded else "missing"))
    return rows


def sample(loaded, max_agents):
    paths, plan, state = loaded
    context = context_identity(plan, state)
    ports = replace(default_ports(), read_project=lambda _: loaded)
    scan = ProofInspection()
    root = paths["root"]
    status = inspect_project(root, status_view=True, status_full=True, max_agents=max_agents,
                             ports=ports, _scan=scan)
    if status["context"] != context or (status["focus"] and status["focus"]["context"] != context):
        raise RuntimeError("context changed")
    coverage = coverage_view(plan, status, bool(repository_coverage_blockers(root, plan)))
    rows = proof_rows(root, plan, state, scan)
    evidence = canonical_sha256([rows, coverage, sorted(scan.inputs.items())])
    continuation = checkpoints(paths, plan, state)
    reader = getattr(pyramid_activity, "activity_summary", None)
    activity = None
    if reader is not None:
        activity = reader(paths, plan, state)
        # A v1 unbound query or another checkout must not supply this plan's counts.
        info = root.stat()
        scope = canonical_sha256(["worktree", str(root), info.st_dev, info.st_ino])
        expected = canonical_sha256(["plan", scope, plan["plan_id"]])
        require(isinstance(activity, dict) and activity.get("plan_ref") == expected)
    activity = activity_view(activity)
    return status, rows, coverage, evidence, continuation, activity


def event_page(paths, plan, state, after, limit):
    manifest = load_json(paths["project"])
    require(manifest["format_version"] == 3)
    # Even byte-identical copies at a reused path are distinct projects. Bind
    # to the same stable local anchors as private checkpoints, never the head.
    lock = paths["lock"]
    anchor = [native(lock), lock.lstat().st_ctime_ns] if present(lock) else None
    binding = [str(paths["root"]), native(paths["root"]), native(paths["meta"]), anchor,
               manifest["created_at"], plan["plan_id"], plan["revision"],
               state.get("lifecycle", {}).get("restored_from")]
    page = EventPage(binding, after, limit)
    if event_chain_validation_errors(paths, visit=page.visit):
        raise RuntimeError("invalid chain")
    if not paths["head"].exists():
        return None
    head = load_json(paths["head"])
    event, digest = page.tip
    context = context_identity(plan, state)
    if (head["event"]["sha256"] != digest or head["event"]["id"] != event["id"]
            or event["context_id"] != context["id"] or event["plan_id"] != context["plan_id"]
            or event["plan_revision"] != context["plan_revision"]
            or event["graph_version"] != context["graph_version"]):
        raise RuntimeError("unbound event head")
    return page


def observe(paths, after, limit, max_agents):
    loaded = read_project(paths)
    _, plan, state = loaded
    require(re.fullmatch(r"\w[\w.-]{0,127}", plan["plan_id"])
            and all(re.fullmatch(r"[A-Z][A-Z0-9-]{0,127}", n["id"]) for n in plan["nodes"]))
    page = event_page(paths, plan, state, after, limit)
    if after is not None and (page is None or not page.found):
        return failure("stale", "cursor")
    first = sample(loaded, max_agents)
    observed_at = utc_now()
    parallel = inspect_project(paths["root"], parallel_ready=True, max_agents=max_agents,
                               ports=replace(default_ports(), read_project=lambda _: loaded))
    # A project lock does not serialize worktree edits or private activity writes.
    # Re-evaluate using fresh candidate hashes, proof validation and private heads.
    status, rows, coverage, evidence, (continuation, unknown), activity = first
    if parallel["context"] != status["context"] or first != sample(read_project(paths), max_agents):
        return failure("retry", "changed")
    data = project(status, parallel, continuation, rows, coverage, activity, evidence, unknown_checkpoints=unknown)
    if page is None:
        data["omitted"]["events"] = None
    data.update(schema=SCHEMA, observed_at=observed_at, state="partial" if data["omitted"] else "ok",
                capabilities=dict(snapshot=True, events=page is not None, proofs=uses_harness(plan),
                                  line_coverage="line_coverage" in status, activity=activity["status"] != "unsupported"),
                cursor=page.cursor if page else None, events=page.items if page else [],
                has_more=page.more if page else False)
    return bounded(data)


def bounded(data):
    """Use the CLI's actual UTF-8 serialization, including its trailing newline."""
    if len((json.dumps(data, indent=2, ensure_ascii=False) + "\n").encode()) > MAX_BYTES:
        return failure("unsupported", "size")
    return data, 0


def inspect_snapshot(project_root, after=None, event_limit=None, max_agents=DEFAULT_MAX_AGENTS):
    if (event_limit is not None and (after is None or not 1 <= event_limit <= 50)) or max_agents < 1:
        return failure("unsupported", "options")
    if after is not None and not re.fullmatch(r"v1\.[a-f0-9]{64}", after):
        return failure("stale", "cursor")
    try:
        paths = project_paths(project_root)
        with read_generation(paths):
            return observe(paths, after, event_limit or 20, max_agents)
    except Unsupported:
        return failure("unsupported", "contract")
    except READ_ERRORS:
        # Never echo a path, raw validation error, producer text or partial data.
        return failure("retry", "unavailable")
