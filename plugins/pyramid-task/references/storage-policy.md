# Storage policy

Use the command line from `scripts/pyramid.py` with a project root. Keep the active V3 workspace, previous rollback point, unfinished archives, global history, pending receipts and current proofs online. Never truncate live events or edit generated views. A long single intent may have no cold candidates.

1. Run `storage status --project ROOT` for bounded file counts and sizes. Use `--prior-event-bytes N` to compare event growth. Treat truncation, unconfirmed ownership and missing evidence as blockers.
2. Run `storage plan --project ROOT` for a full eligibility review. Ordinary task commands do no packing. A successful outer switch can mark local review. Recompute the plan before maintenance even if a hint is absent. Preserve Git tracking. Never silently untrack data.
3. Use `storage maintain --project ROOT` to preview. Only an explicitly enabled coordinator window may use `--idle --apply`. Defer to foreground work, model checks, readers and recovery. Process at most one archive. For an explicit export use `storage pack --project ROOT --archive ID`. The original remains.
4. Use `storage verify --project ROOT --archive ID` to stream every member or `storage read --project ROOT --archive ID --member manifest.json` to retrieve one verified member as base64. Use `--output NEW_FILE` outside the project for large members.
5. Treat `storage offload` as a separate operator decision. Require verified backup, protected exclusive access, an exact current preview and explicit approval. An offline copy needs its own retention plan. Never use a claim file for this operation. See the operator guide in the repository.
6. Restore the Pyramid plan through the usual guarded `restore`. Check source code, external evidence and service state separately. Before using a 4.5 client, materialize every package-only snapshot with `storage materialize --project ROOT --archive ID` and verify ordinary archive discovery.
7. If a switch is interrupted, run `storage recover --project ROOT`. Exclude other readers and writers, confirm the operation and use `--apply --expected GUARD` only for that reviewed transaction. Stop on unrecognized data or newer work. Keep both generations. Do not guess from a lock file or timeout.

Use [resource declarations](resource-claims.md) for host-owned resources. Keep service management out of the storage runtime.
