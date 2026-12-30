---
name: resume
description: Continue a Pyramid Task V3 project after an interruption or session restart. Locate working drafts and paused handoffs, check current ownership and evidence, and resume only paused tasks.
---

# Resume a Pyramid Task

For “continue previous work”, use `inspect --project ROOT --continuation --json` and then `--continuation NODE`. Follow `../../references/working-checkpoints.md` for saved drafts or interrupted work. Reconcile owner, lease, current files, decisions and late results. Choose the next action from current facts. For a working task stop this pause workflow here. Never take over or replay a request from a saved hint.

Use the pinned entry from the handoff when available. Check the interruption and previous outcome before resuming through `../../references/dispatch-recovery.md`.

For routed work, check the previous decision reference, current account and data scope with `../../references/model-disclosure.md`. Reuse applicable authorization. Preserve denials and never replay rejected requests.

When the resumed packet includes `model_route`, dispatch through `../../references/model-routing.md`. The stage context carries the recorded handoff and any accepted stale drift. Supply fresh observations from the resumed worktree.

Read `../../references/handoff-contract.md`. Load `../../references/agent-contracts.md` only for ownership edge cases, `../../references/brownfield-assurance.md` only when drift includes assurance, and `../../references/lifecycle-contract.md` only if the plan is inactive.

If the packet has `harness`, follow `../../references/development-harness.md` for collection/reuse. Re-establish candidate and fixture/process identity from the handoff, then query `inspect --harness <node>` before new checks. Do not assume a browser/server session or screenshot remains current after a pause.

Recheck `project_rules` in the resumed packet against changed files and active exceptions. Follow `../../references/project-rules.md` for any new or unresolved obligation.

## Workflow

1. Inspect the compact paused frontier when the task is not explicit. Reuse its graph version and context ID for the resume guard:

```bash
python3 ../../scripts/pyramid.py inspect --project <project-root> --paused --json
python3 ../../scripts/pyramid.py lifecycle --project <project-root> --json
```

2. Resume the selected node. The runtime finds the active handoff from canonical state, validates plan/task identity, checks the graph, baseline, assurance, and source-worktree fingerprints, acquires a new lease, and emits `task.resumed`.

```bash
python3 ../../scripts/pyramid.py resume \
  --project <project-root> --node TASK-203 --actor <actor> \
  --lease-minutes 120 \
  --expected-version <graph-version> --expected-context <context-id> --json
```

3. Read the returned handoff-enriched task packet before changing files. Start with `recommended_first_action`, then reconcile changed files, checks, decisions, blockers, risks, and required context.
4. If the runtime returns `stale-handoff`, inspect the reported differences. Do not continue merely because the original work looked safe. Reconcile the changed graph, assurance, or worktree first. Only after reviewing them may the user or authorized agent explicitly choose `--accept-stale`.
5. A different actor may resume `handoff` mode immediately. A `hold` belongs to the pausing actor until its deadline; another actor must wait for expiry and use `--takeover`.
6. If the task is both paused and blocked, inspect the blocker and use `--for-recovery` with the same resume command and current guards to acquire ownership for recovery. This keeps health `blocked`, the blocker, and verification unchanged; it does not bypass dependencies, handoff integrity, hold ownership, or stale-context review. After investigating or repairing the blocker, use `pyramid-task:update` with evidence and a reason: choose `at-risk` if qualification remains, `clear` only if the blocker is resolved, or keep `blocked` if it persists. Never clear a blocker merely to make resume succeed.

## Boundaries

- Never reconstruct continuation context from chat memory when a canonical handoff exists.
- Never edit the immutable handoff record to make it appear current.
- Do not use `take` on a paused node; resume is the only transition that consumes its active handoff.
- Resume returns the task to `working`; record completion, blockers, or release later through `pyramid-task:update`.
- Pass the resumed guard as fresh invocation data; do not rebake it into reviewed executable source. A resumed lease does not renew host authorization or make old proof/helper output current. Use the two-identity recipe in `../../references/agent-contracts.md` when integrating a custom caller.
