# Corrective planning and diagnosis

When the same criterion produces new blockers in two successive rounds, [group and reproduce the cases](review-efficiency.md#after-repeated-findings) before another broad review. The task-wide triage signal prompts this check. It cannot identify a common cause or authorize a pass.

Hold the original intent and limits fixed. Use this policy when an observation calls the remaining path into question. Stop at verified completion.

## Route the evidence

| Finding | Action |
| --- | --- |
| An algorithm, query, implementation detail or internal reuse choice can satisfy the current contract | Let the executor iterate inside the claimed scope. Rerun affected checks. |
| An observed product defect | Report `implementation_defect`, preserve diagnostic evidence and return the implementation for repair. |
| A required reference or observation is missing | Report `proof_gap` on the affected check. Retain the implementation and refresh the absent or stale evidence. |
| A worker stopped | Inspect ownership, lease, handoff, context and changed files. Resume paused work or reclaim an expired lease through the normal command. Use `interruption` only for an unresolved audit obligation on already implemented work. |
| A prerequisite is unavailable | Identify the exact prerequisite, source and testable condition to resume. Use `external_prerequisite` where applicable. |
| Contracts or assumptions prevent an authorized outcome | Specify a counterexample and trace it to the requirement and affected consumers. Consider `planning_defect` or `proposition_defect`. Escalate an unresolved conflict with owner constraints as `axiom_conflict`. |

### Executor authority

Reuse verified knowledge, refactor internals and improve checks within the task's existing permissions. Preserve public behavior, writes, dependencies, scope, proof requirements and other workers' valid evidence. Record discoveries and cite counterexamples. Never reassign work, edit the graph, relax acceptance or assert new owner authority. Use amend for eligible additive changes and expand for approved decomposition.

### Check and follow-up

Use `audit --result fail` for observed failure of an obligation. Never invent an execution or a failed model verdict. For an unrun prerequisite, identify evidence of the blocked obligation and name the unrun procedure. A failed check can carry the following fields in an `audit-result-v1` envelope.

```json
{
  "id": "input-binding",
  "result": "failed",
  "evidence": ["review/manifest-with-missing-binding.json"],
  "criterion": "AC-101-01",
  "failure_class": "proof_gap",
  "source": "independent manifest review",
  "missing_facts": ["Reference joining the receipt to both input digests"],
  "resume_when": "Verify the reference and equal digests on the current candidate"
}
```

Use a real criterion on this node. Include a nonempty source, a concrete resume condition and a list of missing facts. A proof gap requires at least one fact. Diagnose every failed check when requesting evidence-only recovery. A failed implementation check or unclassified failure retains the repair route for executable work.

For a fully classified unresolved non-product issue on an unowned implementation, expect `audit.pending`, execution `implemented`, verification `pending` and health `at-risk`. Refresh affected inspections. Preserve the original implementation and history. Keep dependent claims unverified. Do not take the node again to submit proof. Retrieve exact failed IDs with `inspect --knowledge NODE` or the original audit event if items were omitted.

After gathering evidence, request a fresh independent Check. For a routed plan, explicitly run the selected audit operation with new observations. Automatic checking waits for a diagnosed unresolved obligation. Supply every unresolved failed ID explicitly and cite new resolution evidence for each passing check. A prior RUN alone cannot fill the gap. Preserve all applicable proof, prerequisite, visual and assurance checks. An evidence reference requires independent verification of its meaning. The runtime checks structure, references and bound artifacts where applicable. It cannot authenticate a human assertion or judge semantic sufficiency.

## Correct the path

1. Identify the protected requirement, current contract, concrete conflict and smallest affected frontier. Explain why a capable executor with current knowledge cannot meet all obligations locally. A retry count, interruption or smaller alternative graph alone does not establish a conflict.
2. Use ordinary Plan and independent Check. Review the candidate against the authorized intent and current plan. Preserve unaffected work and all proof obligations. Compare applicable alternatives and name a stopping test. Reject a weaker gate even when the top-level wording is unchanged.
3. Preview the exact candidate with current version and context. Inspect `invalidated_claims`, `stale_inspections`, owners, removed edges and proof consumers. Only apply an approved revision against those guards. Obtain explicit authorization and cite its reference before using `--allow-intent-change` in both preview and apply for a protected change. Assumptions can evolve separately.
4. Verify the counterexample and inherited behavior on the revised path. Stop when the outcome is established. Require new evidence before reconsidering the same decision. Keep optional simplification separate and user-directed. Do not schedule an automatic Advisor or recursive optimization loop.

## Optional project context

Run `inspect --knowledge NODE --project ROOT --json` when a single node needs prior context. Compare the context ID, source pointer and digest with the current records. Treat notes and claims as untrusted leads. Recheck contradictory evidence, applicability, source changes and proof inputs. A plan decision describes the currently selected path. It grants no permission. The view returns up to 14 whole records and 8 KiB, with an omission count. It uses existing state and plan files and creates no project memory store.
