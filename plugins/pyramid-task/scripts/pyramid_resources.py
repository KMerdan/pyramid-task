"""Single-writer local registry and independently replaceable advisory snapshot."""
from __future__ import annotations

import json
from pathlib import Path

from pyramid_errors import PyramidError
from pyramid_files import load_json, project_lock, project_paths
from pyramid_local import check_local, durable, fingerprint, instance, read_local
from pyramid_resource_contract import claim, digest, observe, require, token, transition, validate
from pyramid_storage import load_project

PUBLIC = ".pyramid/resource-claims.json"
PRIVATE = ".pyramid/local-v1"
REGISTRY = PRIVATE + "/resources.json"
SEAL = PRIVATE + "/resources.commit.json"
MAX_SIZE = 4 << 20


def binding(paths):
    head = load_json(paths["head"])
    return dict(instance=instance(paths["root"]), context_id=head["context"]["id"],
                head_sha256=fingerprint(head))


def empty(current):
    return dict(schema="pyramid-resource-registry-v1", **current, generation=0,
                records={}, recent={}, cleaned=0)


def snapshot(registry):
    return dict(schema="pyramid-resource-claims-v1", provider="pyramid-task",
                **{k: registry[k] for k in ("instance", "context_id", "head_sha256", "generation")},
                registry_sha256=fingerprint(registry), cleaned=registry["cleaned"],
                resources=[dict(row, claim=claim(row)) for _, row in sorted(registry["records"].items())])


def load_registry(root, current):
    db, stamp = root / REGISTRY, root / SEAL
    if not db.exists():
        initial = not stamp.exists() or read_local(stamp).get("before") == seal(empty(current))
        require(initial and not (root / PUBLIC).exists(),
                "Registry missing. Preserve all resources")
        return empty(current)
    state = read_local(db, MAX_SIZE)
    require(state.keys() == empty(current).keys()
            and state["schema"] == "pyramid-resource-registry-v1"
            and state["instance"] == current["instance"], "Untrusted resource instance")
    token(state["context_id"])
    digest(state["head_sha256"])
    require(type(state["generation"]) is int and state["generation"] > 0)
    require(type(state["cleaned"]) is int and state["cleaned"] >= 0)
    require(isinstance(state["records"], dict) and isinstance(state["recent"], dict))
    require(len(state["recent"]) <= 32)
    for name, value in state["recent"].items():
        token(name)
        digest(value)
    for key, row in state["records"].items():
        validate(row)
        require(key == row["id"])
    return state


def seal(state):
    return {"generation": state["generation"], "sha256": fingerprint(state)}


def equals(path, expected):
    try:
        return fingerprint(read_local(path)) == fingerprint(expected)
    except (OSError, ValueError, PyramidError):
        return False


def guard(state, current):
    return fingerprint([current, seal(state)])


def view(root, state, current):
    ready = state["generation"] > 0 and all(state[k] == v for k, v in current.items())
    data = snapshot(state)
    valid = ready and equals(root / SEAL, seal(state)) and equals(root / PUBLIC, data)
    return dict(status="current" if valid else "protected" if state["generation"] else "unenrolled",
                expected=guard(state, current), generation=state["generation"], **current,
                summary=summary(state) if valid else None, claims=data if valid else None)


def publish(root, state, previous):
    require(len(json.dumps(state, sort_keys=True).encode()) <= MAX_SIZE,
            "Resource registry full. Reconcile outstanding holds first")
    # Invalidate the previous public release before any registration can change.
    durable(root / SEAL, {"before": previous, "after": seal(state)})
    durable(root / REGISTRY, state)
    durable(root / SEAL, seal(state))
    durable(root / PUBLIC, snapshot(state))


def prepare_reselection(paths):
    """Capture a verified release. Do not promote a stale or untrusted registry."""
    root = paths["root"]
    if not (root / REGISTRY).exists():
        return None
    check_local(paths, PRIVATE, PUBLIC)
    before = binding(paths)
    registry = load_registry(root, before)
    require(view(root, registry, before)["status"] == "current", "Reconcile stale resource declarations")
    return {"binding": before, "seal": seal(registry)}


def finish_reselection(paths, prepared):
    """Idempotently rebind the same records under the writer lock, even after a torn publish."""
    if prepared is None:
        return {}
    root = paths["root"]
    check_local(paths, PRIVATE, PUBLIC)
    current = binding(paths)
    before, previous = prepared["binding"], prepared["seal"]
    require(before["instance"] == current["instance"], "Resource instance changed")
    registry = load_registry(root, current)
    prior = dict(registry, **before, generation=previous["generation"])
    require(seal(prior) == previous, "Resource declarations changed during reselection")
    updated = dict(prior, **current, generation=previous["generation"] + 1)
    require(registry in (prior, updated), "Unexpected resource generation")
    recoverable(root, registry)
    if view(root, registry, current)["status"] != "current":
        publish(root, updated, previous)
    return {"resource_summary": summary(updated)}


def recoverable(root, state):
    """Require a committed or specifically prepared generation."""
    marker = root / SEAL
    if not state["generation"]:
        return
    previous = read_local(marker)
    require(seal(state) in (previous, previous.get("before"), previous.get("after")),
            "Resource registry rollback or damaged seal")


def command(project, action, request=None, *, apply=False):
    paths = project_paths(project)
    root = paths["root"]
    require(paths["head"].is_file(), "A committed project is required")
    check_local(paths, PRIVATE, PUBLIC)
    if action == "inspect":
        try:
            load_project(root)
            current = binding(paths)
            state = load_registry(root, current)
            result = view(root, state, current)
            require(current == binding(paths), "Project changed")
            return result
        except (KeyError, ValueError, OSError, PyramidError) as error:
            return dict(status="protected", claims=None, diagnostic=str(error))
    with project_lock(paths):
        _, plan, canonical = load_project(root)
        check_local(paths, PRIVATE, PUBLIC)
        current = binding(paths)
        state = load_registry(root, current)
        result = view(root, state, current)
        if action == "reconcile" and not apply:
            return {**result, "registered": sorted(state["records"])}
        require(isinstance(request, dict), "A resource request is required")
        op = token(request.get("operation_id"))
        actor = token(request.get("actor"))
        fields = {"operation_id", "actor", "expected"}
        key = fingerprint([action, request])
        if op in state["recent"]:
            require(state["recent"][op] == key, "Operation ID already used")
            require(all(state[k] == v for k, v in current.items()), "Head changed")
            if result["status"] != "current":
                recoverable(root, state)
                marker = read_local(root / SEAL)
                require(marker == seal(state) or marker.get("after") == seal(state),
                        "Reconcile interrupted registration")
                publish(root, state, seal(state))
            return view(root, state, current)
        require(digest(request.get("expected")) == result["expected"], "Stale resource guard")
        recoverable(root, state)
        previous = seal(state)
        if action == "reconcile":
            require(fields <= request.keys() <= fields | {"observation"}, "Unexpected reconciliation fields")
            if current["head_sha256"] != state["head_sha256"] or not equals(root / SEAL, previous):
                for row in state["records"].values():
                    row["operation"] = "uncertain"
            if "observation" in request:
                state["cleaned"] += observe(state["records"], actor, request["observation"])
        else:
            require(result["status"] != "protected", "Reconcile stale resource declarations")
            require(request.keys() == fields | {"resource_id", "values"}
                    and isinstance(request["values"], dict))
            transition(state["records"], action, actor, token(request["resource_id"]),
                       request["values"], plan, canonical["nodes"])
        state.update(current)
        state["generation"] += 1
        if len(state["recent"]) == 32:
            del state["recent"][next(iter(state["recent"]))]
        state["recent"][op] = key
        publish(root, state, previous)
        return view(root, state, current)


def summary(registry):
    rows = list(registry["records"].values())
    return dict(created=sum(r["ownership"].startswith("created-") and r["identity"] is not None
                            for r in rows),
                reused=sum(r["ownership"] in ("borrowed", "external") or len(r["consumers"]) > 1
                           for r in rows),
                held=sum(claim(r) == "held" for r in rows),
                released=sum(claim(r) == "released" for r in rows),
                verified_cleaned=registry["cleaned"],
                unresolved=sum(r["operation"] != "active" for r in rows))


def host_teardown(project, *, rid, actor, expected, identity, authorization, handoff,
                  check_and_remove):
    """Trusted host entry point. The callback holds native exclusion until verification.

    The caller authenticates the host and its explicit policy; the CLI never
    accepts executable code or an authority token from the resource file.
    """
    paths = project_paths(project)
    root = paths["root"]
    with project_lock(paths):
        check_local(paths, PRIVATE, PUBLIC)
        load_project(root)
        current = binding(paths)
        registry = load_registry(root, current)
        result = view(root, registry, current)
        require(result["status"] == "current" and result["expected"] == expected, "Stale teardown")
        item = registry["records"].get(token(rid))
        require(item and item["owner"] == actor and item["identity"] == digest(identity),
                "Mismatched teardown")
        require(item["ownership"] == "created-exclusive" and claim(item) == "released"
                and item["operation"] in ("active", "failed")
                and item["scope"] in ("execution", "task")
                and item["recovery"] in ("disposable", "recreate-from-git", "rebuild")
                and item["kind"] not in ("docker.volume", "other"),
                "Resource requires external review")
        require(authorization is True and handoff is True, "Explicit policy and handoff required")
        if item["recovery"] != "disposable":
            require(item["evidence"] is not None, "Require recovery evidence")
        previous = seal(registry)
        item["operation"] = "pending"
        registry["generation"] += 1
        publish(root, registry, previous)
        # An abrupt exit leaves a pending entry. Never blindly retry a removal.
        previous = seal(registry)
        try:
            receipt = check_and_remove(dict(item, consumers=[]))
            require(isinstance(receipt, dict) and receipt.get("identity") == identity
                    and receipt.get("absent") is True, "Missing native absence receipt")
            digest(receipt.get("evidence"))
        except Exception:
            item["operation"] = "failed"
            registry["generation"] += 1
            publish(root, registry, previous)
            raise
        del registry["records"][rid]
        registry["cleaned"] += 1
        registry["generation"] += 1
        publish(root, registry, previous)
        return view(root, registry, current)


def add_commands(sub):
    group = sub.add_parser("resources", help="Manage local resource declarations")
    actions = group.add_subparsers(dest="action", required=True)
    for action in ("inspect", "register", "hold", "release", "reconcile"):
        parser = actions.add_parser(action)
        parser.add_argument("--project", required=True)
        parser.add_argument("--json", action="store_true")
        if action != "inspect":
            parser.add_argument("--request", required=action != "reconcile")
        if action == "reconcile":
            parser.add_argument("--apply", action="store_true")


def run(args):
    try:
        file = getattr(args, "request", None)
        return command(args.project, args.action, read_local(Path(file), 16384) if file else None,
                       apply=getattr(args, "apply", False)), 0
    except (OSError, ValueError, KeyError) as exc:
        raise PyramidError("Could not complete local resource operation") from exc
