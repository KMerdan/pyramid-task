"""Validate a proposed gate at the project boundary. Never invoke a project command."""
from __future__ import annotations

import os
from pathlib import Path
import shutil
import stat
import subprocess

from pyramid_coverage_policy import gate_errors
from pyramid_errors import PyramidError
from pyramid_files import load_json


def _read_gate(path: Path) -> dict:
    try:
        data = load_json(path)
    except (OSError, UnicodeError) as exc:
        raise PyramidError("Cannot read the coverage policy") from exc
    if set(data) != {"coverage_gate"}:
        raise PyramidError("Expected a JSON object containing only coverage_gate")
    errors = gate_errors(data["coverage_gate"])
    if errors:
        raise PyramidError(errors[0])
    return data["coverage_gate"]


def _verify_base(root: Path, base: str) -> None:
    # Require a local commit, not an abbreviated name, a tag, or a tree.
    git = shutil.which("git")
    if not git or Path(git).resolve().is_relative_to(root):
        raise PyramidError("Changed-line coverage requires Git outside the project")
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull, GIT_NO_LAZY_FETCH="1",
               GIT_ALLOW_PROTOCOL="", GIT_NO_REPLACE_OBJECTS="1", GIT_OPTIONAL_LOCKS="0",
               GIT_TERMINAL_PROMPT="0", LC_ALL="C")
    try:
        args = [str(Path(git).resolve()), "--no-pager", "-c", "core.fsmonitor=false",
                "rev-parse", "--show-toplevel", "--verify", base + "^{commit}"]
        result = subprocess.run(args, cwd=root, env=env, stdin=subprocess.DEVNULL,
                                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=10)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise PyramidError("Cannot verify coverage_gate.base") from exc
    if result.returncode or result.stdout.splitlines() != [os.fsencode(root), base.encode()]:
        raise PyramidError("coverage_gate.base must identify an existing commit in this Git worktree")


def check_coverage_decision(root: Path, plan: dict) -> None:
    """Apply an optional repository floor without accepting a command from the repository."""
    gate = plan.get("coverage_gate")
    path = root / ".pyramid-coverage.json"
    try:
        mode = path.lstat().st_mode
    except FileNotFoundError:
        pass
    except OSError as exc:
        raise PyramidError("Cannot inspect the repository coverage policy") from exc
    else:
        if not stat.S_ISREG(mode):
            raise PyramidError("Repository coverage policy must be a regular file")
        required = _read_gate(path)
        if (not isinstance(gate, dict) or gate["minimum"] < required["minimum"]
                or dict(gate, minimum=required["minimum"]) != required):
            raise PyramidError("Approved coverage_gate must meet the repository minimum and match "
                               "its scope, exclusions, baseline, format and runner")
    if isinstance(gate, dict) and gate["scope"] == "changed":
        _verify_base(root, gate["base"])


def planning_decision(root: Path, option: str | None) -> dict:
    decision = {}
    if option is not None:
        policy = "off" if option == "off" else _read_gate(Path(option).expanduser())
        decision["coverage_gate"] = policy
    check_coverage_decision(root, decision)
    return decision
