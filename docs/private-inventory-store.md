# Private incremental inventory store

[简体中文](private-inventory-store.zh-CN.md) · [Identity contract](identity-contract.md) · [Architecture](architecture.md) · [Runtime navigation](runtime-navigation.md) · [Performance measurements](inventory-performance.md)

After a successful outer canonical project commit, Pyramid Task refreshes a single per-user private summary shard for that verified live project. The canonical `.pyramid/` directory remains the sole authority for lifecycle state, policy, and task ownership; the private inventory is a reference-only `last_known` summary and never blocks a canonical commit when unavailable.

Use `intents --attention --json` from any directory. Check `coverage` and each row's `freshness`. Use `intents show SELECTOR --json` for one task list or `intents discover --root DIR --json` to locate earlier work. The [inventory guide](../plugins/pyramid-task/references/intent-inventory.md) explains selected roots, explicit refresh, moves, reversible dismissal, forgetting and guarded recovery.

Git reminders use empty markers scoped to the repository, component and observed location. A stale marker cannot redirect a reminder after relinking. The private `dismissed-SELECTOR` files affect reminders and filtering only. Neither kind of record grants a project action or worktree retirement.

## Storage location and privacy requirements

- **Default directory**: `${XDG_STATE_HOME:-$HOME/.local/state}/pyramid-task/inventory-v1`
- **Explicit override**: `PYRAMID_INVENTORY_DIR=/absolute/path/to/private-dir`
- **Path and permission rules**:
  - The inventory directory must be an **absolute path**, must **not** be a symbolic link, must lie **outside** the project root, must be owned by the current OS user, and must have strict `0700` permissions (if the directory does not yet exist, Pyramid creates it with mode `0700`).
  - Each project instance is stored as one atomic `0600`, user-owned, non-symlink JSON shard named by a hash of the project's native root and `.pyramid` `(device, inode)` identities (`<sha256>.json`).
  - **Excluded from records**: checkpoint body text, test evidence contents, secrets, and executable instructions are never written into inventory shards. Labels containing common credential markers are replaced with `[redacted]`, and users must still avoid placing secrets in titles, owners, paths, or IDs.

## Record contract (`inventory-record.schema.json`)

| Field | Value / contract |
| --- | --- |
| `schema` | `"pyramid-inventory-record-v1"` |
| `authority` | `"reference_only"` (never authorizes a takeover, waiver, or rollback of a valid close) |
| `freshness` | `"last_known"` |
| `observation` | Embedded verified `live` `pyramid-identity-observation-v1` record (with registered checkout and non-null `guard` and `revision.event`) |
| `title` | Current intent title |
| `last_activity`, `validated_at` | UTC ISO-8601 timestamps |
| `archive_id`, `restored_from` | Optional archive/restore provenance IDs (`string` or `null`) |
| `history` | Verified history ledger references (`{record_id, record_type, plan_id, sha256}`) |
| `unfinished` | Unverified `primary` executable tasks in the current plan only: `{id, execution, verification, owner, lease_expires_at, active_handoff_id, paused_by, pause_mode, last_handoff_id, last_paused_by}` |
| `workspace_origin` | Optional digest of the original workspace path after a verified move, used only to explain checkpoint availability |
| `digest` | SHA-256 integrity digest over the record |

## Commit boundaries and role separation

- **Outer commit refresh only**: refreshes run once after successful outer mutations (`create`, `take`, `update` including `update --status release`, `audit`, `pause`, `resume`, `replan`, `close`, `reopen`, `archive`, `reset`, `new-intent`, `restore`, plus `assess`, `impact`, `amend`, and `expand --apply` when they emit an outer event). Nested operations are coalesced. Read-only queries, `checkpoint`, `history`, resource operations, previews (`--preview`), rejected mutations, and no-op `stale-handoff` results never refresh or publish uncommitted state.
- **No foreground discovery or model calls**: refreshing touches only the named project root under its existing V3 lock (re-checking the source before atomic publication) and never scans sibling directories or calls a model. Resolved older directories record only information that passed identity and project validation.
- **Distinct roles**: resource holders remain authoritative in `resources` (`.pyramid/resource-claims.json`), separate from current task `owner` and pause actors (`paused_by` / `last_paused_by`).
- **Restore and history invariants**: restoring an archive preserves newer history records, and historical tasks never enter the current ready set or `unfinished` list.

## Degraded coverage, recovery, and unrecoverable gaps

- **Refused publication vs. rebuilding a corrupt private shard**:
  - **Refused publication (existing shard preserved unchanged)**: if the inventory directory is public or not `0700`, read-only, unwritable, replaced by an unsafe file/symlink, holds an incompatible future record schema, or the project source cannot be verified for continuity/validity, the canonical project command still succeeds with its original `stdout` and exit code `0`, **preserves any existing shard unchanged** (or creates nothing if absent), and writes only a path-free warning to `stderr`:
    ```text
    Pyramid: inventory coverage degraded. The project commit succeeded.
    ```
  - **Corrupt private `0600` shard (rebuilt on that commit)**: when the inventory directory is private (`0700`) and safe, and only an owned non-symlink `0600` shard file is corrupt (for example truncated `{`), the next successful outer commit still exits `0`, emits the `stderr` degraded warning, and **rebuilds and atomically replaces** that shard from the verified reachable project source. A missed refresh or damaged private shard can also be repaired explicitly via `intents discover --root DIR --apply`.
- **V3 continuation vs. older-version reverse write-back**:
  - **Supported continuation and compatible mixed writes**: a project created with an older V3 release (such as `v3.0.0` without a history ledger) and continued by the current runtime passes validation and refreshes normally. `v5.3.0` itself does not refresh the private inventory; when the project remains valid after `v5.3.0` writes, a subsequent current-runtime commit refreshes the shard normally.
  - **Older-version reverse write-back**: if an older `v3.0.0` writer mutates a project after current-runtime writes (for example `update --status release`), it does not update current head/context/event-chain metadata, so current `validate` fails and `inspect --identity` reports `unverified` / `project-invalid`. Inventory refresh refuses to publish from an unverified source: any existing shard stays byte-for-byte unchanged (`last_known`, `reference_only`), and no shard or directory is created if none exists.
- **Environments without `fcntl`**: on platforms lacking Python's `fcntl` file locking (such as Windows), private inventory summaries cannot be published; each canonical project commit still succeeds with its original `stdout` and exit code `0` and emits the `stderr` degraded warning (`Pyramid: inventory coverage degraded. The project commit succeeded.`), writing no shard. This fallback has only been verified by simulating missing `fcntl` — real Windows hosts have not been tested.
- **Stale pause after external close + removed root**: if an older writer (or a run with an unavailable index) closes a paused task and the project directory is later deleted externally, the stale shard still shows the pause only as `freshness: "last_known"`. An inventory record never authorizes reclaiming ownership or undoing a valid close.
- **What cannot be rebuilt**: if **both** the project source directory and the private inventory shard are missing or unrecoverably lost, neither the last-known path nor the unfinished task summary can be reconstructed locally.

## Runnable temporary-project example

Run in a POSIX shell with isolated `HOME`, `XDG_STATE_HOME`, and `PYRAMID_INVENTORY_DIR` (let Pyramid create the `0700` directory or `chmod 700` it beforehand):

```bash
box="$(mktemp -d)"
pyr=plugins/pyramid-task/scripts/pyramid.py
plan=plugins/pyramid-task/assets/example-plan.json
handoff=plugins/pyramid-task/assets/example-handoff-draft.json
mkdir -p "$box/home" "$box/state" "$box/project"

env -i HOME="$box/home" XDG_STATE_HOME="$box/state" \
  PYRAMID_INVENTORY_DIR="$box/inventory" \
  PATH=/usr/bin:/bin PYRAMID_USAGE=off PYTHONDONTWRITEBYTECODE=1 \
  python3 "$pyr" create --project "$box/project" --actor planner --plan "$plan" --json >/dev/null

env -i HOME="$box/home" XDG_STATE_HOME="$box/state" \
  PYRAMID_INVENTORY_DIR="$box/inventory" \
  PATH=/usr/bin:/bin PYRAMID_USAGE=off PYTHONDONTWRITEBYTECODE=1 \
  python3 "$pyr" take --project "$box/project" --node RESEARCH-101 --actor worker --json >/dev/null

env -i HOME="$box/home" XDG_STATE_HOME="$box/state" \
  PYRAMID_INVENTORY_DIR="$box/inventory" \
  PATH=/usr/bin:/bin PYRAMID_USAGE=off PYTHONDONTWRITEBYTECODE=1 \
  python3 "$pyr" pause --project "$box/project" --node RESEARCH-101 --actor worker \
  --reason "handoff check" --handoff "$handoff" --json >/dev/null

ls -la "$box/inventory"
```

## Verification and reproducibility

- **Documentation CLI smoke checks (isolated temporary directories, `env -i`, `PYRAMID_USAGE=off`, `PYTHONDONTWRITEBYTECODE=1`, using explicit Python 3.12.13 binary; note that `env -i PATH=/usr/bin:/bin python3` uses the system `/usr/bin/python3`, such as 3.9.6 on macOS, unless you pass a specific interpreter path)**:
  - Verified that a pre-created `0755` `PYRAMID_INVENTORY_DIR` emits `Pyramid: inventory coverage degraded. The project commit succeeded.` on `stderr` while `create`, `take`, and `pause` still exit `0` and publish no shard.
  - Verified that allowing Pyramid to create a `0700` `PYRAMID_INVENTORY_DIR` writes a `pyramid-inventory-record-v1` shard (`authority: "reference_only"`, `freshness: "last_known"`) capturing all four unfinished tasks with `RESEARCH-101` paused (`owner: "worker"`, `paused_by: "worker"`).
  - Verified that `replan --dry-run` exits `2` (`unrecognized arguments: --dry-run`), and that corrupting an existing `0600` shard to `{` followed by `take --node RESEARCH-101` exits `0`, emits the `stderr` degraded warning, and rebuilds the shard to valid `pyramid-inventory-record-v1` (`graph_version: 2`).
- **Reproducible test commands**: run `PYRAMID_USAGE=off PYTHONDONTWRITEBYTECODE=1 python3 tools/run_unit_tests.py plugins/pyramid-task/tests/test_inventory.py` and `python3 -m unittest tools/tests/test_inventory_isolation.py` for concurrent writer races, delayed older-refresh rejection, interrupted publication recovery, corrupt/read-only/unknown-version storage matrices, and legacy-writer interoperability, plus `python3 tools/validate_repository.py` and `make check` for full repository checks (this guide itself records only the smoke checks above).
