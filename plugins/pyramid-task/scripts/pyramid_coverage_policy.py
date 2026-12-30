"""Pure planning rules. A coverage-gated plan requires a schema-aware writer."""
from __future__ import annotations

from fnmatch import fnmatchcase
from functools import lru_cache
from pathlib import PureWindowsPath
import re


def _pattern(value) -> bool:
    if (not isinstance(value, str) or not 0 < len(value) <= 512 or not value.isprintable()
            or "\\" in value or PureWindowsPath(value).drive):
        return False
    parts = value.split("/")
    return (len(parts) <= 64 and parts[0] != ".pyramid"
            and all(part not in ("", ".", "..", ".git") and ("**" not in part or part == "**")
                    for part in parts))


def _matches(name, pattern):
    parts, glob = name.split("/"), pattern.split("/")

    @lru_cache(None)
    def match(i, j):
        if j == len(glob):
            return i == len(parts)
        if glob[j] == "**":
            return match(i, j + 1) or (i < len(parts) and match(i + 1, j))
        return i < len(parts) and fnmatchcase(parts[i], glob[j]) and match(i + 1, j + 1)

    return match(0, 0)


def measured_source(name: str, gate: dict) -> bool:
    return (any(_matches(name, pattern) for pattern in gate["include"])
            and not any(_matches(name, pattern) for pattern in gate["exclude"]))


def _excluded_tree(source: str, exclusion: str) -> bool:
    # Prove only complete subtree exclusions. The eventual measurement must
    # still reject an empty set of executable lines.
    if exclusion in ("**", "**/*"):
        return True
    return any(exclusion.endswith(suffix) and source.startswith(exclusion[:-len(suffix)] + "/")
               for suffix in ("/**", "/**/*"))


def gate_errors(policy, *, repository: bool = False) -> list[str]:
    if not isinstance(policy, dict):
        return ["Expected a coverage_gate object"]
    fields = {"scope", "minimum", "include", "exclude", "command", "format"}
    if repository and "base" in policy:
        return ["Omit coverage_gate.base from the repository policy. Set it on each changed-line plan."]
    if policy.get("scope") == "changed" and not repository:
        fields.add("base")
        base = policy.get("base")
        if not isinstance(base, str) or not re.fullmatch("[0-9a-f]{40}([0-9a-f]{24})?", base):
            return ["coverage_gate.base must be a full Git commit ID"]
    if set(policy) != fields or policy["scope"] not in ("changed", "project"):
        return ["Invalid coverage_gate fields or scope"]
    if type(policy["minimum"]) is not int or not 1 <= policy["minimum"] <= 100:
        return ["coverage_gate.minimum must be an integer percentage from 1 to 100"]
    if policy["format"] not in ("coverage-json", "lcov"):
        return ["Unsupported coverage_gate.format"]
    for key in ("include", "exclude"):
        paths = policy[key]
        if (not isinstance(paths, list) or len(paths) > 64 or not all(map(_pattern, paths))
                or len(set(paths)) != len(paths) or (key == "include" and not paths)):
            return [f"Invalid coverage_gate.{key} source patterns"]
    if set(policy["include"]) & set(policy["exclude"]):
        return ["A coverage_gate.include pattern cannot be excluded verbatim"]
    if all(any(_excluded_tree(source, exclusion) for exclusion in policy["exclude"])
           for source in policy["include"]):
        return ["coverage_gate.exclude covers every included source pattern"]
    cmd = policy["command"]
    if (not isinstance(cmd, list) or not 2 <= len(cmd) <= 64
            or not all(isinstance(arg, str) and arg.strip() and arg.isprintable()
                       and len(arg) <= 1024 for arg in cmd)
            or any(token in cmd[0] or sum(a.count(token) for a in cmd) != 1
                   for token in ("{report}", "{junit}"))):
        return ["coverage_gate.command requires an argv with one {report} and one {junit} placeholder"]
    return []


def meets_minimum(gate, required: dict) -> bool:
    """Only the threshold may increase. All other approved fields are fixed."""
    return (isinstance(gate, dict) and type(gate.get("minimum")) is int
            and gate["minimum"] >= required["minimum"]
            and dict(gate, minimum=required["minimum"]) == required)


def coverage_applies(plan: dict, node: dict) -> bool:
    return (node["selection"] == "primary" and
            (node["kind"] == "audit" or node["id"] == plan["intent"]["id"]))


def coverage_blockers(plan, node=None, status=None) -> list[str]:
    """A missing live measurement is never authority to approve a gated candidate."""
    gate = plan.get("coverage_gate")
    if not isinstance(gate, dict) or (node is not None and not coverage_applies(plan, node)):
        return []
    if status is not None and status["current"]["valid"] is True:
        return []
    reason = status["current"]["reason"] if status else "current evidence required"
    return [f"Code coverage ({gate['scope']} >= {gate['minimum']}%): {reason}. "
            "Run coverage --collect with the approved command before joint or final audit and closure."]
