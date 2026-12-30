"""Explicit local inventory decisions. No project writes, recovery, or lifecycle transitions."""
from __future__ import annotations

from contextlib import nullcontext
from pathlib import Path

import pyramid_identity as identity
import pyramid_identity_io as source
import pyramid_intent_sources as sources
import pyramid_intents as view
import pyramid_inventory_io as store
from pyramid_errors import PyramidError
from pyramid_local import durable, fingerprint, read_local, sync_dir

ACTIONS = ("relink", "dismiss", "undismiss", "forget")
SCHEMA = "pyramid-intent-decision-v1"


def marker(folder, selector):
    return folder / ("dismissed-" + selector)


def flag(selector, dismissed):
    return dict(schema="pyramid-intent-dismissal-v1", selector=selector, dismissed=dismissed)


def dismissed(folder, selector):
    path = marker(folder, selector)
    if not store.checked_file(path):
        return False
    saved = read_local(path, maximum=1024)
    if saved == flag(selector, True) and saved["dismissed"] is True:
        return True
    if saved == flag(selector, False) and saved["dismissed"] is False:
        return False
    raise PyramidError("Unrecognized local dismissal")


def annotate(found, coverage):
    if not found:
        return
    try:
        folder = store.directory(create=False)
    except FileNotFoundError:
        return
    except sources.ERRORS:
        coverage.gaps["dismissals-unavailable"] += 1
        return
    for item in found.values():
        try:
            item["dismissed"] = dismissed(folder, view.selector(item["value"]))
        except sources.ERRORS:
            coverage.gaps["invalid-dismissal"] += 1


def generation(root):
    """Detect a replacement then return, even if a path is absent at both observations."""
    if not sources.direct(root):
        raise PyramidError("Redirected project location")
    stamp = store.generation_of(root)
    if stamp is None:
        for parent in root.parents:
            if (ancestor := store.generation_of(parent)) is not None:
                return [None, str(parent), ancestor]
    meta = root / ".pyramid"
    if meta.is_symlink():
        raise PyramidError("Redirected project metadata")
    return [stamp, store.generation_of(meta), store.generation_of(meta / "lock"), source.stamp(root)]


def review(args, path, target):
    """Build the same evidence before and under the publication lock."""
    version = store.generation_of(path)
    record = sources.load_shard(path)
    prior = record["observation"]
    if view.selector(record) != args.selector:
        raise PyramidError("Intent changed. Review intents --all again")
    old = Path(prior["path"])
    folder = path.parent
    if folder.is_relative_to(old) or target and folder.is_relative_to(target):
        raise PyramidError("Keep inventory decisions outside project roots")
    local = marker(folder, args.selector)

    def generations():
        return [store.generation_of(path), store.generation_of(local),
                generation(old), generation(target) if target else None]

    before = generations()
    hidden = dismissed(folder, args.selector)
    reasons = []
    item = None
    current = sources.revisit({path.stem: record}, sources.Coverage("known"), limit=1)[path.stem]
    previous = current["location"]
    if target:
        if previous != "absent" or before[2][0] is not None:
            reasons.append("previous-location-not-vacant")
        try:
            item, status, notes = sources.current(target, prior)
        except sources.ERRORS:
            item, status, notes = None, "uncertain", ["candidate-unavailable"]
        if (not item or view.selector(item["value"]) != args.selector
                or store.key(item["value"]["observation"]) != path.stem):
            reasons.extend(notes or ["intent-changed"])
            reasons.append("successor-unconfirmed")
        if sources.classify(target) != "project":
            reasons.append("excluded-candidate")
    else:
        status = None
        if args.action == "dismiss" and hidden:
            reasons.append("already-dismissed")
        elif args.action == "undismiss" and not hidden:
            reasons.append("not-dismissed")
        elif args.action == "forget" and hidden:
            reasons.append("undismiss-before-forget")
    if before != generations() or version != before[0]:
        raise PyramidError("Inventory or source changed during review. Preview again")
    destination = item["value"] if item else None
    result = dict(schema=SCHEMA, authority="reference_only", action=args.action, selector=args.selector,
                  previous_path=str(old), previous_status=previous, previous_guard=prior["guard"],
                  proposed_path=str(target) if target else None, proposed_status=status,
                  proposed_guard=destination["observation"]["guard"] if destination else None,
                  dismissed=hidden, can_apply=not reasons, applied=False, reasons=reasons)
    result["expected"] = fingerprint([result, record["digest"], before]) if not reasons else None
    return result, destination


def decide(args):
    """Resolve exact, current intent selectors only. Never infer a binding from a name."""
    if bool(args.expected) != args.apply:
        raise PyramidError("Use --apply with --expected from the reviewed preview")
    if not identity.HASH.fullmatch(args.selector):
        raise PyramidError("Use an exact intent selector from intents --all")
    saved = sources.known(sources.Coverage("known"))
    keys = [key for key, value in saved.items() if view.selector(value) == args.selector]
    if len(keys) != 1:
        raise PyramidError("Select one current inventory entry with intents --all")
    target = sources.selected_path(args.to) if args.action == "relink" else None
    try:
        folder = store.directory(create=False)
        path = folder / (keys[0] + ".json")
        preview, _ = review(args, path, target)
        if not args.apply:
            return preview
        if preview["expected"] != args.expected:
            raise PyramidError("Stale or unsupported inventory decision. Preview again")
        # Project precedes inventory in the publisher lock order. Missing sources
        # can be dismissed locally without creating a project or its lock.
        lock = target or (Path(preview["previous_path"]) if preview["previous_status"] == "verified" else None)
        with store.locked_source(lock) if lock else nullcontext(), store.publishing(folder):
            decision, replacement = review(args, path, target)
            if args.expected != decision["expected"]:
                raise PyramidError("Stale inventory decision. Preview again")
            if args.action == "relink":
                store.publish(path, replacement, saved[keys[0]])
            elif args.action == "forget":
                path.unlink()
                sync_dir(folder)
            else:
                # Retaining an off flag prevents replay of a pre-dismissal preview.
                durable(marker(folder, args.selector), flag(args.selector, args.action == "dismiss"))
            return dict(decision, applied=True)
    except PyramidError:
        raise
    except sources.ERRORS as error:
        raise PyramidError("Inventory decision unavailable. Check the local inventory and preview again") from error
