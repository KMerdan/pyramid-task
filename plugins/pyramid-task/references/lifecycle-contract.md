# Lifecycle Contract

The plan lifecycle is independent from each node's execution, verification, health, and availability. Runtime state in `.pyramid/state.json` is authoritative; generated Markdown and HTML are projections.

## Plan states

- `active`: work, audit, approved expansion, and replan mutations are allowed.
- `completed`: the intent and every primary claim are verified, all health is clear, no claim is active, and a final report exists. Ordinary mutations are frozen; reopening verified executable work reactivates the plan.
- `archived`: canonical plan, state, events, evidence, and reports are frozen in a restorable archive. Inspect and visualize the archive directly, or restore it before mutation.

## Repair lifecycle

A fully diagnosed evidence gap on implemented work retains the implementation with pending verification. Follow [corrective planning](corrective-planning.md) to resolve it. An executable product failure or unclassified audit failure changes execution to `needs-rework`, verification to `failed`, and health to `at-risk`. `take` may claim `needs-rework` nodes and prioritizes them in the ready frontier. Implementation moves the node back to `implemented` with verification `pending`; only a passing audit restores `passed`.

Manual `reopen` applies the same repair state to a primary executable node. It invalidates stale dependent proof through hierarchy, dependency, integration, validation, and joint-gate relations. Downstream implementation is preserved, but its verification becomes pending or unverified and health becomes at-risk until the affected path is audited again. Brownfield reopening also stales affected inspections and assurance; reopening a completed plan keeps the prior report and dossier as historical artifacts but clears them as the current completion references.

Use local repair when the claim and graph contract remain valid. Use approved `expand` when the contract remains valid but the work needs a deeper internal subtree. Use `replan` when evidence invalidates topology, a contract, an assumption, or the selected path.

## Session continuity

A temporary interruption uses task-level `pause`, not plan archive or claim release. A paused task retains a canonical handoff pointer and counts as active work, while independent tasks remain available. `resume` validates that handoff against current graph, assurance, and worktree state before returning the node to `working`. See `handoff-contract.md` for ownership modes, required evidence, stale-handoff handling, and takeover rules.

## Private project summary

After a committed change the runtime saves a per-user summary of that project: its path and checkout identity, intent, graph version, last activity, history references and unfinished tasks with their owner and handoff references. The summary lives in `${XDG_STATE_HOME:-~/.local/state}/pyramid-task/inventory-v1`, or in the absolute directory named by `PYRAMID_INVENTORY_DIR`. It holds titles and actor names but no checkpoint text, evidence contents or commands. No query command reads it yet.

The summary is reference only and describes the last known state. It never authorizes a claim, takeover, deletion or acceptance and never overrides canonical state. `Pyramid: inventory coverage degraded` on stderr means the project commit succeeded and the summary may be incomplete. Do not repeat the command or edit the summary. A later successful change reconciles it once the storage problem is resolved.

## Completion lifecycle

The final intent audit establishes that the intended state is verified. `close` formalizes completion and is allowed only when:

- the intent verification is `passed`;
- every primary node verification is `passed`;
- every primary node health is `clear`;
- no active ownership or lease remains.
- for brownfield mode, the baseline and assurance have no final blockers: impact and inspections are sufficient, drift and material findings are dispositioned, controls are ready or justified, and any legacy bridge is sufficient.

Closure writes immutable, versioned `pyramid-final-report-v1` JSON and Markdown reports under `.pyramid/reports/`, records `plan.completed`, appends a `pyramid-intent-chronicle-v1`, and changes lifecycle to `completed`. Brownfield closure also writes `pyramid-change-dossier-v1` JSON and Markdown under `.pyramid/dossiers/`, advances the baseline revision, and marks assurance passed. The dossier reconciles predicted impact with actual changes and records inspections, findings, audits, controls, residual risk, and the baseline transition. The chronicle connects that evidence to the intent's starting point, demonstrated path, code declarations, and replay limitations.

## Archive lifecycle

Archive refuses active claims. It records `plan.archived`, changes the current lifecycle to `archived`, compiles a final snapshot, and copies canonical state plus projections into:

```text
.pyramid/archives/<archive-id>/
├── manifest.json
├── .pyramid/
│   ├── plan.json
│   ├── state.json
│   ├── project.json
│   ├── baseline.json
│   ├── assurance.json
│   ├── events/
│   ├── handoffs/
│   ├── reports/
│   ├── dossiers/
│   ├── history/
│   ├── graph.json
│   └── ready.json
└── docs/tasks/
```

The manifest records plan and graph identity, previous lifecycle state, archive reason, actor, timestamps, plan/state hashes, and the applicable chronicle. An archived root remains readable by `inspect`, `history`, `lifecycle`, and `visualize`.

## Reset and restore

`reset` validates the candidate before mutation, requires a new plan ID that has never identified another recorded intent, refuses active claims, creates or verifies an archive snapshot, then starts the candidate at graph version 1. The new `plan.created` event points to the previous archive and its intent-start record points to the prior chronicle. It never mixes event histories between plans. Brownfield reset carries the current baseline and prior dossiers, but starts a fresh assurance bundle for the new intent.

For a distinct intent, `new-intent` is the preferred front door. Its preview chooses `create`, `archive → reset`, `reset`, or a blocked route from the actual project format and lifecycle. Existing projects require the exact transition hash and approval provenance. The new `plan.created` event records that parent approval. See `new-intent-contract.md`.

`restore` resolves an archive ID or archived plan ID, rejects unsupported legacy sources before touching the current plan, validates the snapshot, archives the current plan when present, installs the selected plan and its per-plan evidence, preserves the newer project-wide intent ledger, clears ownership, leases, and active pause pointers, records `plan.restored`, and regenerates projections. Historical handoff files remain preserved as evidence. It restores the lifecycle that existed before archiving: active plans resume active, and completed plans remain completed until reopened.

## Clean

`clean` removes only `.pyramid/graph.json`, `.pyramid/ready.json`, `.pyramid/pyramid.html`, and generated `docs/tasks/`, then recompiles them. It hashes plan, state, project manifest, baseline, assurance, events, handoffs, reports, and dossiers before and after and fails if canonical data changed. It does not run against an archived current plan.

## Events

Lifecycle mutations use immutable events:

- `task.reopened`;
- `task.paused` with handoff identity, mode, deadline, and content hash;
- `task.resumed` with lease, takeover, and accepted-staleness provenance;
- `task.expanded` with proposal hash and approval provenance;
- `plan.completed`;
- `plan.archived`;
- `plan.restored`;
- `plan.created` with reset provenance.
- `plan.created` with new-intent transition approval when reset was composed by `new-intent`;
- `assurance.baseline-assessed` and `assurance.impact-updated`.

All mutations require an actor. Evidence, reasons, invalidated nodes, report paths, archive IDs, and reset/restore provenance live in event payloads.
