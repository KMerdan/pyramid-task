"""Validate a proposed gate at the project boundary. Never invoke a project command."""
from __future__ import annotations

import os
from pathlib import Path
import shutil
import stat
import subprocess

from pyramid_coverage_policy import gate_errors, meets_minimum
from pyramid_errors import PyramidError
from pyramid_files import load_json


def _read_gate(path: Path, *, repository: bool = False) -> dict:
    try:
        data = load_json(path)
    except (OSError, UnicodeError, PyramidError) as exc:
        raise PyramidError("Cannot read the coverage policy as a JSON object") from exc
    if set(data) != {"coverage_gate"}:
        raise PyramidError("Expected a JSON object containing only coverage_gate")
    errors = gate_errors(data["coverage_gate"], repository=repository)
    if errors:
        raise PyramidError(errors[0])
    return data["coverage_gate"]


def _local_git(root: Path, *arguments: str, data: bytes | None = None) -> bytes:
    git = shutil.which("git")
    if not git or Path(git).resolve().is_relative_to(root):
        raise PyramidError("Changed-line coverage requires Git outside the project")
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull, GIT_NO_LAZY_FETCH="1",
               GIT_ALLOW_PROTOCOL="", GIT_NO_REPLACE_OBJECTS="1", GIT_OPTIONAL_LOCKS="0",
               GIT_TERMINAL_PROMPT="0", LC_ALL="C")
    try:
        args = [str(Path(git).resolve()), "--no-pager", "-c", "core.fsmonitor=false", *arguments]
        result = subprocess.run(args, cwd=root, env=env, input=data if data is not None else b"",
                                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=10, check=False)
        # git diff --no-index exits with 1 for a valid nonempty difference.
        if arguments[:2] != ("diff", "--no-index") or result.returncode != 1:
            result.check_returncode()
    except (OSError, subprocess.SubprocessError) as exc:
        raise PyramidError("Cannot verify coverage_gate.base as a local commit") from exc
    return result.stdout


def _verify_base(root: Path, base: str) -> None:
    # Require a local commit, not an abbreviated name, a tag, or a tree.
    lines = _local_git(root, "rev-parse", "--show-toplevel", "--verify", base + "^{commit}").splitlines()
    if len(lines) != 2 or lines[1] != base.encode():
        raise PyramidError("coverage_gate.base must identify an existing commit in this Git worktree")
    try:
        at_root = root.samefile(os.fsdecode(lines[0]))
    except OSError as exc:
        raise PyramidError("Cannot verify the Git worktree root for coverage_gate.base") from exc
    if not at_root:
        raise PyramidError("Changed-line coverage requires the project at the Git worktree root")


def repository_coverage_blockers(root: Path, plan: dict) -> list[str]:
    """Read the live floor without running Git, the proposed runner or any tests."""
    path = root / ".pyramid-coverage.json"
    try:
        mode = path.lstat().st_mode
    except FileNotFoundError:
        return []
    except OSError:
        return ["Cannot inspect the repository coverage policy"]
    if not stat.S_ISREG(mode):
        return ["Repository coverage policy must be a regular file"]
    try:
        required = _read_gate(path, repository=True)
    except PyramidError as exc:
        return [f"Invalid repository coverage policy in .pyramid-coverage.json. {exc}"]
    # A changed-line plan alone owns its fixed commit. A standing repository
    # rule must work for later intents that start from different commits.
    gate = plan.get("coverage_gate")
    if isinstance(gate, dict) and meets_minimum({k: v for k, v in gate.items() if k != "base"}, required):
        return []
    return [f"Approved coverage_gate must meet the repository minimum ({required['scope']} >= "
            f"{required['minimum']}%) and match its source patterns, exclusions, format and runner. "
            "Review .pyramid-coverage.json before replanning."]


def check_coverage_decision(root: Path, plan: dict) -> None:
    """Check the repository minimum and verify the plan's approved Git commit."""
    if blockers := repository_coverage_blockers(root, plan):
        raise PyramidError(blockers[0])
    gate = plan.get("coverage_gate")
    if isinstance(gate, dict) and gate["scope"] == "changed":
        _verify_base(root, gate["base"])


def planning_decision(root: Path, option: str | None) -> dict:
    decision = {}
    if option is not None:
        policy = "off" if option == "off" else _read_gate(Path(option).expanduser())
        decision["coverage_gate"] = policy
    check_coverage_decision(root, decision)
    return decision
