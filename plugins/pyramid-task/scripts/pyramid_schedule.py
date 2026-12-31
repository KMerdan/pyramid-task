"""Outer CLI scheduling. No timer, shell action, model call or implicit cleanup."""
from __future__ import annotations

from pathlib import Path

from pyramid_errors import PyramidError
from pyramid_files import history_access_error, project_paths, project_lock, recover_reselection
from pyramid_resource_contract import require
import pyramid_resources as local

PREVIEWS = frozenset({"coverage", "new-intent", "assess", "impact", "rule-exception", "amend", "expand", "replan"})
SWITCH = frozenset({"new-intent", "reset", "restore"})
MUTATIONS = PREVIEWS | SWITCH | {"create", "take", "pause", "resume", "update", "audit",
                                "reopen", "close", "archive"}
NO_MAINTENANCE = {"measure", "close-verify", "probe", "inspect", "diff", "history", "validate", "lifecycle",
                  "compile", "clean", "doctor", "visualize", "models", "checkpoint", "intents"}


def schedules(args):
    return args.command in MUTATIONS and (args.command not in PREVIEWS or args.apply)


def switched(action, output):
    if action == "new-intent":
        return bool(output.get("reset"))
    return action in {"reset", "restore"}


def refresh(args, paths, before, data):
    root = paths["root"]
    with project_lock(paths):
        local.check_local(paths, local.PRIVATE, local.PUBLIC)
        _, _, state = local.load_project(root)
        current = local.binding(paths)
        registry = local.load_registry(root, before)
        require(local.view(root, registry, before)["status"] == "current",
                "Reconcile stale resource declarations")
        if current == before:
            return
        # An intervening writer must not promote an earlier release to a new context.
        expected = data.get("graph_version")
        if expected is None:
            expected = (data.get("event") or {}).get("graph_version")
        require(expected is None or expected == state["graph_version"], "Concurrent change")
        event = data.get("event") or {}
        require(not event.get("context_id") or event["context_id"] == current["context_id"],
                "Head no longer matches committed action")
        previous = local.seal(registry)
        for record in registry["records"].values():
            if args.command == "restore":
                record["operation"] = "uncertain"
            elif args.command in ("take", "resume", "reopen", "replan", "expand", "amend"):
                if (not record["consumers"] and
                        (not record["task"] or record["task"] == getattr(args, "node", None)
                         or args.command in ("replan", "expand", "amend")
                         or getattr(args, "next", False))):
                    record["operation"] = "uncertain"
        registry.update(current)
        registry["generation"] += 1
        local.publish(root, registry, previous)
        data["resource_summary"] = local.summary(registry)


def _reads_history(args):
    return args.command == "history" and not getattr(args, "repair", False) and not getattr(args, "bind", None)


def _reads_without_recovery(args):
    # Observers and evidence previews leave pending publications for explicit recovery.
    return (_reads_history(args)
            or (args.command == "models" and getattr(args, "action", None) == "activity")
            or (args.command == "probe" and getattr(args, "approve", None) is None)
            or (args.command in ("coverage", "rule-exception") and not args.apply))


def dispatch(args, invoke):
    try:
        return _dispatch(args, invoke)
    except OSError as error:
        # The storage switch check or pin can fail before the history reader runs.
        if _reads_history(args):
            raise history_access_error(error) from error
        raise


def _dispatch(args, invoke):
    if args.command == "measure":
        # An advisory import cannot repair or publish canonical state.
        return invoke(args)
    if args.command == "inspect" and (getattr(args, "identity", False) or getattr(args, "rules", False)):
        # Missing, locked and interrupted projects are results of this read.
        return invoke(args)
    project = getattr(args, "project", None)
    if project and (Path(project).expanduser() / local.PRIVATE / "switch.json").exists():
        require(args.command == "storage" and args.action == "recover",
                "Incomplete storage transaction. Run storage recover")
    # Reselection binds resources inside its own commit, including on crash
    # recovery. Finish a pending publication before taking any registry snapshot.
    if project and args.command != "storage" and not _reads_without_recovery(args):
        recover_reselection(project_paths(project))
    if not project or args.command in ("resources", "storage"):
        return invoke(args)
    root = Path(project).expanduser().resolve()
    if (root / local.PRIVATE).is_dir():
        from pyramid_storage_plan import pin
        with pin(root):
            return dispatch_project(args, invoke, root)
    return dispatch_project(args, invoke, root)


def dispatch_project(args, invoke, root):
    project = args.project
    active = schedules(args)
    registered = (root / local.REGISTRY).exists()
    if not active:
        data, code = invoke(args)
        if not code and args.command in ("new-intent", "lifecycle"):
            from pyramid_intent_warnings import annotate
            annotate(root, data)
        # Reselection already binds resources in its own transaction. Only the
        # committed event advances the inventory, even if projections are pending.
        if (not code and args.command == "models" and getattr(args, "action", None) == "reselect"
                and args.apply):
            from pyramid_model_reselect import EVENT_TYPE
            event = data.get("event")
            if (isinstance(event, dict) and event.get("type") == EVENT_TYPE
                    and isinstance(event.get("id"), str) and event["id"].strip()):
                from pyramid_inventory_io import after_commit
                after_commit(root, data)
        if registered and args.command == "doctor" and not code:
            try:
                data["resource_status"] = local.command(project, "inspect")["status"]
            except (OSError, ValueError, PyramidError):
                data["resource_status"] = "protected"
        return data, code
    from pyramid_check_holds import keep_older_holds
    keep_older_holds(project_paths(root))
    before = None
    if registered:
        paths = project_paths(root)
        try:
            before = local.binding(paths)
        except (KeyError, ValueError, OSError, PyramidError):
            pass
    data, code = invoke(args)
    if not code and switched(args.command, data) and (root / local.PRIVATE).is_dir():
        try:
            # This hint is disposable. Explicit inventory also detects missed switches.
            paths = project_paths(root)
            local.load_project(root)
            local.check_local(paths, local.PRIVATE)
            local.durable(root / local.PRIVATE / "review.json", local.binding(paths))
        except (OSError, ValueError, KeyError, PyramidError):
            data["storage_status"] = "review-pending"
    # A failed measurement is a committed observation. A rejected invocation
    # raises before this point and never refreshes resource ownership.
    recorded = args.command == "coverage" and code == 1 and data.get("schema") == "pyramid-coverage-status-v1"
    if registered and (not code or recorded):
        try:
            require(before is not None, "No previous binding")
            refresh(args, paths, before, data)
        except (OSError, ValueError, KeyError, TypeError, PyramidError):
            data["resource_status"] = "protected"
            data["resource_action"] = "resources reconcile"
    if not code or recorded:
        from pyramid_inventory_io import after_commit
        after_commit(root, data)
    if args.command == "coverage":
        # Only the scheduler needs the committed event. Keep the status response bounded.
        data.pop("event", None)
    return data, code
