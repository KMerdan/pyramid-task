"""Optional trusted host adapter for explicitly managed disposable Git checkouts.

Import with the plugin's scripts directory on sys.path. No CLI hook runs this.
The host supplies a private, exclusively controlled root and handoff evidence.
"""
from __future__ import annotations

import os
from pathlib import Path
import subprocess
import uuid

from pyramid_errors import PyramidError
from pyramid_local import fingerprint, instance
from pyramid_resource_contract import digest, require, token
from pyramid_resources import command, host_teardown


def git(root, *args):
    environment = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    environment.update(GIT_TERMINAL_PROMPT="0", GIT_OPTIONAL_LOCKS="0")
    proc = subprocess.run(["git", "-C", root, *args], env=environment,
                          capture_output=True, text=True, timeout=90)
    require(proc.returncode == 0, "Git could not confirm " + args[0])
    return proc.stdout.rstrip("\n")


def checkout_binding(repo, base, tree, candidate):
    require(tree.parent == base and tree.is_dir() and not tree.is_symlink()
            and (tree / ".git").is_file() and not (tree / ".git").is_symlink(),
            "Checkout outside managed root")
    common = Path(git(repo, "rev-parse", "--path-format=absolute", "--git-common-dir")).resolve()
    other = Path(git(tree, "rev-parse", "--path-format=absolute", "--git-common-dir")).resolve()
    admin = Path(git(tree, "rev-parse", "--absolute-git-dir")).resolve()
    require(common == other and admin.parent == common / "worktrees"
            and Path(git(tree, "rev-parse", "--show-toplevel")).resolve() == tree,
            "Git administrative identity mismatch")
    require(not (admin / "locked").exists(), "Locked checkout")
    return fingerprint(["git.worktree", instance(repo), instance(common), instance(base),
                        instance(tree), instance(admin), candidate])


def preflight(repo, candidate, inputs, *, allow_tracked=False):
    require(isinstance(candidate, str) and len(candidate) in (40, 64)
            and all(c in "0123456789abcdef" for c in candidate), "Expected a full commit ID")
    require(git(repo, "rev-parse", "--verify", candidate + "^{commit}") == candidate,
            "Supply a resolved commit")
    omitted = (".pyramid", "docs/tasks")
    for path in inputs:
        require(path and "\\" not in path and not Path(path).is_absolute()
                and ".." not in Path(path).parts, "Invalid checkout input")
        name = Path(path).as_posix()
        require(all(name != d and not name.startswith(d + "/") for d in omitted),
                "Required input would be omitted. Transfer scoped proof separately")
        git(repo, "cat-file", "-e", candidate + ":" + name)
    facts = dict(tracked=bool(git(repo, "ls-tree", "-r", "--name-only", candidate, "--", *omitted)),
                 untracked=bool(git(repo, "ls-files", "--others", "--exclude-standard", "--", *omitted)),
                 ignored=bool(git(repo, "ls-files", "--others", "--ignored", "--exclude-standard",
                                  "--", *omitted)))
    require(not facts["tracked"] or allow_tracked is True,
            "Tracked metadata requires explicit sparse exclusion review")
    return facts


def request(root, action, actor, rid, expected, values):
    return command(root, action, {"actor": actor, "operation_id": uuid.uuid4().hex,
                                  "expected": expected, "resource_id": rid, "values": values})


def create(repo, base, rid, task, actor, candidate, *, inputs, allow_tracked=False):
    """On failure keep the reservation and any checkout for reconciliation."""
    repo, base = Path(repo).resolve(), Path(base).resolve(strict=True)
    tree = base / token(rid)
    require(not tree.exists() and not tree.is_symlink() and not base.is_relative_to(repo)
            and not repo.is_relative_to(tree), "Use an empty path under a separate managed root")
    require(git(repo, "rev-parse", "--show-toplevel") == str(repo), "Use the coordinator root")
    inputs = tuple(inputs)
    facts = preflight(repo, candidate, inputs, allow_tracked=allow_tracked)
    prior = command(repo, "inspect")
    require(prior["status"] in ("unenrolled", "current"), "Resolve outstanding registrations")
    for row in (prior["claims"] or {}).get("resources", []):
        require(row["kind"] != "git.worktree" or row["task"] != task
                or row["operation"] == "active" and row["reason"] == "checkout"
                and row["consumers"], "Resolve prior diagnostic checkout first")
    reserved = request(repo, "register", actor, rid, prior["expected"],
                       dict(scope="task", task=task, reason="checkout", kind="git.worktree",
                            ownership="created-exclusive", recovery="recreate-from-git",
                            evidence=fingerprint(candidate)))
    git(repo, "worktree", "add", "--no-checkout", "--detach", str(tree), candidate)
    git(tree, "sparse-checkout", "set", "--no-cone", "/*", "!/.pyramid/", "!/docs/tasks/")
    git(tree, "read-tree", "-mu", "HEAD")
    require(not (tree / ".pyramid").exists() and not (tree / "docs/tasks").exists(),
            "Unexpected runtime files in checkout")
    for path in inputs:
        source = tree / path
        require(source.is_file() and source.resolve().is_relative_to(tree), "Missing scoped input")
    native = checkout_binding(repo, base, tree, candidate)
    held = request(repo, "hold", actor, rid, reserved["expected"], {"identity": native})
    return dict(identity=native, expected=held["expected"], candidate=candidate,
                resource_id=rid, actor=actor, exclusions=facts)


def retire(repo, base, handle, *, expected, integrated, proof, helpers_exited,
           authorized, exclusive):
    """Host must exclude native users through the entire call. Never force removal."""
    repo, base = Path(repo).resolve(), Path(base).resolve(strict=True)
    rid = token(handle["resource_id"])
    tree = base / rid
    digest(proof)
    require(exclusive is True and authorized is True and helpers_exited is True,
            "Require explicit authorization, exclusive access and joined helpers")
    require(integrated == git(repo, "rev-parse", "HEAD"), "Confirm integration at current HEAD")

    def remove(item):
        native = checkout_binding(repo, base, tree, handle["candidate"])
        require(native == item["identity"] and item["evidence"] == fingerprint(handle["candidate"]),
                "Reused checkout path")
        require(git(tree, "rev-parse", "--abbrev-ref", "HEAD") == "HEAD", "Attached branch")
        admin = Path(git(tree, "rev-parse", "--absolute-git-dir"))
        for flag in ("index.lock", "HEAD.lock", "rebase-apply", "rebase-merge", "MERGE_HEAD",
                     "CHERRY_PICK_HEAD", "REVERT_HEAD", "BISECT_START", "sequencer"):
            require(not (admin / flag).exists(), "Unfinished Git operation")
        for entry in git(tree, "ls-files", "-v", "-z").split("\0"):
            if entry:
                require(not entry[0].islower(), "Cannot verify assume-unchanged entries")
                if entry[0] == "S":
                    require(not os.path.lexists(tree / entry[2:]), "Unexpected sparse file")
        require(not git(tree, "status", "--porcelain=v1", "-z", "--ignored",
                        "--untracked-files=all", "--ignore-submodules=none"),
                "Checkout contains changes or ignored files")
        heads = {git(tree, "rev-parse", "HEAD"), handle["candidate"]}
        heads.update(git(tree, "reflog", "show", "--format=%H", "HEAD").splitlines())
        for head in heads:
            git(repo, "merge-base", "--is-ancestor", head, integrated)
        require(git(repo, "rev-parse", "HEAD") == integrated, "Integration changed")
        git(repo, "worktree", "remove", str(tree))
        entries = git(repo, "worktree", "list", "--porcelain", "-z").split("\0")
        return dict(identity=native, evidence=fingerprint([proof, integrated, native]),
                    absent=not tree.exists() and not tree.is_symlink()
                    and "worktree " + str(tree) not in entries)

    return host_teardown(repo, rid=rid, actor=handle["actor"], expected=expected,
                         identity=handle["identity"], authorization=authorized,
                         handoff=True, check_and_remove=remove)
