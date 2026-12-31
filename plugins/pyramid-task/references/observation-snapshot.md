# Observation snapshot

One bounded, versioned read for an external read-only consumer such as a monitor. Keep using the narrower `inspect` queries for agent work. A snapshot carries no mutation guard, task packet or evidence body and grants no approval.

```bash
python3 ../../scripts/pyramid.py inspect --project <project-root> --snapshot --json
python3 ../../scripts/pyramid.py inspect --project <project-root> --snapshot --after <cursor> --event-limit 20 --json
```

The response follows `snapshot.schema.json` (`pyramid-snapshot-v1`). The read writes nothing, claims nothing and runs no project command. It validates the event chain, so its cost grows with project history.

## Act on `state`

| `state` | Exit | Action |
| --- | --- | --- |
| `ok` | 0 | Use the values together; they come from one `context`. |
| `partial` | 0 | Use what is present and check `omitted`. An omitted value is unknown, never empty, off or passed. |
| `retry` | 2 | Discard. `reason: changed` means a source moved during the read; retry a few times. `unavailable` can also mean a missing or unreadable root, so check it before retrying again. |
| `stale` | 2 | The cursor no longer matches this project, plan revision or history. Confirm the binding, then read again without `--after`. |
| `unsupported` | 2 | `reason` is `options`, `contract` or `size`. Fix the request or use the ordinary queries for the same project. |

A failed read carries no project data. Never combine it with an earlier snapshot or present an older one as current.

Pending publications or storage switches return `retry` without performing recovery. Redirected canonical metadata returns `unsupported`. A replacement root, metadata directory or lock invalidates the cursor even at the same path. Treat older cursors without this binding as `stale`.

## Read the values

- `capabilities` states what this response can report. A false `line_coverage` or `activity` leaves that part unknown; an approved coverage gate still applies. See `evidence.line_coverage.applicability` and `repository_blocked`.
- `readiness` and `evidence.proofs[].freshness` (`current`, `stale`, `missing`) are evaluated at read time. `status.gates[].verification` is the recorded verdict.
- `continuation` is reference only and never authorizes a takeover. When `omitted.continuation` is `null`, a missing checkpoint ID can mean the local record could not be verified. Keep any formal handoff flag visible.
- `activity` counts cover only the records read. Report tokens only from optional `activity.worker_usage`, scoped to its measured Codex worker turns. Keep missing usage unknown and avoid adding overlapping Hook measurements.
- Lists stop at 16 rows. `omitted` gives the number left out, or `null` when a source is unavailable. `has_more` concerns events only.
- Compare `revisions.evidence` and `revisions.continuation` even when `context.graph_version` is unchanged.
- Query details only if `capabilities.activity` is true and `models --help` lists `activity`. Otherwise skip the query and leave the details unknown. A snapshot with `state: "ok"` can have `activity.status` set to `unsupported`.
- `revisions.activity` covers the summary status, counts, truncation flag and any measured worker usage. When details are supported and an attempt shows `started`, periodically re-read `models activity --project ROOT --json` with a retry limit. A change to `failed` or `published` can leave the digest unchanged. Treat a missing outcome as unknown.
- Avoid overlapping polls or suspending an active read. Project writes and checkpoint saves can wait for the snapshot to release its shared lock.

## Follow events

The first read returns a `cursor` at the end of history and no events. Pass it back with `--after` to receive later events in order (`--event-limit` 1 to 50, default 20). While `has_more` is true, continue from the returned cursor.

Model reselections and rule exception grants or revocations appear as event summaries. No model selections, reasons or approval references appear in the page.
