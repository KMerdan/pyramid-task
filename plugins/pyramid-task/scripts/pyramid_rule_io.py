"""Read the project files that rules quote, for submission and inspection. No writes."""
from __future__ import annotations

import hashlib
import stat
import subprocess

from pyramid_errors import PyramidError
from pyramid_local import native
from pyramid_rules import documents_needed, preview, records, settle, view
from pyramid_state import context_identity
from pyramid_storage import load_project
from pyramid_worktree import git

LIMIT = 1024 * 1024


def _commit(root, location):
    """The commit that holds this exact text. It helps a reader and proves nothing."""
    try:
        if git(root, "--literal-pathspecs", "status", "--porcelain", "--", location):
            return None
        return git(root, "--literal-pathspecs", "log", "-1", "--format=%H", "--", location) or None
    except (OSError, subprocess.SubprocessError, PyramidError):
        return None


def _documents(root, locations, *, commits):
    """Map each location to its text and digest, or to None when it cannot be quoted."""
    found = {}
    for location in locations:
        path = root / location
        try:
            # A link could lead outside the project or to generated output.
            info = path.lstat()
            if path.resolve() != path or not stat.S_ISREG(info.st_mode) or info.st_size > LIMIT:
                raise ValueError
            data = path.read_bytes()
            found[location] = {"text": data.decode("utf-8"), "revision": "sha256:" + hashlib.sha256(data).hexdigest(),
                               "commit": _commit(root, location) if commits else None}
        except (OSError, ValueError, RuntimeError):
            found[location] = None
    return found


def _requested(root, plan):
    return _documents(root, documents_needed(plan.get("rule_proposals", [])), commits=True)


def preview_rules(root, plan, container):
    return preview(plan, container, _requested(root, plan), project=native(root)) if plan.get("rule_proposals") else None


def settle_rules(root, plan, container, *, actor, at, approval=None):
    """Return the next records and what was recorded, or refuse before any write."""
    return settle(plan, container, _requested(root, plan), actor=actor, at=at, approval=approval,
                  project=native(root) if plan.get("rule_proposals") else None)


def inspect_rules(project, full=False, node_id=None):
    paths, plan, state = load_project(project, recover=False)
    latest = [chain[-1] for chain in records(state.get("rules")).values()]
    report = view(plan, state, _documents(paths["root"], documents_needed(latest), commits=False),
                  context=context_identity(plan, state), full=full)
    if node_id:
        from pyramid_rule_scope import inspection
        return inspection(paths["root"], plan, state, report, node_id, full=full)
    return report
