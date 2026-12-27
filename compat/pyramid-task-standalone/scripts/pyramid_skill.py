#!/usr/bin/env python3
"""Build, install, check, roll back and remove the standalone Pyramid Task skill.

Run it from a Pyramid Task checkout or from a built or installed copy of the skill.
Each command prints one JSON object. Exit code 0 is success; 2 is refused or failed.
This file must stay readable by older interpreters so they can print the version error.
"""
import sys

if sys.version_info < (3, 10):
    sys.stdout.write('{"ok": false, "error": "Python 3.10 or later is required. '
                     'Run this script with a newer interpreter such as python3.12."}\n')
    raise SystemExit(2)

import argparse
import contextlib
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import subprocess

sys.dont_write_bytecode = True

NAME = "pyramid-task-standalone"
SCHEMA = "pyramid-standalone-skill-v1"
MARKER = "install.json"
RUNTIME = ".runtime"
PREVIOUS = ".previous"
# SKILL.md is copied last so a half-written directory is not a discoverable skill.
ENTRY = ("agents/openai.yaml", "references/installation.md", "schemas/install.schema.json",
         "scripts/pyramid_skill.py", "SKILL.md")
# read_marker() enforces schemas/install.schema.json without leaving the standard library.
FIELDS = {"schema", "skill", "runtime_version", "project_format", "content_sha256", "source", "files"}
VERSION = re.compile(r"(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)(-[0-9A-Za-z.-]+)?(\+[0-9A-Za-z.-]+)?")
SHA256 = re.compile(r"[0-9a-f]{64}")
COMMIT = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")
RELATIVE = re.compile(r"(?!/)(?!(?:.*/)?\.\.(?:/|$)).+")
HERE = Path(__file__).resolve().parents[1]
# Leftovers of an interrupted run. Hidden so Codex does not list them.
STAGING, OLD, REMOVING = ("." + NAME + suffix for suffix in (".staging", ".old", ".removing"))


class Refusal(Exception):
    def __init__(self, message, **details):
        super().__init__(message)
        self.details = details


def sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def matches(pattern, value):
    return isinstance(value, str) and pattern.fullmatch(value) is not None


def valid_source(source):
    if source is None:
        return True
    return (isinstance(source, dict) and set(source) == {"commit", "uncommitted_changes"}
            and (source["commit"] is None or matches(COMMIT, source["commit"]))
            and type(source["uncommitted_changes"]) is bool)


def read_marker(folder):
    """The manifest of a directory this installer wrote, or None if it is missing, foreign or damaged."""
    try:
        data = json.loads((folder / MARKER).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or set(data) != FIELDS:
        return None
    files = data["files"]
    valid = (data["schema"] == SCHEMA and data["skill"] == NAME and matches(VERSION, data["runtime_version"])
             and type(data["project_format"]) is int and data["project_format"] >= 1
             and matches(SHA256, data["content_sha256"]) and valid_source(data["source"])
             and isinstance(files, dict) and bool(files)
             and all(matches(RELATIVE, name) and matches(SHA256, digest) for name, digest in files.items()))
    return data if valid else None


def present_files(folder):
    """Every installed file or link, without the marker, the kept version and caches."""
    found = {}
    for base, folders, files in os.walk(folder):
        here = Path(base)
        links = [name for name in folders if (here / name).is_symlink()]
        folders[:] = [name for name in folders if name not in links and name != "__pycache__"
                      and not (here == folder and name == PREVIOUS)]
        for name in files + links:
            path = here / name
            relative = path.relative_to(folder).as_posix()
            if relative == MARKER or name == ".DS_Store" or name.endswith(".pyc"):
                continue
            found[relative] = "link" if path.is_symlink() else sha256(path)
    return found


def differences(folder):
    expected, actual = read_marker(folder)["files"], present_files(folder)
    return {"missing": sorted(set(expected) - set(actual)),
            "modified": sorted(k for k in set(expected) & set(actual) if expected[k] != actual[k]),
            "extra": sorted(set(actual) - set(expected))}


def intact(folder):
    return read_marker(folder) is not None and not any(differences(folder).values())


def load_module(path, name):
    if not path.is_file():
        raise Refusal("The runtime is incomplete: missing " + name + ".py. Install again.")
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def git(checkout, *args):
    try:
        done = subprocess.run(["git", "-C", str(checkout), *args], capture_output=True,
                              text=True, timeout=10, check=True)
    except (OSError, subprocess.SubprocessError):
        return None
    return done.stdout.strip()


def source_bundle():
    """Collect the files to install from this copy or from the checkout around it."""
    if (HERE / RUNTIME).is_dir():
        if not intact(HERE):
            raise Refusal("This copy is damaged or has local changes. Install from a checkout "
                          "or from a freshly built skill directory.")
        runtime, origin = HERE / RUNTIME, read_marker(HERE).get("source")
    else:
        repository = HERE.parent.parent
        runtime = repository / "plugins" / "pyramid-task"
        if HERE.parent.name != "compat" or not runtime.is_dir():
            raise Refusal("No runtime next to this script. Run compat/" + NAME + "/scripts/pyramid_skill.py "
                          "from a Pyramid Task checkout, or use a built skill directory.")
        top = git(repository, "rev-parse", "--show-toplevel")
        origin = None
        # An exported tree inside some other repository must not borrow that repository's commit.
        if top and Path(top).resolve() == repository:
            changes = git(repository, "status", "--porcelain", "--", "plugins/pyramid-task", "compat/" + NAME)
            origin = {"commit": git(repository, "rev-parse", "HEAD"), "uncommitted_changes": bool(changes)}
    scripts = runtime / "scripts"
    # Reuse the runtime's own file list and digest so there is one definition of a complete runtime.
    pin = load_module(scripts / "pyramid_runtime_pin.py", "pyramid_runtime_pin")
    contracts = load_module(scripts / "pyramid_assurance_contracts.py", "pyramid_assurance_contracts")
    try:
        inventory = pin.inventory(runtime)
        pin.manifest(runtime, runtime, contracts.RUNTIME_VERSION, contracts.PROJECT_FORMAT_VERSION, inventory)
    except (OSError, ValueError) as exc:
        raise Refusal("The source runtime is incomplete or inconsistent: " + str(exc))
    sources = {RUNTIME + "/" + relative: runtime / relative for relative in inventory}
    for relative in ENTRY:
        path = HERE / relative
        if path.is_symlink() or not path.is_file():
            raise Refusal("The skill source is incomplete: missing " + relative)
        sources[relative] = path
    marker = {"schema": SCHEMA, "skill": NAME, "runtime_version": contracts.RUNTIME_VERSION,
              "project_format": contracts.PROJECT_FORMAT_VERSION,
              "content_sha256": pin.content_digest(inventory), "source": origin,
              "files": {relative: sha256(path) for relative, path in sources.items()}}
    return marker, sources


def write_skill(folder, marker, sources):
    folder.mkdir()
    (folder / MARKER).write_text(json.dumps(marker, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    for relative in sorted(sources, key=lambda item: item == "SKILL.md"):
        destination = folder / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(sources[relative], destination)
    if not intact(folder):
        raise Refusal("The source changed while it was being copied. Run the command again.")


def summary(marker):
    return {key: marker[key] for key in ("runtime_version", "project_format", "content_sha256", "source")}


def kept_version(folder):
    previous = folder / PREVIOUS
    return summary(read_marker(previous)) if previous.is_dir() and intact(previous) else None


@contextlib.contextmanager
def locked(directory):
    try:
        import fcntl
    except ImportError:
        yield
        return
    handle = os.open(directory, os.O_RDONLY)
    try:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise Refusal("Another install command is running for " + str(directory))
        yield
    finally:
        os.close(handle)


def unowned(path):
    return Refusal("This installer cannot confirm that it wrote everything in " + str(path) + ", so it is "
                   "left untouched. Move it away and repeat; --force does not remove it.", path=str(path))


def local_changes(folder):
    """Files added or changed since install, kept version included. Refuses a .previous it did not write."""
    found = differences(folder)
    changes = {"modified": found["modified"], "extra": found["extra"]}
    previous = folder / PREVIOUS
    if previous.exists() or previous.is_symlink():
        if previous.is_symlink() or not previous.is_dir():
            raise unowned(previous)
        if read_marker(previous) is not None:
            for kind, names in local_changes(previous).items():
                changes[kind] += [PREVIOUS + "/" + name for name in names]
        elif any(previous.iterdir()):
            raise unowned(previous)
    return changes


def disposable(path, half_copied=False):
    """True only when deleting path loses nothing: it is empty, or this installer wrote all of it."""
    if path.is_symlink() or not path.is_dir():
        return False
    if not any(path.iterdir()):
        return True
    if read_marker(path) is None:
        return False
    try:
        changes = local_changes(path)
    except Refusal:
        return False
    # An interrupted copy leaves a short file under a listed name; that is still our own output.
    return not changes["extra"] and (half_copied or not changes["modified"])


def discard(folder):
    """Delete a checked directory. Markers go last so an interrupted delete stays recognizable."""
    previous = folder / PREVIOUS
    if previous.is_dir() and not previous.is_symlink():
        discard(previous)
    for entry in list(folder.iterdir()):
        if entry.name == MARKER:
            continue
        if entry.is_dir() and not entry.is_symlink():
            shutil.rmtree(entry)
        else:
            entry.unlink()
    (folder / MARKER).unlink(missing_ok=True)
    folder.rmdir()


def check_leftovers(directory):
    """Refuse, before anything is written, if a hidden name holds data that would be lost."""
    target = directory / NAME
    for name in (STAGING, OLD, REMOVING):
        path = directory / name
        if not (path.exists() or path.is_symlink()):
            continue
        # With no target, a marked .old is the only installed copy. It is moved back, not deleted.
        restores = (name == OLD and not (target.exists() or target.is_symlink())
                    and not path.is_symlink() and read_marker(path) is not None)
        if not restores and not disposable(path, half_copied=name == STAGING):
            raise unowned(path)


def recover(directory):
    """Finish or undo an interrupted run before starting another."""
    check_leftovers(directory)
    target, staging, old, removing = (directory / name for name in (NAME, STAGING, OLD, REMOVING))
    for leftover in (removing, staging):
        if leftover.is_dir():
            discard(leftover)
    if not old.exists():
        return
    if read_marker(old) is None:
        old.rmdir()  # Empty, or check_leftovers would have refused.
        return
    if not (target.exists() or target.is_symlink()):
        os.replace(old, target)
        return
    if target.is_symlink() or read_marker(target) is None:
        raise unowned(target)
    previous, older = target / PREVIOUS, old / PREVIOUS
    if not previous.exists():
        # The swap finished but the replaced version was not yet put away.
        if intact(old) and read_marker(old)["files"] != read_marker(target)["files"]:
            if older.is_dir():
                discard(older)
            os.replace(old, previous)
            return
        if older.is_dir() and intact(older):
            os.replace(older, previous)
    discard(old)


def managed(target):
    """The install at target, None if nothing is there. Never accept someone else's directory."""
    if not target.exists() and not target.is_symlink():
        return None
    if target.is_symlink() or not target.is_dir() or read_marker(target) is None:
        raise Refusal(str(target) + " has no valid install.json from this installer, so it is left untouched. "
                      "Move it away or choose another --skills-dir, then install again. "
                      "--force does not remove it.", path=str(target))
    return read_marker(target)


def protect_local_changes(folder, force):
    changes = local_changes(folder)
    if any(changes.values()) and not force:
        raise Refusal("The installed skill has local changes. Copy what you need out of it, then "
                      "repeat with --force to discard them.", path=str(folder), **changes)


def version_key(text):
    core = text.split("+")[0].split("-")[0]
    return tuple(int(part) for part in core.split(".") if part.isdigit())


def install(directory, dry_run, force):
    marker, sources = source_bundle()
    target = directory / NAME
    if not dry_run:
        directory.mkdir(parents=True, exist_ok=True)
    with contextlib.nullcontext() if dry_run else locked(directory):
        (check_leftovers if dry_run else recover)(directory)
        current = managed(target)
        result = {"action": "installed", "path": str(target), **summary(marker)}
        keep_current = False
        if current:
            healthy = intact(target)
            same = current["files"] == marker["files"]
            if healthy and same:
                return {**result, "action": "unchanged", "previous": kept_version(target)}
            protect_local_changes(target, force)
            old, new = version_key(current["runtime_version"]), version_key(marker["runtime_version"])
            result["action"] = ("repaired" if same else "upgraded" if new > old
                                else "downgraded" if new < old else "replaced")
            result["replaced"] = summary(current)
            # A damaged or identical copy is not worth keeping; keep the last good one instead.
            keep_current = healthy and not same
        if dry_run:
            return {**result, "dry_run": True}
        staging, old = directory / STAGING, directory / OLD
        try:
            write_skill(staging, marker, sources)
            if current:
                os.replace(target, old)
            os.replace(staging, target)
        except BaseException:
            if old.is_dir() and not target.exists():
                os.replace(old, target)
            with contextlib.suppress(OSError):
                discard(staging)  # Created by this run after recover() cleared the name.
            raise
        if current:
            kept = old / PREVIOUS
            if keep_current:
                if kept.is_dir():
                    discard(kept)
                os.replace(old, target / PREVIOUS)
            else:
                if kept.is_dir() and intact(kept):
                    os.replace(kept, target / PREVIOUS)
                discard(old)
        result["previous"] = kept_version(target)
        return result


def rollback(directory, dry_run, force):
    target = directory / NAME
    if not directory.is_dir():
        raise Refusal("Nothing is installed at " + str(target))
    with locked(directory):
        (check_leftovers if dry_run else recover)(directory)
        current = managed(target)
        if not current:
            raise Refusal("Nothing is installed at " + str(target))
        local_changes(target)  # Name a .previous this installer did not write before anything else.
        previous = target / PREVIOUS
        if not previous.is_dir() or not intact(previous):
            raise Refusal("No intact previous version is kept for " + str(target) + ", so nothing changed. "
                          "Install the wanted version from its own checkout or built skill.")
        protect_local_changes(target, force)
        healthy = intact(target)
        result = {"action": "rolled-back", "path": str(target), **summary(read_marker(previous)),
                  "replaced": summary(current)}
        if dry_run:
            return {**result, "dry_run": True}
        old = directory / OLD
        os.replace(target, old)
        os.replace(old / PREVIOUS, target)
        if healthy:
            os.replace(old, target / PREVIOUS)
        else:
            discard(old)
        result["previous"] = kept_version(target)
        return result


def uninstall(directory, dry_run, force):
    target = directory / NAME
    result = {"action": "uninstalled", "path": str(target)}
    if not directory.is_dir():
        return {**result, "action": "not-installed"}
    with locked(directory):
        (check_leftovers if dry_run else recover)(directory)
        current = managed(target)
        if not current:
            return {**result, "action": "not-installed"}
        protect_local_changes(target, force)
        result["removed"] = summary(current)
        if dry_run:
            return {**result, "dry_run": True}
        removing = directory / REMOVING
        os.replace(target, removing)
        discard(removing)
        return result


def verify(folder, project):
    marker = read_marker(folder)
    if marker is None:
        if (folder / MARKER).exists():
            raise Refusal("install.json in " + str(folder) + " is damaged or not from this installer. "
                          "Move the directory away and install again.", path=str(folder))
        if (folder / "SKILL.md").is_file() and not (folder / RUNTIME).is_dir():
            raise Refusal(str(folder) + " is the skill source without a runtime, not an install. Run "
                          "compat/" + NAME + "/scripts/pyramid_skill.py install from a full checkout.")
        raise Refusal("No standalone install at " + str(folder) + ". Run the install command.")
    found = differences(folder)
    if found["missing"] or found["modified"]:
        raise Refusal("Installed files are missing or changed. Run install again from a checkout or "
                      "built skill (add --force if files are listed as modified).",
                      path=str(folder), missing=found["missing"], modified=found["modified"])
    scripts = folder / RUNTIME / "scripts"
    result = {"action": "verified", "path": str(folder), **summary(marker),
              "cli": str(scripts / "pyramid.py"), "python": sys.executable,
              "previous": kept_version(folder)}
    if found["extra"]:
        result["warnings"] = ["Files that this installer did not create: " + ", ".join(found["extra"])]
    if project is not None:
        root = Path(project).expanduser().resolve()
        if not root.is_dir():
            raise Refusal("Project directory does not exist: " + str(root))
        pin = load_module(scripts / "pyramid_runtime_pin.py", "pyramid_runtime_pin")
        try:
            pin.check_project(root, marker["project_format"])
        except (OSError, ValueError, AttributeError) as exc:
            raise Refusal("This runtime cannot use the project at " + str(root) + ": " + str(exc) +
                          ". Use the runtime version that owns this project.")
        result["project"] = str(root)
    return result


def build(output):
    marker, sources = source_bundle()
    output = Path(output).expanduser().resolve()
    target = output / NAME
    if target.exists():
        raise Refusal("Build output already exists: " + str(target))
    if output.is_relative_to(HERE) or output.is_relative_to(HERE.parent.parent / "plugins"):
        raise Refusal("Choose a build output outside the source tree")
    output.mkdir(parents=True, exist_ok=True)
    try:
        write_skill(target, marker, sources)
    except BaseException:
        shutil.rmtree(target, ignore_errors=True)
        raise
    return {"action": "built", "path": str(target), **summary(marker)}


def host_skills_directory(host):
    if host == "claude":
        base = os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude"
        return Path(base).expanduser() / "skills"
    return Path.home() / ".agents" / "skills"


def duplicate_warnings(host, directory):
    """Codex also reads $CODEX_HOME/skills and lists both copies of one name."""
    if host != "codex":
        return []
    other = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex").expanduser() / "skills" / NAME
    if other.is_dir() and other.resolve() != (directory / NAME).resolve():
        return ["Codex will also list the copy at " + str(other) + ". Remove one of them."]
    return []


def parser():
    top = argparse.ArgumentParser(prog="pyramid_skill.py", description="Manage the standalone Pyramid Task skill")
    commands = top.add_subparsers(dest="command", required=True)
    for name, text in (("install", "Install, upgrade or repair"), ("verify", "Check an install"),
                       ("rollback", "Restore the previously installed version"),
                       ("uninstall", "Remove the installed skill")):
        command = commands.add_parser(name, help=text)
        where = command.add_mutually_exclusive_group(required=name != "verify")
        where.add_argument("--host", choices=("claude", "codex"), help="Use that host's personal skills directory")
        where.add_argument("--skills-dir", help="Use an explicit skills directory")
        if name == "verify":
            command.add_argument("--project", help="Also check that this project's format is supported")
        else:
            command.add_argument("--dry-run", action="store_true", help="Report the change without writing")
            command.add_argument("--force", action="store_true", help="Discard local changes in the installed skill")
    build_command = commands.add_parser("build", help="Assemble a self-contained skill directory")
    build_command.add_argument("--output", required=True, help="Parent directory for the built skill")
    for command in commands.choices.values():
        command.add_argument("--json", action="store_true", help="Accepted for consistency; output is always JSON")
    return top


def run(args):
    if args.command == "build":
        return build(args.output)
    directory = None
    if args.skills_dir:
        directory = Path(args.skills_dir).expanduser().resolve()
    elif args.host:
        directory = host_skills_directory(args.host).resolve()
    if args.command == "verify":
        result = verify(directory / NAME if directory else HERE, args.project)
    else:
        result = {"install": install, "rollback": rollback, "uninstall": uninstall}[args.command](
            directory, args.dry_run, args.force)
    warnings = duplicate_warnings(args.host, directory) if directory else []
    if warnings and result["action"] not in ("uninstalled", "not-installed"):
        result["warnings"] = result.get("warnings", []) + warnings
    return result


def main():
    args = parser().parse_args()
    try:
        data, code = {"ok": True, **run(args)}, 0
    except Refusal as exc:
        data, code = {"ok": False, "error": str(exc), **exc.details}, 2
    except OSError as exc:
        data, code = {"ok": False, "error": "File system error: " + str(exc)}, 2
    print(json.dumps(data, indent=2, ensure_ascii=False))
    return code


if __name__ == "__main__":
    raise SystemExit(main())
