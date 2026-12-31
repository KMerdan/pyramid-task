# Read-only observation snapshot and bounded event reads

[简体中文](observation-snapshot.zh-CN.md) · [Architecture](architecture.md) · [Runtime navigation](runtime-navigation.md)

`inspect --snapshot` exposes one coherent, versioned, allowlisted JSON observation (`pyramid-snapshot-v1`) designed for independent read-only consumers (such as an external monitor). Agent workflows should continue using the narrower `inspect` queries (`--status`, `--continuation`, `--parallel-ready`, `--audit-readiness`); existing separate CLI queries remain intact.

Reading a snapshot writes nothing, acquires no lasting lease, launches no worker, runs no coverage command, and grants no approval.

An unfinished rule publication, model change or storage switch returns `retry`. The observer leaves recovery to a separate command, even if the project has no lock file. Redirected canonical metadata, including symlinked event files, returns `unsupported` before project loading.

## CLI syntax and runnable examples

### Runnable examples

Replace `/path/to/project` and `CURSOR_TOKEN` with your local project root and previously returned cursor:

```bash
# Initial coherent snapshot (cursor placed at tail of event chain; events is [])
python3 plugins/pyramid-task/scripts/pyramid.py inspect \
  --project /path/to/project --snapshot --json

# Bounded incremental event follow-up from the prior cursor (1..50 events, default 20)
python3 plugins/pyramid-task/scripts/pyramid.py inspect \
  --project /path/to/project --snapshot \
  --after CURSOR_TOKEN --event-limit 20 --json

# Snapshot with custom parallel-frontier agent budget
python3 plugins/pyramid-task/scripts/pyramid.py inspect \
  --project /path/to/project --snapshot --max-agents 4 --json
```

### Syntax and bounds

- `inspect --project ROOT --snapshot [--after CURSOR [--event-limit N]] [--max-agents N] --json`
- `--event-limit`: integer `1`–`50` (default `20`). Requires `--after`; passing `--event-limit` without `--after` returns `state: "unsupported"`, `reason: "options"` (exit `2`).
- **List, page, and payload bounds (not O(1) validation)**: summary lists (`ready`, `working`, `paused`, `blocked`, `gates`, `groups`, `serial`, `continuation.nodes`, `evidence.proofs`) cap at **16** rows, with overflow counts (or `null` when unavailable) reported in `omitted`. `events` caps at **50** items with `has_more` indicating additional unread events (`omitted` and `has_more` are distinct and never substitute for each other). Serialized UTF-8 output is capped at **65,536 bytes**; exceeding that cap returns `state: "unsupported"`, `reason: "size"` (exit `2`) with no partial events or resumable cursor. Note that while output size and event pages are bounded, underlying V3 verification still validates canonical files and the full event chain, so read cost grows with history length rather than remaining constant.

## `state`, exit codes, and consumer fallback

| `state` | Exit code | `reason` | Consumer action |
| --- | --- | --- | --- |
| `ok` | `0` | *(absent)* | Consume all fields together; every value comes from one validated `context` |
| `partial` | `0` | *(absent)* | Consume present fields and inspect `omitted` / `capabilities`. An omitted or unsupported field is **unknown**, never empty, `off`, or `passed` |
| `retry` | `2` | `changed` \| `unavailable` | Discard. `changed` means a project source changed during the read — retry a few times. `unavailable` can also indicate a missing or unreadable root — check reachability before retrying |
| `stale` | `2` | `cursor` | Cursor no longer matches this project, plan revision, or event chain (e.g. replan, reset, restore, cross-project, or tampered cursor). Re-verify binding and re-read without `--after` |
| `unsupported` | `2` | `options` \| `contract` \| `size` | Fix invalid flags (`options`), respect payload/version limits (`size` / `contract`), or fall back **only** to supported legacy read-only queries for the same verified project binding |

Failed (`exit 2`) responses include only metadata (`schema`, `state`, `observed_at`, `capabilities`, `reason`) and zero project data. These structured failure responses apply once a request enters the snapshot protocol; CLI syntax errors still use standard `argparse` behavior. Consumers must never merge values across different contexts or display an older snapshot as current.

Applies to existing V3 projects; if `plan_id` contains whitespace/free text or exceeds 128 characters, any node ID exceeds 128 characters, or the platform lacks `fcntl`, the snapshot returns `state: "unsupported"`, `reason: "contract"` (exit `2`). When `capabilities.events` is `false`, `cursor` is `null`; omitted or unavailable fields never imply empty values.

### Capability negotiation and Monitor `#11` fallback contract

`capabilities` advertises boolean support for `{snapshot, events, proofs, line_coverage, activity}`:

- **Coverage projection (`evidence.line_coverage`)**: allowlisted projection of native `status.line_coverage` preserving `applicability`, `scope`, `minimum`, `repository_blocked`, `current`, and `historical` separately. A committed `audit.fail` with `writer: "pyramid-coverage-v1"`, `verdict: "fail"`, and `evidence_ref: null` is accepted in `historical`, while an explicit `pass` without a valid `evidence_ref` is rejected. When the build lacks a coverage verifier (`capabilities.line_coverage: false`), an approved hard gate or repository mismatch **stays visible** (`applicability: "required"`, `repository_blocked: true` if mismatched, `current.valid: null`, `current.reason: "unsupported"`, empty `historical`). Consumers must **never** downgrade an unsupported hard gate to `"off"` or infer `"passed"` from version strings or missing fields.
- `activity` summarizes the current plan. When `capabilities.activity` is false, `activity.status` is `unsupported`. The snapshot itself can still have `state: "ok"`. Leave the attempt count unknown and skip the detail query. When the feature is present but the store is unreadable, `activity.status` is `unavailable`. Both cases return `attempt_count: null`.
- **Fallback discipline**: when `--snapshot` is unavailable or returns `unsupported`, a consumer may fall back to the separate `5.3.0` read-only queries (`inspect --status`, `--continuation`, `--parallel-ready`) **only for the same verified binding**, keeping unverified/unsupported gates visibly enforced.

## Coherent fields, `revisions`, and allowlist privacy

- **Single-context fields**: `context` (`id`, `plan_id`, `plan_revision`, `graph_version`), `status`, `readiness` (`closure_ready`, `closure_blockers`, `focus`), `frontier`, `continuation` (`authority: "reference_only"`), `evidence` (`line_coverage`, `proofs` with read-time `freshness`), `activity`, `cursor` (`v1.<64hex>` or `null`, validated server-side against project binding and in-chain SHA-256), `has_more`, and `events` (array of event objects with `{type, node, graph_version, plan_revision, context_id, sha256, previous_sha256}`).
- `revisions.evidence` and `revisions.continuation` track changes to evidence and checkpoint summaries even when `context.graph_version` and `cursor` stay the same.
- The cursor binds to the resolved location and local identities of the root, metadata directory and existing lock. Replacing any of them, even with a byte-identical copy at the same path, invalidates the cursor. Earlier cursors without that binding also return `stale`. Verify the project and read again without `--after`.
- Only the first 16 continuation rows trigger private checkpoint checks. A damaged or unverifiable checkpoint leaves the formal handoff flag visible, clears its `checkpoint_id`, and yields `partial` with `omitted.continuation: null`. The reader checks local and legacy slots for this project and never searches other worktrees for a draft.
- Event pages include `plan.models-reselected`, `rule.exception-granted` and `rule.exception-revoked` using the same public event fields. Model choices, approval references and reasons stay private.
- `revisions.activity` covers `status`, `attempt_count`, `result_count`, `unlinked_count`, `truncated` and optional [measured worker totals](model-activity-provenance.md#measured-worker-tokens) in `worker_usage`. An attempt can change from `started` to `failed` or `published` without changing any of those fields. Only query details when `capabilities.activity` is true and `models --help` lists `activity`. Run `models activity --project ROOT --json` for the same project. For a `started` attempt, repeat the query periodically with a retry limit, even if the digest stays the same. If no outcome appears, display it as unknown.
- A snapshot holds a shared lock while it reads a project with a lock file. State changes and checkpoint saves may wait for that read to finish, especially in a large project. Run one poll at a time per project and let each read finish before starting the next. Avoid suspending a reader while it holds the lock.
- **Strict allowlist**: omits raw prompts, handoff note bodies, actor names, secrets, mutation guards, and executable command arguments. All evidence references are redacted hashes (`sha256:<64hex>` or `null`).

## Verification status

- **Documentation CLI smoke checks (isolated temporary directories, `env -i`, `PYRAMID_USAGE=off`, `PYTHONDONTWRITEBYTECODE=1`, Python 3.12.13)**:
  - Verified initial `inspect --project <project> --snapshot --json` exits `0` with `schema: "pyramid-snapshot-v1"`, `state: "ok"`, `capabilities: {snapshot: true, events: true, proofs: false, line_coverage: false, activity: false}`, `v1.<64hex>` cursor, `events: []`, and `has_more: false`.
  - Verified follow-up `--after <cursor> --event-limit 10` after `take` exits `0` and returns `events[0].type == "task.taken"` with `has_more: false`.
- Independent CLI tests checked the snapshot against individual queries, the 16-row and 65,536-byte limits, paging, stale cursors and concurrent changes to plans, checkpoints and source files. The combined tests included coverage and activity summaries. They did not run the Monitor or measure contention between overlapping readers.
