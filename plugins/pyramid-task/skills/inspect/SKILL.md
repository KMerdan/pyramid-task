---
name: inspect
description: Locate unfinished Pyramid intents across projects, inspect status, readiness, evidence gaps or task details, and analyze the global command usage audit for workflow overhead. Use for command counts, usage frequency and efficiency questions, and for explicit questions about project or worktree identity or whether a moved or copied project is still the same one; task evidence verification belongs to audit, causal intent history to history.
---

# Inspect a Pyramid Task Plan

For an explicit cross-project query, use `intents --json` without a project, then `intents show SELECTOR --json` for the chosen intent. Follow `../../references/intent-inventory.md`. Limit discovery to named roots. Report gaps and last-known values. Keep unrelated results out of model packets.

On a session restart, check `lifecycle --project ROOT --json` for last-known work in other checkouts. Keep the hints local. Use `inspect --project ROOT --continuation --json` to locate working and paused tasks. Add a node after `--continuation` for details. Follow `../../references/working-checkpoints.md` before relying on a local draft.

For acceptance and evidence together, start with `inspect --project ROOT --status NODE --json` for each affected primary node. Use `focus` for readiness, `evidence` for valid RUNs and `audited_runs` for matches from the producer’s passing audit. Recheck after relevant changes. Avoid duplicate readiness or harness queries for facts already shown. A valid observation never clears a failed check. Use `--full` for omissions or complete contracts. Omit NODE for overall progress. Recheck live prerequisites before delegating.

For prior evidence or notes on one node, use `inspect --knowledge NODE --project ROOT --json`. Check freshness and omissions using `../../references/corrective-planning.md`. Treat notes as leads only.

Only for a question about project or worktree identity, or continuity after a move or copy, use `inspect --project ROOT --identity --json` and skip the workflow below. It also exits 0 for a missing or unreadable root, so read `status`. Add `--prior FILE` only for an earlier observation that the user or a handoff names, and `--candidate ROOT` with it only for named locations. Without a prior observation, do not claim continuity. With one, read `relation`; treat `uncertain` as unverified and check the `review` locations with the user. Results are reference only and never transfer ownership or authorization. Do not search for candidates or save observations unasked.

For rule scope and evidence, use `inspect --project ROOT --rules NODE --json`. Omit NODE for the project ledger. Follow `../../references/project-rules.md`.

Only when connecting or debugging an external read-only consumer, such as a monitor, read `../../references/observation-snapshot.md`. Do not use the snapshot for agent work.

Start with the smallest runtime query. Execute the bundled CLI without preloading its Python implementation; resolve its path from this skill's directory and pass the explicit project root. Route cross-intent causality, path/commit provenance, and replay questions to `pyramid-task:history`. Load `../../references/demonstrable-increments.md` only for delivery or increment progress, `../../references/graph-contract.md` only for topology, `../../references/agent-contracts.md` only for one detailed node, `../../references/handoff-contract.md` only for paused work, `../../references/brownfield-assurance.md` only when assurance is present, and `../../references/lifecycle-contract.md` only for lifecycle questions.

For new capture templates or detailed proof contracts, query `inspect --harness <node> --json`. It returns scoped contracts, pre-run candidate templates, setup blockers and reusable runs without executing tools or writing state. Consult `../../references/development-harness.md` when interpreting or changing proof. Recorded verification in the Observer is historical; audit readiness checks the current declared inputs.

Add `--explain` to that harness query only when a run's validation needs explanation. It searches current-state results/audits, not all history, and aggregates validation counts/rejection reasons with bounded samples. Follow `--explain-page N` for 10 pair rows (`--full` for complete page text); compare `scan_sha256` and context across pages. A passing run check is not target acceptance. For readiness alone use `--audit-readiness <node> --readiness-summary --json`. Check complete counts and omissions; follow `details_query` for the full current result and compare context. Source/environment can change without a context change. Do not repeat execution to recover omitted detail or interpret truncation as a readiness failure. These opt-in flags require a runtime that provides them; keep the normal queries for older installations.

For repeated proof or broad-input cost, use `inspect --project <root> --proof-analysis <node> --json`. Add `--source-dependencies` only when source relationships inform scope review. Read `../../references/proof-analysis.md` for providers, bounds, fallback accuracy and limitations. Check uncertainty and current proof blockers; never use this projection to waive required inputs or inspections. Normal inspection does not launch the extractor.

## Inspect artifact footprint

For artifact size/retention questions, use `inspect --project <root> --footprint --json`.
It scans at most 10,000 entries and returns counts/bytes, declared classes, current
result/audit references and explicit unknowns. Use `--footprint-detail` only for
the first 100 paths, or `--footprint-limit <1-100000>` for an explicit larger/smaller
bounded scan. Check `scan.complete` and exclusions before interpreting totals.
The query does not read historical payloads, certify ownership or authorize
deletion. Unreferenced-in-current-state is not unused; failed/active/archived
evidence may still be needed. Normal queries do not run this scan.

## Analyze the usage audit

Route requests such as “analyze the Pyramid usage audit”, “which commands do we actually use?” or “check workflow overhead” here, not to `pyramid-task:audit`. For an ambiguous “audit” request, use the conversation context or ask whether the user means usage analysis or task evidence verification.

Skip the project workflow below; no `--project`, graph validation or canonical evidence reads are needed:

```bash
python3 ../../scripts/pyramid.py inspect --usage --json
# For a requested recent window:
python3 ../../scripts/pyramid.py inspect --usage --usage-days 30 --json
```

Check store status, recording dates, selected window and collection limitations first. An empty or unavailable store cannot establish that commands are unnecessary. Counts cover recorded CLI invocations on this machine, not skill invocation, internal API calls or earlier unrecorded work. `orchestrate` and `simplify` are unmeasured, not unused.

Compare invocation counts, failure/unfinished counts, stdout bytes and duration; use `--full` only when a mode/version/output-format breakdown is needed to explain a pattern. Separate measured findings from hypotheses and suggest the smallest follow-up measurement. Counts alone cannot prove duplicated work or missing workflow steps; rare recovery/safety commands can be essential. Historical counters for removed commands do not mean those commands remain available. Duration and output bytes are not model time or tokens.

Keep recommendations read-only: do not change the workflow, disable collection or remove commands from an analysis request.

For model requests, retries or which request produced an accepted result in one project, follow `../../references/model-activity.md` instead.

## Workflow

1. Locate `<project-root>/.pyramid/plan.json`.
2. Run validation before relying on derived state. Reuse an existing result for the same canonical context; a repeated status request alone does not require another validation:

```bash
python3 ../../scripts/pyramid.py validate --project <project-root> --json
```

3. Use the smallest query that answers the request:

```bash
python3 ../../scripts/pyramid.py inspect --project <project-root> --status GATE-205 --json
python3 ../../scripts/pyramid.py inspect --project <project-root> --summary --json
python3 ../../scripts/pyramid.py inspect --project <project-root> --ready --json
python3 ../../scripts/pyramid.py inspect --project <project-root> --parallel-ready --json
python3 ../../scripts/pyramid.py inspect --project <project-root> --blocked --json
python3 ../../scripts/pyramid.py inspect --project <project-root> --pending-audits --json
python3 ../../scripts/pyramid.py inspect --project <project-root> --audit-readiness GATE-205 --json
python3 ../../scripts/pyramid.py inspect --project <project-root> --paused --json
python3 ../../scripts/pyramid.py inspect --project <project-root> --node TASK-203 --json
python3 ../../scripts/pyramid.py inspect --project <project-root> --assurance-summary --json
python3 ../../scripts/pyramid.py inspect --project <project-root> --assurance --json
python3 ../../scripts/pyramid.py inspect --project <project-root> --assurance-detail --json
python3 ../../scripts/pyramid.py diff --project <project-root> --from-version <version> --json
python3 ../../scripts/pyramid.py lifecycle --project <project-root> --json
```

Use `--assurance-detail` only for individual assurance records and `diff --detail` only when compact changed-field summaries are insufficient. Use the returned task or audit mutation guard for scoped work; reserve the global context identity for topology, lifecycle, and full assurance mutations.

Use `--parallel-ready` when the question is which ready tasks can safely run together. Its groups are derived from the current wave, dependency, write/generated scope, asset, inspection-policy, and drift state; they are not stored graph versions. Route actual multi-agent execution through `pyramid-task:orchestrate`.

4. Treat `--harness <node> --explain` as a bounded current-state diagnostic, not failure clearance or acceptance. Follow its detail queries for grouped/omitted rows (`--explain-page N`, optionally `--full` for unabridged page text). A failed assessment may coexist with reusable RUNs; after a newer audit, historical failures require the original result/event. Explain derived facts with causes: unmet dependencies for `locked`, ownership for working tasks, handoff mode and deadline for paused tasks, failed checks, assurance blockers, stale evidence, open drift, and material findings.
5. For delivery progress, read the selected increment-ladder decision and inspect only its outcome and gate nodes. Report the last verified increment, the next gate and exact blockers, ahead-of-gate work, stale inherited proof, and remaining rungs. Do not invent a runtime increment status.
6. Distinguish `implemented` from `verified`, task readiness from assurance readiness, a wave from a demonstrable increment, and node completion from plan closure. Report labeled coverage counts, not an invented percentage.

## Boundaries

- Keep this interface read-only.
- Do not infer readiness from Markdown prose when the runtime supplies derived availability.
- Do not infer a runnable release from wave completion, batch completion, or implemented tasks.
- Do not load the entire graph when one node packet answers the request.
- Do not read every event file to explain recent changes; use the bounded diff query.
- Surface validation failures before summarizing status.
