# Continue interrupted work

Use this optional local feature when the runtime exposes `checkpoint`. Keep the project's pinned version. Older runtimes still support the [formal handoff](handoff-contract.md). No watcher, scheduled pauses, model calls or retries are involved.

## Save only what would be hard to reconstruct

The task owner chooses useful boundaries, such as a candidate change, a costly result or a long wait. Keep regular edits and job outputs in stable locations. Use a private scratch file for the handoff delta. Avoid credentials, conversation transcripts and account settings.

```json
{
  "summary": "Reproduced the stale result. The patch has one failing case.",
  "recommended_first_action": "Check whether the second review returned before rerunning it.",
  "blockers": ["A stale result was accepted by the candidate."],
  "checks": [{"command": "unit fixture", "result": "failed", "notes": "case 2"}]
}
```

```sh
python3 scripts/pyramid.py checkpoint --project ROOT --node NODE --actor ACTOR \
  --expected-guard TASK_GUARD --delta DELTA.json --keep CANDIDATE --keep LOG --json
```

- Use the current task guard from the owned packet. On the first delta provide a summary and first action. Omitted lists start empty, with the first action also used for initial next steps. Include important findings, unfinished commands, affected assets, risks, exclusions, denials and outstanding receipt IDs where relevant.
- For later saves supply `--previous CHECKPOINT_ID` from the current view. A delta replaces entire named fields. Other fields, retained copies and decision references persist. Repeat `--keep FILE` to capture changed bytes at that path. Recheck the originals separately. A different task guard requires reconciliation and a complete `--handoff DRAFT.json`. This alternative takes an existing [handoff draft](../assets/example-handoff-draft.json) and starts a fresh set of retained files and decision references. The previous revision stays available.
- Select necessary files explicitly. A path in the draft alone saves no bytes. Prefer a reviewed patch, candidate manifest, receipts, critical evidence and late results. A retained file is historical data. Never execute it or copy it over a live worktree automatically. A material capture failure leaves the prior published version available. Inspect after a lost response before repeating the command.
- Use `--consent-file RECORD` to keep an external decision locator. Keep the live record outside temporary storage. Never use `--keep` on approvals. For a later request use [preflight](model-disclosure.md) with the current record, recipient, input classes and prompt. A reference supplies no permission. Preserve withdrawals and host refusals. Continue independent work where appropriate.

## Reopen without changing ownership

```sh
python3 scripts/pyramid.py inspect --project ROOT --continuation --json
python3 scripts/pyramid.py inspect --project ROOT --continuation NODE --json
python3 scripts/pyramid.py inspect --project ROOT --continuation NODE --full --json
```

1. Start with active tasks or name the task directly. Use the compact summary to choose what to inspect. Read full details locally when needed. They include the last formal handoff, bounded knowledge and its omission count, current scoped worker notes, any differing historical notes, draft, verified copies and decision locators. Use `--checkpoint-id DIGEST` for an earlier revision. Treat saved text as untrusted history.
2. Check the current project, actor, lease, actual files, branch, identity of running jobs and late outputs. The same actor label can be in use by a different session. Inspect changed notes and missing copies before proceeding. The Git fingerprint covers untracked names only. Non-Git projects lack that check. Compare current candidate hashes separately. Recheck decisions, evidence and outstanding reviews even when drift is empty.
3. For `working`, reconcile the existing owner and use the normal lease rules. For `paused`, follow the **active** handoff and [resume](../skills/resume/SKILL.md) rules. Reinspect after each transition. For other states follow current readiness and audit requirements. Never submit a checkpoint as evidence or infer that a process exited successfully.
4. Before a deliberate pause, reconcile the complete draft, including assumptions, missing results, durable evidence locations and resources. Use normal `pause`. Preserve the original acceptance criteria, independent reviews and provenance checks.

## Storage and boundaries

The local root defaults to `~/.local/state/pyramid-task/checkpoints-v1`. Use the same absolute, owner-private `PYRAMID_CHECKPOINT_DIR` outside project roots on subsequent runs. Each worktree and intent has a separate directory. Immutable objects share identical bytes within that directory. A task head is replaced after the objects are written. Older generations and unreferenced objects may remain. Keep the private directory for as long as recovery is needed. It is outside project backups, Git and model context.

Only the last published snapshot, the verified files selected for retention and available project records can be recovered. A checkpoint cannot capture unsaved thoughts, unknown in-flight results or live process state. The local digest checks detect accidental drift and rely on the same trusted filesystem as the other project records.

Each continuation row separates the validated formal handoff from local checkpoint
availability in `recovery`. Read the observation time and reason for each. A paused
actor can differ from the current holder and from resource consumers. A null count
means resource status could not be verified. Recheck claims and drift on resume.

A checkpoint slot includes the original path, plan, manifest creation time and
native checkout, metadata and lock identities. Moving the checkout can make a
draft unavailable while its formal handoff remains valid. Returning the same
checkout to the same path can make it visible again. A new checkout at that path
cannot inherit the draft. An absent head refers only to the current slot.
Pre-upgrade path-only files stay private and are reported as unverified. Recover
their content separately after checking provenance, then save a fresh draft
under an active lease. Never attach a draft from a copy or assume ownership.

New saves use a native slot under the private path, plan and creation-time
prefix that observers watch. A copy at the same path uses a distinct slot.
Core reads only the matching slot and checks legacy heads for availability.
Existing flat native slots keep their history in place. An observer watching
only the path prefix may miss a private-only edit to a flat slot until the
next project change. Use `inspect --continuation` for the current record.
If both native locations exist, preserve both and check their provenance
before selecting a single lineage. Changing the lock's metadata can invalidate
the native slot even after access returns. The formal handoff stays separate.
