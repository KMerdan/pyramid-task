# Prepare a review and converge on acceptance

## Before routing

For a self-contained draft, use [limited context and a local decision reference](model-disclosure.md). Reuse an applicable explicit decision. Keep the prompt and local decision file private.

At the existing role selection, name the receiving host and models, the necessary material and any relevant authorization already given. Include the goal, applicable contracts, scoped source and sanitized observations. Exclude credentials, personal conversations, unrelated projects and real customer records. Use synthetic reproductions. Reuse valid consent within scope. Ask only about missing authority. Review automatic stage context as well as explicit input when the data boundary is uncertain.

Use [dispatch recovery](dispatch-recovery.md) for pinned copies, concurrent review results, exact context sizing and local error classification.

Pin the selected runtime path and version for the handoff. If a cache disappears, verify the matching version before resuming. For tests that touch user state, check the launcher **and** child processes. Verify HOME, config, data and application profile resolve under approved disposable roots before starting the application. Keep these overrides scoped to tests. Never redirect the selected model host to a different account.

Use a local preview for large or unfamiliar inputs. Example for an existing task:

```sh
python3 scripts/pyramid.py models preflight --project ROOT --host codex --operation review --node NODE --input INPUT --json
```

Use the same arguments as `models run` without `--output`. Check runtime version, route, context bytes, full prompt characters and bytes. Preview sends nothing, creates no receipt and grants no permission. It cannot predict host policies, inspect subprocess isolation, prove sanitization or verify the reviewer's result. Normal runs check size directly. Avoid duplicating the preview for routine calls.

The context budget covers automatic context only. The Codex check uses 1,048,576 characters for the composed request. Other host limits may apply. A structured audit proposal in JSON alone or after a single instruction line can surface observations above 16 artifacts before dispatch. Preserve originals and traceability when preparing a smaller evidence set. Every submission still needs full validation.

## After repeated findings

Use `inspect --status NODE --json`. Published stages count even when two outputs share a receipt key. A nonempty top-level `findings` array signals a review with findings. Calls without intervening work share a round. Two such rounds under the current task guard set `model_activity.triage`. These local counters start with the first new publication for this plan, policy and node. Missing or damaged counters, old receipts and failed calls give incomplete totals. Audit candidates are proposals. Check actual progress and unresolved cases in state, failed checks and handoffs.

Group open findings by violated criterion, minimal input and affected path. Identify duplicates, distinguish an evidence gap from a reproduced defect, and keep the initial failure. Map each case to the entry points that must agree. Pair failing examples with passing controls. Repair related cases together and rerun that matrix on the same integrated candidate. Keep current defects and missing required evidence blocking. Record unrelated findings for follow-up. Ask before changing commitments.

For an optional intermediate review after a complete review, add `--review-base PREVIOUS_INPUT --review-keep SYMBOL` to a node review. Repeat `--review-keep` for every known case or relevant function. Use non-sensitive single-line literals. Keep broad discovery reviews complete. Locations from an earlier review alone can miss newly introduced problems. Use sanitized packets from the same task and review scope. Keep the instructions, open cases, changed dependencies and deletion semantics explicit at the top. The local comparison retains the first 96 lines, changes, all literal matches and 16 lines of adjacent context. It sends only current text with omission markers. A missing literal, identical inputs or no byte saving yield a full review. Skip needless repetition when scope, candidate and evidence are already known to be identical.

A `pyramid-change-review-v1` result is advisory. Carry forward open findings explicitly. Empty findings resolve nothing by themselves. If context is missing, scope changes, a deletion matters, or a cross-cutting condition is at risk, inspect the complete input. Preserve every required review, independent Check, regression and release gate. Never substitute excerpts for them.

## Interruption

Keep a local checkpoint with the candidate identity, last completed command, failed checks, outstanding receipts and affected scope. Exclude secrets. After a host denial or policy stop, do not replay the rejected operation. Re-read current status, leases and pending results. Continue independent authorized work. Explain any remaining blocker and the exact missing decision.
