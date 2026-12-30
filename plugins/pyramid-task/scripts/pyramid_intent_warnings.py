"""Bounded repository-local hints, strictly outside project decisions and model packets."""
from __future__ import annotations

from contextlib import contextmanager, suppress
from itertools import islice
import os
from pathlib import Path

import pyramid_identity as identity
import pyramid_inventory_io as store
from pyramid_errors import PyramidError
from pyramid_intent_decisions import dismissed
from pyramid_intent_sources import ERRORS, classify, load_shard
from pyramid_local import fingerprint, native
from pyramid_worktree import checkout, enclosing

LIMIT = 32
PARTIAL = "Local inventory coverage is incomplete. Check unfinished work before relying on this view."


def group(folder, root, repository):
    """Bind a marker to the common Git directory and the project within the checkout."""
    relative = root.relative_to(enclosing(root)).as_posix()
    return folder / ("repo-" + fingerprint([repository["native"], relative]))


def marker_name(seen):
    return store.key(seen) + "." + fingerprint(seen["path"])


@contextmanager
def preparing(folder, seen, previous):
    """A marker only routes a summary while its committed address still matches."""
    repository = seen["identities"]["repository"]
    if not repository:
        yield
        return
    root = Path(seen["path"])
    directory = group(folder, root, repository)
    fresh = not directory.exists()
    directory.mkdir(mode=0o700, exist_ok=True)
    marker = store.private_folder(directory) / marker_name(seen)
    created = not store.checked_file(marker)
    if created:
        os.close(os.open(marker, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600))
    try:
        yield
    except BaseException:
        with suppress(OSError):
            if created:
                marker.unlink()
            if fresh:
                directory.rmdir()
        raise
    # Drop old hints after a move inside the same checkout or a worktree move.
    # A missed cleanup is harmless. Readers compare the location digest too.
    if previous and previous["path"] != seen["path"]:
        with suppress(*ERRORS):
            old, checkout_root = Path(previous["path"]), enclosing(root)
            prior = directory
            if old.is_relative_to(checkout_root):
                relative = old.relative_to(checkout_root).as_posix()
                prior = folder / ("repo-" + fingerprint([repository["native"], relative]))
            stale = store.private_folder(prior) / marker_name(previous)
            if store.checked_file(stale):
                stale.unlink()


def nearby(root, *, retiring=False):
    """Return counts only. Never open another worktree or query its checkpoints."""
    active = paused = 0
    incomplete = False
    try:
        folder = store.directory(root, create=False)
        repository, tree = checkout(root)
        if not repository or not tree["registered"]:
            return 0, 0, False
        directory = store.private_folder(group(folder, root, repository))
        with os.scandir(directory) as entries:
            markers = list(islice(entries, LIMIT + 1))
        incomplete = len(markers) > LIMIT
        current = native(root)
        for marker in markers[:LIMIT]:
            try:
                key, _, address = marker.name.partition(".")
                if (not identity.HASH.fullmatch(key) or not identity.HASH.fullmatch(address)
                        or not store.checked_file(Path(marker.path))):
                    raise PyramidError("Invalid inventory marker")
                shard = folder / (key + ".json")
                if not store.checked_file(shard):
                    continue  # A local forget may leave an empty repository marker.
                record = load_shard(shard)
                obs = record["observation"]
                if marker.name != marker_name(obs):
                    continue
                repo = obs["identities"]["repository"]
                if not repo or repo["native"] != repository["native"]:
                    raise PyramidError("Marker from another repository")
                if (obs["root"] == current) != retiring or obs["revision"]["lifecycle"] != "active":
                    continue
                if not retiring and (classify(Path(obs["path"])) != "project"
                                     or dismissed(folder, obs["identities"]["intent"]["id"])):
                    continue
                active += 1
                paused += sum(t["execution"] == "paused" for t in record["unfinished"])
            except ERRORS:
                incomplete = True
    except FileNotFoundError:
        pass  # No published local observations for this repository.
    except ERRORS:
        incomplete = True
    return active, paused, incomplete


def annotate(root, response):
    """Advisory CLI text only. The project transition and its approval digest stand alone."""
    active, paused, incomplete = nearby(root)
    if active:
        response.setdefault("warnings", []).append(
            f"Last known in other checkouts of this project: {active} unfinished intent(s), "
            f"{paused} paused task(s). Check intents --attention locally. Independent work may continue.")
    if incomplete:
        response.setdefault("warnings", []).append(PARTIAL)


def retirement_check(root):
    """A cache never grants removal. Preserve every independent host safety check."""
    if os.path.lexists(root / ".pyramid"):
        raise PyramidError("Checkout contains Pyramid changes. Check unfinished tasks and handoffs before retirement")
    active, _, incomplete = nearby(root, retiring=True)
    if active:
        raise PyramidError("Last-known unfinished work in this checkout. Locate a verified source or backup first")
    return PARTIAL if incomplete else None
