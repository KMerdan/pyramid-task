"""Measured Codex counts for one ephemeral worker. Never part of a model receipt."""
from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar

SOURCE = "codex_app_server"
SCAN_LIMIT = 4096
MAX_TOTAL = (1 << 53) - 1  # Preserve integer precision in JSON consumers.
FIELDS = ("input_tokens", "cached_input_tokens", "output_tokens", "reasoning_output_tokens", "total_tokens")
_HOST_FIELDS = ("inputTokens", "cachedInputTokens", "outputTokens", "reasoningOutputTokens", "totalTokens")
_CURRENT = ContextVar("pyramid_worker_usage", default=None)


@contextmanager
def capture_usage():
    # Keep the existing worker return value and all canonical receipts unchanged.
    counts = {}
    token = _CURRENT.set(counts)
    try:
        yield counts
    finally:
        _CURRENT.reset(token)


def current_usage():
    return _CURRENT.get()


def valid_counts(counts, limit=MAX_TOTAL // SCAN_LIMIT):
    return (all(type(counts[k]) is int and 0 <= counts[k] <= limit for k in FIELDS)
            and counts["cached_input_tokens"] <= counts["input_tokens"]
            and counts["reasoning_output_tokens"] <= counts["output_tokens"]
            and counts["total_tokens"] == counts["input_tokens"] + counts["output_tokens"])


def codex_total(usage):
    total = usage.get("total") if isinstance(usage, dict) else None
    if isinstance(total, dict):
        counts = {k: total.get(host_key) for k, host_key in zip(FIELDS, _HOST_FIELDS)}
        if valid_counts(counts):
            return counts
