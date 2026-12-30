---
name: lifecycle
description: Manage the full lifecycle of a Pyramid Task V3 plan. Use for local inventory relinking, dismissal and recovery, or when the agent must reopen failed or stale work, reactivate a completed intent, close a fully assured graph with a change dossier, freeze it, safely reset while carrying the baseline, clean projections, inspect archives, or restore a plan without losing history.
---

# Manage a Pyramid Task Lifecycle

For a requested local inventory decision, follow `../../references/intent-inventory.md`. Preview the exact selector and review the evidence. Keep that decision separate from lifecycle authorization.

Use `storage status` and `storage plan` to explain growth. Preserve current and rollback directories. Follow `../../references/storage-policy.md` before maintenance or recovery. Never infer permission to retire a directory from a successful export.

Read `../../references/lifecycle-contract.md`. Load `../../references/history-contract.md` when closing, archiving, resetting, restoring, or explaining preservation; load `../../references/graph-contract.md` only to explain structural closure blockers, `../../references/agent-contracts.md` only for active claim repair, and `../../references/brownfield-assurance.md` only in brownfield mode.

For harness-enabled plans, consult `../../references/development-harness.md` at adoption, closure or restore. Proof blobs follow the report archive; restored historical passes do not prove the current code. Recheck audit/closure readiness before advancing. Installing a runtime update does not migrate live plans.

## Start with status

```bash
python3 ../../scripts/pyramid.py lifecycle --project <project-root> --json
```

Use its lifecycle status, closure blockers, active claims, graph version, and archive IDs. Never infer closure merely from an empty ready frontier.

## Repair work

Keep diagnosed proof gaps pending and follow `../../references/corrective-planning.md`. Use `needs-rework` for executable product failures. Reopen a passed or completed claim when newer evidence makes it stale:

```bash
python3 ../../scripts/pyramid.py reopen --project <project-root> --node TASK-203 --actor <actor> --reason <reason> --evidence <evidence.json> --expected-version <graph-version> --expected-context <context-id> --json
```

Omit `--evidence` only when no structured file exists. Reopening a completed plan reactivates it. Use `take`, `update`, and `audit` to repair and reverify the invalidated path; use `replan` when the topology or selected mechanism is wrong.

## Complete and freeze

Close only after the intent audit passes and `closure_ready` is true. For probe plans, run [close-verify](../../references/execution-probes.md#recheck-a-completion) and resolve stale evidence before closing.

```bash
python3 ../../scripts/pyramid.py close --project <project-root> --actor <actor> --expected-version <graph-version> --expected-context <context-id> --json
```

Closing writes a versioned JSON and Markdown final report, appends an immutable intent chronicle, and blocks ordinary execution mutations. In brownfield mode it also writes a change dossier and advances the baseline revision. Report the returned chronicle ID and its replay limitations. Archive a completed or intentionally inactive plan only after resolving every working or paused claim:

```bash
python3 ../../scripts/pyramid.py archive --project <project-root> --actor <actor> --reason <reason> --expected-version <graph-version> --expected-context <context-id> --json
```

## Reset, clean, and restore

Reset requires a fully validated candidate plan with a new `plan_id`. It archives the current plan before replacement; brownfield mode carries the current baseline and prior dossiers into a fresh assurance cycle:

```bash
python3 ../../scripts/pyramid.py reset --project <project-root> --plan <new-plan.json> --actor <actor> --reason <reason> --expected-version <graph-version> --expected-context <context-id> --json
```

When the user is starting a distinct intent, prefer `pyramid-task:new-intent`. Its preview chooses create, archive/reset, or reset from the actual V3 lifecycle and binds user approval to the complete transition.

Clean only generated graph, ready, Markdown, and browser artifacts, then regenerate them. It preserves plan, state, reports, and events byte-for-byte:

```bash
python3 ../../scripts/pyramid.py clean --project <project-root> --json
```

Reset and restore keep project-wide rules. Follow `../../references/project-rules.md` when they report rules or refuse a diverged history.

Restore by archive ID or archived plan ID. The runtime first archives any current plan:

```bash
python3 ../../scripts/pyramid.py restore --project <project-root> --archive <archive-or-plan-id> --actor <actor> --reason <reason> --expected-version <graph-version> --expected-context <context-id> --json
```

## Boundaries

- Never use `create --force`, delete `.pyramid`, or hand-edit lifecycle state to restart.
- Reject unsupported legacy current plans and archive sources before changes; do not fabricate a V3 manifest.
- Never archive, reset, or restore over active claims. Resume a paused task and finish or release it first; do not discard its handoff.
- Treat final reports and archive manifests as evidence artifacts, not mutable working notes.
- Treat intent chronicles as append-only. After a later clean implementation commit, route commit provenance through `pyramid-task:history`; do not rewrite the closure record.
- Preserve the original success criterion after failure. Repair locally or replan from evidence.
- Use both `--expected-version` and `--expected-context` from the lifecycle query on every mutation.
