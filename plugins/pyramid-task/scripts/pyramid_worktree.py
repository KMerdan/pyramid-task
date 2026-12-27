"""Read-only Git checkout facts shared by the host adapter and identity reads.

Nothing here repairs, locks or registers a worktree. Git that is present but
cannot answer stays distinct from a directory without Git.
"""
from __future__ import annotations

import os
from pathlib import Path
import subprocess

from pyramid_errors import PyramidError
from pyramid_local import native


def git(root, *args):
    environment = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    environment.update(GIT_TERMINAL_PROMPT="0", GIT_OPTIONAL_LOCKS="0")
    proc = subprocess.run(["git", "-C", root, *args], env=environment,
                          capture_output=True, text=True, timeout=90)
    if proc.returncode:
        raise PyramidError("Git could not confirm " + args[0])
    return proc.stdout.rstrip("\n")


def pointer(path, prefix=""):
    """Resolve the location named by one Git pointer file, absolute or relative."""
    text = path.read_text(encoding="utf-8").rstrip("\n")
    if not text.startswith(prefix):
        raise PyramidError("Unsupported Git pointer")
    return Path(os.path.realpath(path.parent / text[len(prefix):]))


def registered(tree, admin, common):
    """Both directions of a linked worktree record must name each other.

    A copied checkout keeps the forward pointer, and one moved without Git keeps
    a stale back pointer. Compare files, not spellings of their paths.
    """
    try:
        return (native(admin.parent) == native(common / "worktrees")
                and native(pointer(tree / ".git", "gitdir: ")) == native(admin)
                and native(pointer(admin / "gitdir")) == native(tree / ".git")
                and native(pointer(admin / "commondir")) == native(common))
    except (OSError, ValueError, PyramidError):
        return False


def enclosing(root):
    """Nearest folder holding a .git entry on this filesystem, as Git searches."""
    device = os.lstat(root).st_dev
    for folder in (root, *root.parents):
        if os.lstat(folder).st_dev != device:
            return None
        try:
            os.lstat(folder / ".git")
            return folder
        except FileNotFoundError:
            continue
    return None


def checkout(root):
    """Return repository and checkout facts. No checkout means Git is unreadable."""
    folder = enclosing(root)
    if folder is None:
        return None, dict(kind="directory", native=native(root), admin=None, registered=True)
    try:
        top, admin, common = [
            Path(os.path.realpath(line)) for line in
            git(root, "rev-parse", "--path-format=absolute", "--show-toplevel",
                "--absolute-git-dir", "--git-common-dir").split("\n")]
        entry = top / ".git"
        if native(admin) != native(common):
            kind, known = "linked", registered(top, admin, common)
        else:
            direct = entry.is_dir() and not entry.is_symlink()
            target = pointer(entry, "gitdir: ") if entry.is_file() else Path(os.path.realpath(entry))
            kind, known = "main" if direct else "separate", native(target) == native(admin)
        return dict(native=native(common)), dict(
            kind=kind, native=native(top), admin=native(admin),
            registered=known and native(folder) == native(top))
    except (OSError, ValueError, subprocess.SubprocessError, PyramidError):
        return None, None
