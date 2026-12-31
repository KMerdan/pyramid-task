# Model activity, attempt provenance, and optional text estimates

[简体中文](model-activity-provenance.zh-CN.md) · [Architecture](architecture.md) · [Runtime navigation](runtime-navigation.md)

Pyramid Task preserves native model routing, receipts, CLI usage counters, and privacy-preserving attempt provenance inside the local runtime with no external collector required. It keeps **requests**, **retries/repairs**, and **accepted published results** distinct so historical outputs or CLI counts are never conflated with measured usage or retried cost.

## CLI commands and read-only summary

```bash
# Inspect attempts and accepted results for the active plan in one project
python3 plugins/pyramid-task/scripts/pyramid.py models activity \
  --project /path/to/project --json

# Inspect unbound requests (strategy assessments and pre-plan planning requests without a valid candidate; plan_ref is null)
python3 plugins/pyramid-task/scripts/pyramid.py models activity \
  --project /path/to/project --unbound --json
```

- `models activity` is strictly **read-only**, requires no `--host` flag, takes no project lock, runs no Git command, and is excluded from `inspect --usage` self-counting.
- External consumers (such as the read-only observation snapshot) reuse the lock-free, write-free helper `pyramid_activity.activity_summary(paths, plan, state)`, which returns the same `pyramid-model-activity-v1` shape scoped to the current worktree and plan.

## Record contract (`model-activity.schema.json` and `model-run.schema.json`)

| Field | Value / meaning |
| --- | --- |
| `schema` | `"pyramid-model-activity-v1"` |
| `status` | `"available"` (store readable, all results linked, no anomalies), `"empty"` (no attempts or results), `"partial"` (store readable with unlinked historical receipts, corrupt/out-of-range rows, provenance conflicts, or scan-cap truncation), or `"unavailable"` (attempt store unreadable or externally switched to SQLite WAL; `attempt_count` is `null` and `attempts` is `[]`) |
| `plan_ref` | 64-char lowercase hex reference for the active plan, or `null` for `--unbound` |
| `attempt_count`, `result_count`, `unlinked_count` | Deduplicated counts over read records only (`attempt_count` is `null` when `status == "unavailable"`, never backfilled with `0` or `result_count`) |
| `truncated` | `true` when more than 50 attempts or 50 results exist (arrays cap at 50 items each, most recent attempts first) or when the per-category 4,096-row scan limit is exceeded (which also sets `status: "partial"`) |
| `worker_usage` | Optional `codex_app_server` totals for measured worker turns in the scan window. Missing measurements stay unknown. |
| `attempts[]` | `{operation, role, attempt_id, parent_attempt_id, started_at, kind, status, result_ref, provenance: "worker", text_estimate}` where `kind` is `"request"`, `"context_retry"`, or `"repair"`, `status` is `"started"`, `"failed"`, `"returned"`, or `"published"`, and `result_ref` is non-null only when `status == "published"`. Unbound `--unbound` attempts also include `models select` strategy assessments (`operation: "assess"`, `role: "plan"`, `plan_ref: null`) whenever `assess` actually invokes a worker (explicit `--lean` skipping assessment, invalid inputs, `confirm`, and `preflight` add zero records) |
| `results[]` | Committed event receipts: `{operation, role, attempt_id, result_ref, provenance}` where `provenance` is `"linked"` (non-null `attempt_id`) or `"unlinked"` (`attempt_id: null`); `assess` is never included in active-plan results or snapshot counts |

When a routed request is recorded in `model-run.schema.json`, an optional `attempt` object (`{"schema": "pyramid-attempt-ref-v1", "attempt_id": "<64hex>"}`) links the accepted receipt back to its worker attempt. Compatibility boundaries with `5.3.0`:
- The `5.3.0` runtime can read incremental receipts containing `attempt` for un-reselected, ungated initial planning receipts and passes validation/inspection;
- The `5.3.0` strict `model-run.schema.json` (`additionalProperties: false`) rejects incremental receipts that include `attempt`;
- When `PYRAMID_USAGE=off` or the attempt store is unavailable, receipts keep the original fields without `attempt`.

## Measured worker tokens

Each ephemeral Codex worker runs one turn. A successful turn contributes its latest `thread/tokenUsage/updated` cumulative `tokenUsage.total` matching both thread and turn before completion. A missing or invalid final measurement contributes nothing. Each observed attempt counts once, including a measured retry or a completed turn whose output later fails validation. The optional private `codex_usage` table stores only the attempt ID and five counters. Receipts, old databases and disabled collection require no migration or history access.

The current plan snapshot exposes the same `activity.worker_usage` summary. `turns` counts measured attempts among the latest 4,096 read, even when the output lists only 50. `total_tokens` equals `input_tokens` plus `output_tokens`. Those already include `cached_input_tokens` and `reasoning_output_tokens` respectively. Keep Hook measurements separate because they can cover the same requests. The summary excludes ordinary host chat and cannot establish account costs.

## Environment controls, privacy, and failure boundaries

- **Disable new attempt collection (`PYRAMID_USAGE=off`)**: suppresses writing new attempt records while leaving model routing, task execution, error handling, native `inspect --usage`, and read-only `models activity` queries intact.
- `PYRAMID_USAGE_DIR` selects the private directory that holds `model-activity.sqlite3` (`PRAGMA user_version = 1`) beside `usage.sqlite3`. A write failure leaves routing, task execution and errors unchanged. The read result depends on what is available.
  - If the directory is readable but read-only and no database exists, accepted receipts may be unlinked. In that case the query returns `partial` with `attempt_count: 0`. Zero counts the records found. It cannot rule out a request.
  - An unreadable store or a database switched externally to WAL yields `unavailable` with `attempt_count: null`. The reader avoids creating SQLite sidecar files.
- A recorded attempt can fail locally before the host starts. A `failed` entry alone cannot establish that a provider received a request or charged for it.
- **Optional heuristic text estimates (`PYRAMID_TEXT_ESTIMATES=on`)**: off by default (`text_estimate: null`). When enabled, records `{"method": "utf8_bytes_div_4", "input": <int>, "output": <int|null>}` computed as `ceil(utf8_bytes / 4)` from the actual request and returned text. **Estimates are heuristics only — never billing, never measured tokens, and never inferred from accepted outputs or CLI invocation counts.**
- **Strict provenance and privacy**:
  - Historical receipts without an `attempt` reference remain explicitly `provenance: "unlinked"` with `attempt_id: null`. Pyramid never guesses links from identical output hashes, host session IDs, or manual reruns.
  - `models select` strategy assessments (`operation: "assess"`) and planning requests that did not produce a valid candidate stay `--unbound` (`plan_ref: null`) and are never retroactively attached to a later plan.
  - Raw prompts, model answers, secrets, and account details are never persisted in `model-activity.sqlite3` or exported by `models activity`.

## Runnable temporary-project example

```bash
box="$(mktemp -d)"
pyr=plugins/pyramid-task/scripts/pyramid.py
plan=plugins/pyramid-task/assets/example-plan.json
mkdir -p "$box/home" "$box/usage" "$box/project"

env -i HOME="$box/home" PYRAMID_USAGE_DIR="$box/usage" \
  PATH=/usr/bin:/bin PYRAMID_USAGE=off PYTHONDONTWRITEBYTECODE=1 \
  python3 "$pyr" create --project "$box/project" --actor planner --plan "$plan" --json >/dev/null

# Active plan activity (empty when no routed calls have run)
env -i HOME="$box/home" PYRAMID_USAGE_DIR="$box/usage" \
  PATH=/usr/bin:/bin PYRAMID_USAGE=off PYTHONDONTWRITEBYTECODE=1 \
  python3 "$pyr" models activity --project "$box/project" --json

# Unbound pre-plan requests
env -i HOME="$box/home" PYRAMID_USAGE_DIR="$box/usage" \
  PATH=/usr/bin:/bin PYRAMID_USAGE=off PYTHONDONTWRITEBYTECODE=1 \
  python3 "$pyr" models activity --project "$box/project" --unbound --json
```

## Verification status

- **Documentation CLI smoke checks (isolated temporary directories, `env -i`, `PYRAMID_USAGE=off`, `PYTHONDONTWRITEBYTECODE=1`, Python 3.12.13)**:
  - Verified `models activity --project <project> --json` and `--unbound --json` both exit `0` and emit valid `pyramid-model-activity-v1` JSON (`status: "empty"`, `attempt_count: 0`, `result_count: 0`, `unlinked_count: 0`, `truncated: false`, non-null `plan_ref` for the active plan and `plan_ref: null` for `--unbound`).
- Independent CLI tests with simulated hosts checked failed attempts, repair, context retries, repeated output, replayed receipts, privacy markers and the snapshot summary. Routing and task outcomes matched with collection enabled, disabled or unable to write. Older receipts without attempt IDs remained unlinked.
