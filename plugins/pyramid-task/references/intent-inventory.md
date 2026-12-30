# Find work across checkouts

Use the bundled CLI from either host. Keep cross-project queries local and only
show records the user requested. Treat every row as a reference. Inspect the
current project again before any action.

## Discover selected roots

```bash
python3 ../../scripts/pyramid.py intents discover --root DIR --json
python3 ../../scripts/pyramid.py intents discover --root DIR --linked --apply --json
```

Use up to 32 named roots. Add `--linked` only when the user also selected their
registered Git worktrees (up to 64 per root). Skip symbolic links, Git metadata,
Pyramid snapshots, environments, dependency folders and caches. The default
directory walk stops at 10,000 visits or depth 64. Set `--scan-limit` from 1 to
100,000. Each V3 candidate is validated separately. Git registration checks
include the checkout's administrative files. No project, project lock or missing
path is created by discovery.

Review `coverage.gaps`, `coverage.excluded` and the visible scope even when zero
rows are returned. `--limit` (1–100, default 20) and `--offset` page the result,
not the search. Selection and ordering are stable for unchanged inputs. An
active lifecycle inside a backup, fixture or ambiguous copy has `active: false`.
The case-insensitive directory hints include examples, samples, fixtures,
testdata, backups, archives, snapshots and staging. Review unfamiliar copies.
A shared plan ID or matching contents do not establish a unique project.

Only `--apply` refreshes the per-user inventory, for **all** eligible verified
projects within scope. It preserves existing records for unavailable sources.
A verified move is reported separately for review. No cache entry authorizes
resuming, closing, deleting files or releasing ownership.
