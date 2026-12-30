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
registered Git worktrees (up to 64 per root). For a selected component,
inspect only the same relative component in each related checkout. Skip
symbolic links, Git metadata,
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
testdata, backups, archives, snapshots and staging. A named backup or
fixture cannot hide a sole ordinary project with matching contents on
a cold rebuild. Two ordinary matching roots remain candidates pending
review. A shared plan ID or matching contents do not establish a unique
project.

Only `--apply` refreshes the per-user inventory, for **all** eligible verified
projects within scope. It preserves existing records for unavailable sources.
A verified move is reported separately for review. No cache entry authorizes
resuming, closing, deleting files or releasing ownership.

## Read the inventory

```bash
python3 ../../scripts/pyramid.py intents --attention --json
python3 ../../scripts/pyramid.py intents --all --json
python3 ../../scripts/pyramid.py intents --orphans --json
python3 ../../scripts/pyramid.py intents show SELECTOR --task NODE --json
python3 ../../scripts/pyramid.py intents doctor --json
```

Start with `intents` (attention). Use `--all` for archived, completed and
past intents and `doctor` for diagnostic coverage. Each row has a stable
selector. A plan ID is accepted only if unambiguous. Use `show` with the
selector for unfinished tasks, optionally narrowed to one node. Lists show
up to five tasks per row, prioritizing paused work. On `show`, `--offset`
and `--limit` page those tasks. Check `omitted_tasks` and `next_task_offset`.
Historical rows provide a route to `history`, never runnable tasks.

If an older writer switched intents without refreshing the index, a live
listing can show `newer-than-index` for the new intent and its history.
Use `intents show SELECTOR --root DIR --json` to verify just the named
location. This avoids reopening unrelated sources to resolve a new selector.
To refresh the private inventory, explicitly authorize
`intents discover --root DIR --apply --json` and review its coverage.

`coverage` describes the known inventory only. At most 20,000 records (96 MiB)
and 256 live locations are checked by default. Raise `--check-limit` up to
20,000 to revisit more locations or use `show` for one exact selector.
Read `lifecycle`, `location` and `reasons` separately. `closure_ready` never
marks an intent completed. `last_known` is a cached observation as of
`validated_at`. A possible orphan requires unfinished work, a missing root
on an answering device, no candidate within the checked inventory and no
coverage gaps. A path may still have moved outside that scope. Locate the
source or backup first. If both the inventory and the source were lost,
discovery cannot recover the missing task summary.

Use `inspect --project ROOT --continuation NODE` locally to recheck the
handoff, private checkpoint, holder and possible drift. A task's
`recovery.resource_consumers` counts consumers separately from the holder.
Use fresh lifecycle guards and explicit authorization for resume, close or
restore. To discontinue unfinished work, resolve outstanding claims first
and preserve the incomplete intent through archive.

## Restart and retirement

On restart, check `lifecycle --project ROOT --json`. It and `new-intent
--preview` may warn about last-known unfinished intents and paused tasks
in other checkouts of the same Git repository and component. These local
hints read at most 32 associated summaries. They never inspect another
checkout or expose task text, paths or checkpoints. Missing hints do not
establish completion. A hint leaves the independent intent available and
does not change the preview approval hash. Use the explicit inventory
query privately to choose the correct location and verify it before acting.

For managed retirement, retain a checkout with Pyramid data or unresolved
last-known work. Investigate incomplete coverage. The coordinator still
needs the authorized handoff, independent consumer release, checkout
identity, integration, lock and cleanliness checks.

## Resolve an inventory entry

Use the full current selector from `intents --all`. Each decision defaults
to a read-only preview. Read the old binding, proposed location, guards,
status and reasons with the user.

```bash
python3 ../../scripts/pyramid.py intents relink SELECTOR --to DIR --preview --json
python3 ../../scripts/pyramid.py intents relink SELECTOR --to DIR --apply --expected DIGEST --json
python3 ../../scripts/pyramid.py intents dismiss SELECTOR --preview --json
python3 ../../scripts/pyramid.py intents undismiss SELECTOR --preview --json
python3 ../../scripts/pyramid.py intents forget SELECTOR --preview --json
```

Apply only the explicitly requested local change. Repeat the same arguments,
replacing `--preview` with `--apply --expected DIGEST` using that preview's
`expected`. If the preview is blocked or stale, review a new observation.
Moving a checkout away and back or changing entries in the parent of a
missing path may invalidate an earlier review.

* Relink only a vacant former location to a named, verified successor with
  continuous project and checkout identity and the same intent. A matching
  title, Git branch or byte-for-byte copy is insufficient. Compare candidates
  using scoped discovery. Leave forks separate and investigate missing or
  uncertain sources before acting.
* Dismiss a false positive to hide it from attention, orphan and restart
  reminders. Review the reason in `--all`, `show`, `doctor` or discovery.
  Undismiss to undo. A different intent at the old address remains visible.
  Dismissal never bypasses retirement safeguards. Discovery can register
  classified examples and backups for review without making them active.
* Forget removes one local project summary including its cached history
  references. Undismiss first. Empty reminder markers and inactive dismissal
  flags may remain. A later project commit or approved discovery can list
  the project again. The source, history, checkpoints, claims and files are
  unchanged. Forgetting the only remaining summary of a missing source can
  lose all local clues to its tasks.

For actual recovery, consult the [handoff contract](handoff-contract.md)
before resume and the [lifecycle contract](lifecycle-contract.md) before
close, archive or restore. Recheck the current context and outstanding
claims at the verified source. Resolve each active and paused claim through
its authorized owner, then archive discontinued work as incomplete.
Keep newer history when restoring. A local decision digest cannot approve
any project action. Never recreate canonical files from an inventory row.

A verified move can leave the formal handoff available and the private
checkpoint unavailable. Relinking updates the address without moving a draft.
A local path digest records the original workspace for that intent until it
returns. Only a verified checkpoint in the current workspace can be used.
Loss of the index can erase the move hint.
