# Read-only history queries and missing-worktree protection

[简体中文](history-read-only.zh-CN.md) · [Architecture](architecture.md) · [Runtime navigation](runtime-navigation.md)

Read-only `history` queries inspect committed cross-intent chronicles without ever creating directories, `.pyramid/` metadata, or `.pyramid/lock` files. This prevents a query against an absent or moved Git worktree path from leaving behind a lock directory that would misplace a later `git worktree move` return (for example moving `C` back to `A` and landing inside `A/C` instead of `A`).

If a model change is pending, a read-only history query stops without starting recovery. Run `validate --project ROOT` with the same runtime to recover before retrying.

## Read-only vs. write commands

| Command form | Mode | Target project path side effects |
| --- | --- | --- |
| `history --project ROOT` (and `--intent`, `--path`, `--commit`, `--replay`, filters) | Read-only | None. Never creates `ROOT`, `ROOT/.pyramid`, or `ROOT/.pyramid/lock` |
| `history --project ROOT --doctor` | Read-only | None. Reports ledger health and pending transactions without creating paths or auto-repairing |
| `history --project ROOT --repair` | Explicit write | Finishes a recoverable pending history transaction on an existing project |
| `history --project ROOT --bind ...` | Explicit write | Appends a Git code binding to an existing chronicle |

No new CLI flags, top-level commands, or JSON schemas are added. By default, independent CLI usage telemetry may still write `usage.sqlite3` to the configured user state directory (which can be redirected by `PYRAMID_USAGE_DIR` or `XDG_STATE_HOME`); set `PYRAMID_USAGE=off` to disable usage telemetry.

## Runnable examples

Replace `/path/to/...` with your local paths:

```bash
# Query a valid V3 project's history (read-only)
python3 plugins/pyramid-task/scripts/pyramid.py history \
  --project /path/to/project --json

# Run ledger health diagnostics without creating lock files
python3 plugins/pyramid-task/scripts/pyramid.py history \
  --project /path/to/project --doctor --json

# Filter chronicles by intent (read-only; exits 0 with count=0 if no matching chronicle exists yet)
python3 plugins/pyramid-task/scripts/pyramid.py history \
  --project /path/to/project --intent PLAN-001 --json

# Read replay context for an existing completed or archived chronicle (read-only; pick an ID from history --json)
python3 plugins/pyramid-task/scripts/pyramid.py history \
  --project /path/to/project --replay PLAN-001 --json
```

## Diagnostics on missing, inaccessible, or moved roots

| Condition | Exit code | Behavior and contract |
| --- | --- | --- |
| Missing root (e.g. moved worktree old path `A`) | `2` | Prints `{"ok": false, "error": "..."}` advising to check `--project` and retry at the current root; `A` remains absent |
| Existing directory without `.pyramid/` project metadata | `2` | Same JSON error envelope; directory remains untouched (zero new files or directories) |
| Inaccessible root or `.pyramid/history` directory (e.g. `chmod 000`) | `2` | Same JSON error envelope advising to check `--project` and permissions; never misreports permission errors as missing or corrupt history |
| Root moved or replaced while a read lock is being acquired | `2` | Same JSON error envelope; creates no files at the old path |
| Valid V3 project (including a copy without `.pyramid/lock` or with no matching chronicles yet): general, filter (`--intent`, `--path`, `--commit`), and `--doctor` queries | `0` | Preserves existing history output (`pyramid-history-query-v1`, `count: 0` when no matching chronicle exists, even when a newly created plan already has an `intent-start` record); synchronizes cleanly with concurrent writers when a lock exists |
| Valid V3 project queried with `--replay PLAN-ID` | `0` or `2` | Exits `0` (`schema: "pyramid-replay-context-v1"`) when that completed or archived chronicle exists; exits `2` (`{"ok": false, "error": "Unknown intent chronicle: ..."}`) when no matching chronicle exists yet, without creating files. Exit `2` therefore does not always indicate a missing or inaccessible path |

An error from a read-only `history` query **never establishes** that project history or work has been lost, and the runtime never performs automatic discovery, relocation, or repair during a read query.

## Verification and reproducibility

- **Documentation CLI smoke checks (isolated temporary directories, `env -i`, `PYRAMID_USAGE=off`, `PYTHONDONTWRITEBYTECODE=1`, Python 3.12.13)**:
  - Verified `history --project <missing> --json` exits `2` with the JSON error envelope and leaves `<missing>` absent.
  - Verified `history --project <empty-dir> --doctor --json` exits `2` with the JSON error envelope and leaves `<empty-dir>` empty (0 entries).
  - Verified on a newly created `greenfield` V3 project (`example-plan.json`) that `history --intent PLAN-001 --json` exits `0` (`count: 0`), `history --replay PLAN-001 --json` exits `2` (`Unknown intent chronicle: PLAN-001`), and once a chronicle exists (`archive`), `history --replay PLAN-001 --json` exits `0` (`schema: "pyramid-replay-context-v1"`).
- **Reproducible test commands**: run `PYRAMID_USAGE=off PYTHONDONTWRITEBYTECODE=1 python3 -m unittest plugins/pyramid-task/tests/test_history_read_only.py` for moved Git linked worktree return (`A -> C -> A`), directory hash invariance, permission denials, and concurrent write/archive locking, plus `PYRAMID_USAGE=off PYTHONDONTWRITEBYTECODE=1 python3 tools/validate_repository.py` and `make check` for full repository checks (not executed inside this guide itself).
