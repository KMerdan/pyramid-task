"""Pure planning rules. A coverage-gated plan requires a schema-aware writer."""
from __future__ import annotations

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


def gate_errors(policy) -> list[str]:
    if not isinstance(policy, dict):
        return ["A schema 3 plan requires a coverage_gate object"]
    fields = {"scope", "minimum", "include", "exclude", "command", "format"}
    if policy.get("scope") == "changed":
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
    cmd = policy["command"]
    if (not isinstance(cmd, list) or not 2 <= len(cmd) <= 64
            or not all(isinstance(arg, str) and arg.strip() and arg.isprintable()
                       and len(arg) <= 1024 for arg in cmd)
            or any(token in cmd[0] or sum(a.count(token) for a in cmd) != 1
                   for token in ("{report}", "{junit}"))):
        return ["coverage_gate.command requires an argv with one {report} and one {junit} placeholder"]
    return []


def coverage_blockers(plan, node=None) -> list[str]:
    """A planning-only runtime cannot attest a pass, even with a supplied report."""
    gate = plan.get("coverage_gate")
    if not isinstance(gate, dict):
        return []
    if node is not None and (node["selection"] != "primary" or
                             (node["kind"] != "audit" and node["id"] != plan["intent"]["id"])):
        return []
    return [f"Code coverage ({gate['scope']} >= {gate['minimum']}%): this build only records the policy. "
            "A coverage-verifying runtime is required for joint audit, final audit and closure."]
