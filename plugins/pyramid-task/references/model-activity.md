# Model attempts and accepted results

Use for questions about routed model requests, retries, repairs or which request produced an accepted result. `inspect --usage` counts CLI invocations, which are not model attempts.

```bash
python3 ../../scripts/pyramid.py models activity --project <project-root> --json
python3 ../../scripts/pyramid.py models activity --project <project-root> --unbound --json
```

The first reads the current plan. `--unbound` lists requests with no plan ID, including strategy assessments (`operation: assess`) and planning requests that never produced an accepted candidate. Both are read-only and need no host. The response follows `model-activity.schema.json` (`pyramid-model-activity-v1`).

If a model or project rule change was interrupted, the current-plan query stops. Use `validate` to recover the project before retrying. The unbound query can still read its local records without loading the plan.

- `attempts` records local attempts to invoke a worker. A missing host executable can produce `failed` before any request leaves the machine. Never infer delivery or cost from this status. `kind` is `request`, `context_retry` or `repair`, and `parent_attempt_id` links a retry to the preceding attempt in that call. `status` is `started`, `failed`, `returned` or `published`. A `started` attempt has no recorded outcome.
- `results` are receipts that a committed event accepted. `provenance: unlinked` means the request behind a result is unknown. Do not match it by output or session.
- `status` is `available`, `empty`, `partial` or `unavailable`. Treat `partial` as incomplete. Records may be missing, unreadable, conflicting or unlinked, or the scan may have exceeded its 4,096-record limit. A read-only directory with no database and unlinked receipts returns `partial` and `attempt_count: 0`. Zero readable attempts leaves the actual request count unknown. An unreadable store yields `unavailable` and `attempt_count: null`.
- Each list shows up to 50 entries. A longer list sets `truncated` even when all records were scanned successfully. Counts cover only the records read.

Attempt records stay on this machine beside the usage store and hold no prompts, answers or account details. They belong to one checkout at one path, so results accepted before a move or copy read as `unlinked`. `PYRAMID_USAGE=off` stops new attempt records and leaves accepted receipts readable. A collection failure never changes routing or task results.

Report `worker_usage` only when present. It totals measured tokens from `turns` completed, single-turn Codex workers in this query, including measured retries. Missing usage stays unknown. The count covers the scan window, even when only 50 attempts are listed. Cache and reasoning counts already contribute to input and output respectively. Keep this source separate from Hook counts that could overlap, billing data and text estimates.

Every attempt carries `text_estimate`. It is `null` unless the request was made with `PYRAMID_TEXT_ESTIMATES=on`. It then holds `method: utf8_bytes_div_4`, `input` and `output`, each the UTF-8 byte count divided by four and rounded up. `output` is `null` when no response text is available. It is not billing data. Never report it as measured tokens or cost, and never infer input or retry cost from an accepted output or a CLI count.
