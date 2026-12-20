"""Local preparation for routed stages. A change review cannot qualify a candidate."""
from __future__ import annotations

import hashlib
import json

from pyramid_errors import PyramidError
from pyramid_verification import MAX_OBSERVATION_ARTIFACTS


# Observed Codex turn/start text limit. The host can impose tighter limits.
CODEX_CHAR_LIMIT = 1_048_576


def check_size(host, prompt):
    if host == "codex" and len(prompt) > CODEX_CHAR_LIMIT:
        raise PyramidError(f"Composed Codex input is {len(prompt)} characters (limit {CODEX_CHAR_LIMIT}). "
                           "Narrow the supplied evidence without omitting required coverage.")


def check_proof_bundle(instructions):
    """Only inspect a structured pass proposal, never quoted historical proof in prose."""
    candidate = instructions if instructions.startswith("{") else instructions.partition("\n")[2].lstrip()
    if not candidate.startswith("{"):
        return
    try:
        packet = json.loads(candidate)
    except (ValueError, RecursionError):
        return
    if not isinstance(packet, dict):
        return
    for field in ("useIfPass", "reuseIfPass", "proofs"):
        entries = packet.get(field)
        if not isinstance(entries, list):
            continue
        for i, entry in enumerate(entries):
            run = entry.get("run") if isinstance(entry, dict) else None
            observations = run.get("observations") if isinstance(run, dict) else None
            if not isinstance(observations, list):
                continue
            for j, observation in enumerate(observations):
                files = observation.get("artifacts") if isinstance(observation, dict) else None
                if isinstance(files, list) and len(files) > MAX_OBSERVATION_ARTIFACTS:
                    raise PyramidError(f"{field}[{i}].run.observations[{j}] has {len(files)} artifacts "
                                       f"(limit {MAX_OBSERVATION_ARTIFACTS}). Keep originals and supply "
                                       "a bounded, traceable evidence set before Check.")


def matching_blocks(base, current, width=8):
    """Monotone, exact line matches. Skip ambiguous anchors and retain their context."""
    positions = {}
    for i in range(0, len(base) - width + 1, width):
        key = tuple(base[i:i + width])
        positions[key] = i if key not in positions else -1
    floor = start = 0
    while start + width <= len(current):
        old = positions.get(tuple(current[start:start + width]), -1)
        if old < floor:
            start += 1
            continue
        end = start + width
        while end < len(current) and old + end - start < len(base) and current[end] == base[old + end - start]:
            end += 1
        yield old, start, end
        floor = old + end - start
        start = end


def focused_review(previous, current, keep):
    """Expose only current text. A base is a comparison reference, never trusted evidence."""
    if not previous.strip() or not current.strip():
        raise PyramidError("Both review inputs must have content")
    if not keep or any(not token.strip() or len(token.splitlines(keepends=True)) != 1
                       or token != token.strip() for token in keep):
        raise PyramidError("Specify the case or symbol to retain with --review-keep")
    if current == previous or any(token not in current for token in keep):
        return current, None
    base = previous.splitlines(keepends=True)
    lines = current.splitlines(keepends=True)
    # Keep instructions, boundaries, all changes and both sides of each edit.
    protected = [False] * len(lines)
    for i, line in enumerate(lines):
        if any(token in line for token in keep):
            for j in range(max(0, i - 16), min(i + 17, len(lines))):
                protected[j] = True
    spans = []
    cursor = 0
    for old, start, end in matching_blocks(base, lines):
        left, right = max(start + 16, 96), end - 16
        for limit in range(left, right + 1):
            if limit < right and not protected[limit]:
                continue
            if limit - left >= 16:
                spans.append("".join(lines[cursor:left]))
                first = old + left - start
                spans.append(f"\n[Unchanged current lines {left+1}-{limit} omitted, "
                             f"matching base lines {first+1}-{first+limit-left}]\n")
                cursor = limit
            left = limit + 1
    if not spans:
        return current, None
    spans.append("".join(lines[cursor:]))
    summary = {
        "scope": "changes-only",
        "base_sha256": hashlib.sha256(previous.encode()).hexdigest(),
        "input_sha256": hashlib.sha256(current.encode()).hexdigest(),
    }
    focused = ("Advisory change review only. The following current input omits unchanged spans. "
               "Review visible changes and affected conditions. Do not certify the full candidate. "
               'If missing context matters return {"status":"needs_full_input"}.\n' + "".join(spans))
    if len(focused.encode()) >= len(current.encode()):
        return current, None
    return focused, summary
