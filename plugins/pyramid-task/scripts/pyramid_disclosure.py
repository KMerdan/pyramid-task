"""Minimize draft inputs. Keep disclosure and consent metadata local."""
from __future__ import annotations

import re
from pathlib import Path

from pyramid_errors import PyramidError
from pyramid_files import load_json, write_json
from pyramid_stage_context import encode_context, fields
from pyramid_state import canonical_sha256

PROFILES = ("full", "task", "minimal")
DATA_CLASSES = ("synthetic", "interface", "source", "test-results", "evidence", "other")
DECISIONS = ("allow-scope", "allow-prompt", "denied", "revoked")
DRAFT_FIELDS = ("title", "purpose", "non_goals", "allowed_write_scope", "acceptance_criteria", "required_evidence")
# Detect common machine-local prefixes, including separators escaped inside JSON.
# This is a locator filter. It cannot classify arbitrary text as public or safe.
_PREFIX = (r"(?:file:/+|/(?:Users|home|private|tmp|var|Volumes|root|opt|mnt|etc|srv|run|workspace)/|"
           r"~[/\\]|[a-z]:(?<![a-z0-9][a-z]:)[/\\]+|\\{2,4}[a-z0-9][a-z0-9_.-]{1,62}\\{1,2}(?=[a-z0-9_$-]))")
_LOCAL = re.compile(_PREFIX + r"""[^\s"'<>()`|;,\[\]{}，。；、]*""", re.I)
_QUOTED = re.compile(r"""(["'])(""" + _PREFIX + r"""[^\r\n"']*)\1""", re.I)
_LABEL = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_.:-]{0,95}")
_SHA = re.compile(r"[a-f0-9]{64}")


def local_count(text):
    return len(_LOCAL.findall(text))


def redact(value, root, namespace="input"):
    """Deterministic aliases within a single payload. Never persist the lookup table."""
    aliases = {}
    prefix = str(root).rstrip("/\\")

    def alias(path):
        return aliases.setdefault(path, f"[{namespace}-local-{len(aliases) + 1}]")

    def walk(obj):
        if isinstance(obj, str):
            if prefix and obj == prefix:
                return "[project]"
            if prefix:
                obj = obj.replace(prefix + "/", "[project]/").replace(prefix + "\\", "[project]/")
            obj = _QUOTED.sub(lambda m: m[1] + alias(m[2]) + m[1], obj)
            return _LOCAL.sub(lambda m: alias(m[0]), obj)
        if isinstance(obj, list):
            return [walk(item) for item in obj]
        if isinstance(obj, dict):
            return {key: walk(v) for key, v in obj.items()}
        return obj

    return walk(value)


def draft_context(binding, packet, profile, root, budget, *, preview=False, rules_withheld=False):
    op = binding["operation"]
    if profile not in ("minimal", "task") or not binding.get("node") or op not in ("work", "advise", "review"):
        raise PyramidError("Draft context requires node work, advice or an optional review")
    context = {"schema": "pyramid-draft-context-v1", "profile": profile,
               "role": binding["role"], "operation": op}
    if rules_withheld:
        context["rules_withheld"] = True
    if profile == "task":
        context["task"] = redact(fields(packet, DRAFT_FIELDS), root, "task")
    serialized = encode_context(context)
    if local_count(serialized):
        raise PyramidError("Unresolved local path in the draft contract")
    if not preview and len(serialized.encode()) > budget:
        raise PyramidError(f"Draft context requires at least {len(serialized.encode())} UTF-8 bytes")
    return context


def draft_prompt(memory, instructions):
    return ("Pyramid draft only. Use only this material. Return a JSON object with the requested "
            "proposal or findings. No tools, submission, certification or verdict. Local path aliases "
            "are references. If more information is needed return {\"status\":\"needs_context\"}.\n"
            + instructions + "\nStage context:\n" + encode_context(memory))


def describe(root, binding, context, supplied, sent, prompt, recipient, classes):
    """Scope identity includes the policy, role, revision-bound guard and actual automatic content."""
    if recipient is not None and not _LABEL.fullmatch(recipient):
        raise PyramidError("Use a non-secret provider/account label for --recipient")
    profile = context.get("profile", "full")
    automatic = encode_context(context)
    descriptors = {k: len(encode_context(v).encode()) for k, v in sorted(context.items())}
    scope = {"project_sha256": canonical_sha256(str(root)), "binding_sha256": canonical_sha256(binding),
             "host": binding["host"], "model": binding["model"], "resolved": binding.get("resolved"),
             "role": binding["role"], "operation": context["operation"], "node": context["node"]
             if profile == "full" else binding["node"], "profile": profile,
             "recipient": recipient, "declared_input": sorted(set(classes)),
             "context_sha256": canonical_sha256(context)}
    return {"scope": scope, "scope_sha256": canonical_sha256(scope),
            "automatic_field_bytes": descriptors, "automatic_local_paths": local_count(automatic),
            "input_local_paths": local_count(supplied), "prompt_local_paths": local_count(prompt),
            "sent_input_bytes": len(sent.encode()), "draft_input_changed": profile != "full" and supplied != sent,
            "host_uses_project_cwd": True,
            "consent": "untracked"}


def record_path(root, name):
    path = Path(name).expanduser()
    if path.is_symlink() or not path.parent.is_dir():
        raise PyramidError("Use a local consent file in an existing private directory")
    path = path.resolve()
    if path.is_relative_to(root) or (path.exists() and not path.is_file()):
        raise PyramidError("Keep the consent file outside the project")
    return path


def read_record(path):
    record = load_json(path)
    if (set(record) != {"schema", "scope", "scope_sha256", "prompt_sha256", "decision", "reference"}
            or record["schema"] != "pyramid-consent-v1" or record["decision"] not in DECISIONS
            or not isinstance(record["scope"], dict)
            or canonical_sha256(record["scope"]) != record["scope_sha256"]
            or not isinstance(record["prompt_sha256"], str) or not _SHA.fullmatch(record["prompt_sha256"])
            or not isinstance(record["reference"], str) or not _LABEL.fullmatch(record["reference"])):
        raise PyramidError("Invalid local consent record")
    return record


def save_decision(root, host, preview, name, decision, reference):
    """Record a coordinator-supplied user decision. Never infer consent from a preview."""
    if preview.get("schema") != "pyramid-preflight-v1" or preview.get("dispatched") is not False:
        raise PyramidError("Supply an unsent models preflight result")
    info = preview.get("disclosure")
    scope = info.get("scope") if isinstance(info, dict) else None
    if (not isinstance(scope, dict) or scope.get("project_sha256") != canonical_sha256(str(root))
            or host != scope.get("host") or not scope.get("node")
            or canonical_sha256(scope) != info.get("scope_sha256")
            or not isinstance(preview.get("prompt_sha256"), str) or not _SHA.fullmatch(preview["prompt_sha256"])
            or not _LABEL.fullmatch(reference) or decision not in DECISIONS):
        raise PyramidError("Invalid preview, project, host or opaque decision reference")
    if decision.startswith("allow") and (not scope.get("declared_input") or not scope.get("recipient")):
        raise PyramidError("Declare the recipient and input classes before recording consent")
    if decision == "allow-scope" and (scope.get("profile") not in ("task", "minimal")
                                      or "other" in scope["declared_input"]):
        raise PyramidError("Reusable scope requires a draft with specific data classes")
    path = record_path(root, name)
    if path.exists() and read_record(path)["scope"] != scope:
        raise PyramidError("The consent file belongs to another scope")
    record = {"schema": "pyramid-consent-v1", "decision": decision, "reference": reference,
              "scope": scope, "scope_sha256": info["scope_sha256"], "prompt_sha256": preview["prompt_sha256"]}
    write_json(path, record)
    return record


def compare_decision(root, name, info, prompt_sha):
    path = record_path(root, name)
    if not path.exists():
        return "missing"
    record = read_record(path)
    if record["decision"] in ("denied", "revoked"):
        return record["decision"]
    scope = info["scope"]
    if not scope["recipient"] or not scope["declared_input"] or record["scope"] != scope:
        return "scope-changed"
    if record["decision"] == "allow-scope":
        return "scope-match" if scope["profile"] in ("task", "minimal") and "other" not in scope["declared_input"] else "scope-changed"
    return "prompt-match" if record["prompt_sha256"] == prompt_sha else "prompt-changed"
