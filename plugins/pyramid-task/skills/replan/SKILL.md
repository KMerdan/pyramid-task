---
name: replan
description: Revise a Pyramid Task V3 plan when evidence changes its path, topology, increment boundaries or proof contracts. Preserve valid work and history; use amend for eligible additive scope changes and expand for a deeper task subtree.
---

# Replan a Pyramid Task Path

Apply `../../references/corrective-planning.md`. Identify the counterexample, failed local alternative, affected requirements and stop condition. Request independent review and compare previewed invalidations before applying.

Use the intent’s Plan selection through `../../references/model-routing.md` for a routed replan candidate. Preserve the four confirmed choices. Only `models reselect` changes them, with the owner's approval.

For additive file/context discoveries inside an unchanged owned task, first read only `../../references/task-amendments.md` and use `amend` if eligible. Do not load the full planning references or regenerate the plan for that path.

With user approval, a replan may add a coverage gate or raise its minimum; follow `../../references/code-coverage.md` and review the invalidated audits in the preview. Keep a fixed gate's scope, source patterns, exclusions, command, format and `base` unchanged, and never lower or remove it. The repository rule carries no `base`. Any other policy change needs an approved new intent.

For a semantic or topology replan, read `../../references/graph-contract.md` and `../../references/plan-refinement.md`. Load `../../references/pathfinder-workflow.md` only for a changed path or load-bearing uncertainty; `../../references/demonstrable-increments.md` for changed increment/composition boundaries; `../../references/agent-contracts.md` for changed packet/result details; `../../references/brownfield-assurance.md` in brownfield mode; and `../../references/lifecycle-contract.md` when the plan is inactive. Reuse current references already in context.

Use `pyramid-task:expand` instead when a single executable task keeps the same purpose, contract, selected path, and external relations and only needs a deeper approved subtree.

Read `../../references/development-harness.md` when changing proof or adopting it in a legacy plan. Reuse sufficient procedures and add only capability required by the changed outcome. Never downgrade schema 2 or 3 once adopted; adding an approved gate moves the plan to schema 3. Explain invalidated shared proof and dependent claims, not only changed task text; regenerate the guide through guarded replan.

For costly broad proof, query `inspect --proof-analysis <node>` first. Review command scope and required dependencies together; add source extraction only when it informs that decision. Read `../../references/proof-analysis.md` for uncertainty and provider limits. Batch established contract changes into one candidate when appropriate, preview their invalidations, and establish fresh affected proof. A narrower file layout alone does not justify narrower verification inputs.

## Workflow

1. Capture the triggering evidence or audit result.
2. Confirm the plan lifecycle is active. Restore an archived plan or reopen affected completed work before replanning.
3. Start with affected node packets and bounded `diff` output. Inspect their dependency/proof consumers, relevant baseline and completed evidence; load the full canonical plan only to assemble the complete candidate. Do not reload unrelated source, logs or history. Capture current composite context before preview/apply.
4. Preserve nodes, historical increment passes, and evidence that remain valid. Mark replaced paths `superseded`; never erase history or present a historical pass as current regression evidence.
5. Re-run backward and forward path checks across the affected region. Start at the earliest invalid rung, preserve earlier verified rungs, and revise later acceptance and inherited proofs when a load-bearing assumption changes.
6. Write a complete candidate plan JSON. Confirm that changed increment outcomes remain actor-visible and form a justified cumulative ladder, each has its own gate, each later gate depends on the previous verified increment outcome and inherits earlier proofs, and any distinct final gate covers every direct intent branch. Run the evidence-based refinement pass, write a `pyramid-plan-review-v1` artifact, and preserve valid completed work, evidence, assurance, and history. Use `pyramid-task:simplify` when reduction or fact-checking is the primary trigger.
   Copy the current candidate and edit only affected stable IDs/fields. Preserve untouched wording/contracts; a full saved snapshot does not require broad redrafting. Keep actual start dependencies separate from audit/release ordering and keep each changed gate a complete promised public journey.
7. Preview the diff:

```bash
python3 ../../scripts/pyramid.py replan --project <project-root> --plan <candidate-plan.json> --actor <actor> --reason <reason> --preview --json
```

   For a lasting decision or a preview that returns `rules`, follow `../../references/project-rules.md`. Show the owner every rule change with `needs_approval` before applying.
8. Report the material delta, invalidations and next action; reference the review artifact instead of repeating it. Obtain direction before a material intent change or scope expansion. Stop refinement once coverage, evidence and safety are adequate; another pass needs a concrete unresolved finding.
9. Apply the approved revision. Brownfield replan stales affected inspections and assurance; run `pyramid-task:impact` to map new and changed tasks before their audits:

```bash
python3 ../../scripts/pyramid.py replan --project <project-root> --plan <candidate-plan.json> --actor <actor> --reason <reason> --apply --expected-version <graph-version> --expected-context <context-id> --json
```

Use `--allow-intent-change` in preview and apply only with explicit user approval for a changed identity, outcome, success evidence, constraint or non-goal. Cite the approval in `--reason`. Preserve the four model selections.

## Boundaries

- Do not rewrite the plan through `update`.
- Do not invalidate verified work without citing the evidence or contract change that invalidates it.
- Do not weaken a failed increment gate or discard its historical evidence merely to preserve a schedule.
- Do not delete rejected or superseded alternatives needed to explain plan history.
- Do not treat lower node count as evidence of a better replan.
- Always preview before applying a material replan.
