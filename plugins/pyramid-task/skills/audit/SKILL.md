---
name: audit
description: Verify a Pyramid Task V3 task, composition or increment gate, outcome, or intent against current proof and applicable assurance. Use for acceptance decisions; route command usage and workflow cost analysis to inspect.
---

# Audit a Pyramid Task

Check the minimum context budget for large reviews. Resolve blocked checks through `../../references/dispatch-recovery.md`. Reject draft-only work.

Require complete current evidence for independent Check. Keep changes-only reviews advisory. Follow `../../references/review-efficiency.md` for large inputs and repeated findings.

Hold managed evidence and environments through independent verification. Preserve failed reproductions. After acceptance, return the handoff for coordinator review using `../../references/resource-claims.md`. A verdict grants no cleanup authority.

Use the ready candidate in `stage_checks` for a routed implementation. First read every other result that its `reason` names. For another target or new observations, dispatch operation `audit` through `../../references/model-routing.md`. Check receives the implementation results and current blockers. Add independent observations, cite failed checks for rework, and submit the returned verdict unchanged.

Route command usage audits to `pyramid-task:inspect`; they do not verify task evidence or change graph state.

Read `../../references/agent-contracts.md` for audit-result rules. Load `../../references/demonstrable-increments.md` for an increment outcome or gate, `../../references/graph-contract.md` only for composition or parent claims, `../../references/brownfield-assurance.md` only when the packet has assurance context, and `../../references/lifecycle-contract.md` only when auditing closure or inactive work.

When both views are needed at the same point, use `inspect --audit-readiness <target> --with-harness --json`. Read both `readiness` and `harness`. Refresh after any change.

For a schema-2 or schema-3 plan, read `../../references/development-harness.md` and use `inspect --harness <target>` for fresh capture templates. View required captures and evaluate the visual claim; a screenshot filename is not review. Missing capability blocks acceptance. Reuse observations across parent/task/inspection claims without conflating their distinct obligations. Record failure through ordinary failed checks even when passing proofs are unavailable.

When the plan has a coverage gate or the project has `.pyramid-coverage.json`, read `../../references/code-coverage.md`. A plan that does not meet the repository rule cannot pass any audit or close. Under a hard gate, a joint audit, the final intent audit and closure also need current passing evidence: finish changes and evidence artifacts, run `coverage --collect`, then fetch readiness and guards again. Keep audit JSON and other scratch files outside the project. A supplied percentage, an earlier verdict or an approval is not a measurement. Record failed audits normally and keep blocked work open.

For a declared `verification.probe`, follow `../../references/execution-probes.md`. Review the approved run and assertions independently. Bind each endorsement to its current proof ID.

For `project_rules`, follow `../../references/project-rules.md`. Confirm the rule revision, probe targets, counterexample and evidence on the integrated candidate. Separate a failed assertion from a proof gap. Identify any owner exception and its expiry in the review.

## Workflow

1. Use `inspect --status <target> --json` for readiness under `focus` and proof options under `evidence`, or `--audit-readiness <target>` for readiness alone. Use `--full` for omissions, routing or full acceptance criteria. Check each RUN against the required scope and independence. Use `audited_runs` to identify matches from the producer’s passing audit. Read blockers, refresh IDs and `audit_guard` from readiness. Determine whether the target is an implementation, internal joint gate, demonstrable-increment gate, outcome, or intent; load related nodes only when that claim requires them.
2. In brownfield mode, inspect the records required by this target's packet and readiness blockers. Compare predicted scope with the worker's actual changed files and assets. Load broad controls and complete assurance coverage when the target requires them, including final intent acceptance.
3. Establish every required check, reusing qualifying observations before starting another execution. After a relevant failure, inspect the original failed check and its disposition evidence in the existing result/finding/handoff. Re-observe affected checks when repair or changed conditions require it; do not accept an unexplained failure from an old RUN or `ready: true`. V3 readiness does not enforce this historical disposition. For an increment gate, establish constructability, entry, the promised meaningful scenario, inherited prior scenarios against the current candidate, applicable safety and recovery, and reproduction details. Seek disconfirming evidence for load-bearing claims, composition edges, compatibility, recovery, and operational behavior. Give additional review a concrete finding, edit, environment, coverage or risk/gate trigger; stop when coverage is sufficient and blockers are resolved, not after a fixed round count.
4. Create an `audit-result-v1` JSON file with per-check results and evidence references. For brownfield pass, add an `assurance` assertion naming every reviewed impact, inspection, and finding ID, a complete scope review, and limitations.
5. Submit the result:

```bash
python3 ../../scripts/pyramid.py audit --project <project-root> --node GATE-205 --actor <actor> --result pass --evidence <audit-result.json> --expected-guard <audit-guard> --json
python3 ../../scripts/pyramid.py audit --project <project-root> --node GATE-205 --actor <actor> --result fail --evidence <audit-result.json> --expected-guard <audit-guard> --json
```

6. Diagnose each failed check using `../../references/corrective-planning.md`. Keep proof gaps pending on implemented work. Resolve each failed ID explicitly with new evidence. Route product defects to repair. Refresh stale dependencies and inspections.
7. Verify a parent only after required children, its joint gate, and applicable assurance coverage pass.
8. After the final intent passes, inspect lifecycle. Confirm every material implementation file is represented by task results before closure; missing bindings must remain a visible chronicle limitation. Brownfield closure also requires complete controls and writes a change dossier plus the next baseline revision.

## Boundaries

- Never pass an audit from task status alone.
- Never pass an increment from a historical gate, successful process start, or attractive demo alone when the current contract promises more.
- Never use missing evidence as positive evidence.
- Prefer an independent auditor for critical joint and intent gates.
- A failed audit must remain visible in state and history until repaired or superseded.
- Never treat an audit assertion as evidence by itself; its IDs must resolve to sufficient canonical records.
- Keep observed result, evidence and limitations separate. Simulated transport, source hashes, process starts and screenshot files are not real external execution or visual review. A blocked check blocks that claim, not all independent authorized work.
- Reuse an unchanged policy review when its relevant inputs remain current. A new turn or lease is not by itself new human authority; escalate only material ambiguity, new authority, irreversible/high-impact effects or unresolved consequential risk.
- Refresh the reported inspection set and stale proof producers before retrying. Changing a refresh policy or adding a downstream regression gate does not clear current blockers or replace required dependencies.
