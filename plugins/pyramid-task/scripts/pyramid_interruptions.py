"""Local, advisory triage. No command execution, approval decision, retry or raw input in the report."""
import json
import re


ACTIONS = {
    "unconfirmed": "Check whether the previous request ran. Obtain explicit approval before retrying.",
    "context-request": "Review the requested record with the owner. Obtain explicit approval before sending it.",
    "policy": "Stop the affected operation. Follow the host policy and preserve the checkpoint.",
    "approval-timeout": "Check host review status and whether the action ran. A timeout grants no permission.",
    "disclosure": "Stop transmission. Compare the actual material, purpose and recipient to the existing decision.",
    "proof": "Recheck the candidate, required coverage and evidence files before submitting.",
    "side-effect": "Stop. Verify the exact target, isolation and effects of the requested action.",
    "denied": "Stop the denied action. Inspect the original decision.",
    "quota": "Save progress and check availability of the selected account.",
    "capacity": "Save progress and check service availability before resuming.",
    "connection": "Check connectivity and whether the previous operation completed.",
    "context": "Refresh the scoped task and compare the current evidence and worker notes.",
    "budget": "Inspect models budget and preflight. Preserve required evidence and the authorized scope.",
    "runtime": "Verify the pinned runtime and project format before resuming.",
    "unknown": "Inspect the original error before deciding how to resume.",
}


def category(message):
    text = message.casefold()
    if "cyberpolicy" in text:
        return "policy"
    if "unacceptable risk" in text or "approval denied" in text:
        if re.search(r"missing evidence|proof entries|evidence coverage|candidate.input changes|证据.{0,8}(缺失|覆盖)", text):
            return "proof"
        if re.search(r"destructive|override.{0,20}home|破坏性|覆盖.{0,10}home|真实用户目录", text):
            return "side-effect"
        if re.search(r"private (?:source|project|code|data)|external (?:model|service)|外发|发送.{0,28}模型|发送.{0,28}目的地", text):
            return "disclosure"
        return "denied"
    if "approval review did not finish" in text or "approval request timed out" in text:
        return "approval-timeout"
    if "local consent record:" in text:
        return "denied" if re.search(r"denied|revoked", text) else "disclosure"
    if "usagelimitexceeded" in text or "usage limit" in text:
        return "quota"
    if "serveroverloaded" in text or "server overloaded" in text:
        return "capacity"
    if "httpconnectionfailed" in text or "model host timed out" in text:
        return "connection"
    if "context requires at least" in text or "composed codex input" in text:
        return "budget"
    if "stage context changed" in text or "task guard changed" in text:
        return "context"
    if "candidate inputs changed" in text or "missing evidence file" in text or "artifacts (limit" in text:
        return "proof"
    if "pinned runtime" in text or ("no such file" in text and "pyramid-task/" in text):
        return "runtime"
    return "unknown"


def refused(message, kind):
    """Whether someone declined the action. The category only describes the reason."""
    text = message.casefold()
    return kind in ("policy", "denied") or "unacceptable risk" in text or "approval denied" in text


def interruption(kind, denied=False):
    return {"schema": "pyramid-interruption-v1", "category": kind, "denied": denied, "next_action": ACTIONS[kind],
            "automatic_retry": False, "authorizes_action": False}


def diagnose(message):
    try:
        error = json.loads(message)
    except (ValueError, RecursionError):
        error = None
    if isinstance(error, dict):
        error = error.get("error", error)
        if isinstance(error, dict):
            message = json.dumps([error.get("codexErrorInfo"), error.get("message")], ensure_ascii=False)
        elif isinstance(error, str):
            message = error
    kind = category(message)
    return interruption(kind, refused(message, kind))
