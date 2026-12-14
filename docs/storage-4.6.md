# Storage and resource operations in 4.6

This guide applies to the unmerged 4.6 release candidate. Keep the [V3 lifecycle](../plugins/pyramid-task/references/lifecycle-contract.md) for regular work. No daemon runs at login, shutdown or lease expiry. The Python runtime uses its standard library. Optional host adapters are separate from the scheduler.

## Choose the least invasive operation

| Need | Action | What remains protected |
|---|---|---|
| Understand growth | `storage status` and `storage plan` | Every file |
| Avoid worker duplication | Scoped sparse checkout in the trusted Git host | Canonical project, receipts, proofs and other worktrees |
| Finish a test environment | Explicit per-consumer handoff and verified host receipt | Other consumers, volumes and borrowed infrastructure |
| Export a completed archive | `storage pack` or one maintenance window | Ordinary directory and newest rollback point |
| Inspect archived evidence | `storage read` | All other members stay compressed |
| Reclaim local archive allocation | Separate operator-authorized `storage offload` | Verified package, external evidence, independent backup and rollback point |
| Return to 4.5 | `storage materialize` and check every archive | Active intent and global history |

The short examples use a POSIX shell. Set `PYR` to the absolute path of the installed `plugins/pyramid-task/scripts/pyramid.py` and `ROOT` to the trusted project root. Paths are local. Use the project owner's account. Keep untrusted repositories outside an automated cleanup scope.

```sh
python3 "$PYR" storage status --project "$ROOT" --limit 10000
python3 "$PYR" storage plan --project "$ROOT"
python3 "$PYR" resources inspect --project "$ROOT"
```

Status is bounded. Compare `groups.events.logical` across samples with `--prior-event-bytes N`. Truncation means counts are partial. Planning reads complete snapshot inventories and checks recorded proof paths. A declared area such as `evidence/` may contain additional files outside the archive. Protect unknown dependencies. Large active intents can keep growing until a switch. Live events are never pruned. File allocation, shared blocks, backup size and underlying volume free space are different quantities.

## Enroll local data

Use only filesystems supporting advisory locks, atomic same-volume moves and durable directory synchronization. Review `git ls-files -- .pyramid docs/tasks` first. Preserve existing tracking. If local controls would enter Git, stop. The operator can arrange ignored entries for `/.pyramid/local-v1/` and `/.pyramid/resource-claims.json` in advance. Existing tracked files require a separate migration decision. A copied private registry or package is bound to its original project instance. Preserve ordinary portable V3 archives for migrations.

The [resource protocol](../plugins/pyramid-task/references/resource-claims.md) describes the request envelope, consumer filter, Git and Docker host contracts. Reserve a managed object before creating it. Each consumer confirms a hold. Retain required artifacts through independent Check. End only your own hold and confirm actual removal separately. Treat stale or unverifiable snapshots as protected, even if a file still says `released`. No deletion can be authorized by a file, an AI suggestion or an elapsed timer. A host must also be able to exclude competing native users.

## Choose a maintenance window

1. Prefer interrupt recovery, explicit restore, foreground development, pending Check and evidence requests in that order. An idle coordinator may invoke `storage maintain --idle --apply` only when the operator has enabled that policy. Preview with `storage maintain --idle`. One invocation processes at most one eligible archive.
2. `close` retains the active workspace. `archive` completes a directory snapshot. For enrolled projects a verified outer `new-intent --apply` switch, `reset` or `restore` can refresh a disposable hint. Explicit planning works without that hint. `clean` only rebuilds projections.
3. Choose an older completed, untracked archive with no blockers. Keep the current workspace, its most recent rollback point and unfinished archives online. The exported members include the original snapshot, metadata, reports and referenced proof blobs within that snapshot. Separate host files, Git source, arbitrary external evidence and the entire model-run directory are outside the export.
4. Set `ARCHIVE` to the exact selected archive ID. Leave room for the output, a full isolated trial tree, filesystem overhead and safety reserve. Packing verifies original bytes, individual hashes and a full V3 trial restoration. Changing an input invalidates eligibility.

```sh
python3 "$PYR" storage pack --project "$ROOT" --archive "$ARCHIVE"
python3 "$PYR" storage verify --project "$ROOT" --archive "$ARCHIVE"
python3 "$PYR" storage read --project "$ROOT" --archive "$ARCHIVE" --member manifest.json
```

Inline member data is base64. For members over 1 MiB specify `--output` with a new path outside the project. Metadata queries do not expand bundles. A verified package lives in `.pyramid/local-v1/packs/<archive-id>/`. The extra copy consumes space. Staging is under the same private root. Resume an interrupted pack for the same ID after checking the source. The next pack only reconciles the identified packing job.

## Optional directory retirement

Use a quiescent, trusted project with no 4.5 or unmanaged readers. Keep a verified independent copy of the **entire** package directory outside the project, with its catalog, manifest and ZIP. Protect external proof inputs independently. Prefer a separate volume. An independent same-volume copy protects against deletion of one directory only. The standard CLI compares its entries, digests and identity. Keep the routine export-only if the operator cannot control all writers, consumers, backups and reader versions.

Set `BACKUP` to the independent directory. Review the estimated net allocated bytes, including the retained local backup. If the preview passes, preserve its exact `expected` token as `GUARD`. Only the operator can explicitly confirm an exclusive 4.6 window and approve removal of the exact directory.

```sh
python3 "$PYR" storage offload --project "$ROOT" --archive "$ARCHIVE" --backup "$BACKUP"
```

After this separate decision, append `--apply --exclusive --expected "$GUARD"` to that command. The token expires on relevant drift. Never automate approval from the preview. Insufficient savings, missing evidence, pending readers, unknown local state or Git tracking must stop retirement. Keep the package and backup after the command.

## Restore, interruptions and downgrade

Reserve room for the expanded archive, verification work and a rollback of the current generation. The [A–F workload](releases/4.6.0-rc.1.md) observed 560 KiB of additional allocation during export and about 1.19 MiB during cold restore. The difference grows with the current project and history. Let the runtime check the target volume again before proceeding. A previous successful pack cannot guarantee room to restore today.

A cold restore verifies its isolated target and prepares the current rollback point before publishing the replacement generation. The newer project ledger survives. Expect a new restore event and refreshed projections. Historical leases confer no rights over current resources. Reconcile live holds and separately check the code revision, inputs, external services and databases.

```sh
python3 "$PYR" lifecycle --project "$ROOT"
python3 "$PYR" restore --project "$ROOT" --archive "$ARCHIVE" --actor operator --reason "Recover reviewed plan"
python3 "$PYR" validate --project "$ROOT"
```

If a transaction was interrupted, stop other processes and preview `storage recover --project "$ROOT"`. Confirm the operation, then use the same command with `--apply --expected "$GUARD"` from that fresh preview. Unpublished staging can be discarded. A prepared switch can finish from matching generations. Interrupted retirement before verification returns the original directory. Stop on any unexpected generation. Never delete a marker, invent a missing manifest or overwrite newer work. Storage recovery and `history --repair` address separate transactions.

If a package is damaged, preserve all copies. Restore the exact verified package from backup to its original trusted instance under exclusive operator control. A missing external proof must be recovered and verified first.

4.5 discovers ordinary archive directories only. Before downgrade, materialize **every** package-only ID. Confirm ordinary discovery, validate each directory and keep local private data out of Git. Test downgrade on a disposable copy.

```sh
python3 "$PYR" storage materialize --project "$ROOT" --archive "$ARCHIVE"
python3 "$PYR" lifecycle --project "$ROOT"
python3 "$PYR" validate --project "$ROOT/.pyramid/archives/$ARCHIVE"
```

For the fixed comparison protocol see [the 4.6 baseline](planning/4.6-baseline.md). Run `python3 tools/benchmark_46.py --output /path/to/new-report.json` from the source checkout with dev dependencies and the baseline Git object available. The runner uses temporary projects and synthetic checks. The optional real Docker test is separate.
