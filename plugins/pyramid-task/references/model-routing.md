# Intent model routing

The coordinator asks once per new intent. The host runs a selected worker for each stage. Keep canonical mutations, user approvals, integration, and proof collection in the coordinating session.

## Choose four models

1. Identify the current host from the invoking session (`codex` or `claude`). Run the bundled `scripts/pyramid.py models catalog --host HOST --project ROOT`. Use the same host executable, account, provider and project settings as the session. If discovery fails, report the error and retry in that host.
2. Present Plan, Execute, Check and Advise together. Show the returned labels and suggestions. Offer “use these four” or edits to any subset in one answer. Use a numbered list when the host form cannot fit the catalog. Wait for the user's choice. Preserve exact catalog values, including aliases and context-window suffixes.
3. After the four choices, ask separately in the user's language, once per new intent. “Keep Lean 4 planning checks enabled for this intent? They can catch conflicting requirements, missing guarantees and redundant tasks before execution. They require local Lean 4 and extra tokens. One local repair may add a model call. They check small Boolean models only and cannot establish that the wording or implementation is correct. Keep enabled (default) or skip?” Wait for the answer. Reuse an explicit choice already supplied.
4. Run `models select --project ROOT --host HOST --expected-catalog CATALOG_SHA256 --plan VALUE --execute VALUE --check VALUE --advise VALUE --lean on|off --output POLICY` with a fresh temporary file path outside the project. In an interactive terminal, omit role and Lean flags to use both built-in prompts. Reuse POLICY throughout planning retries, preview and apply.
5. When Lean is enabled, let selection check the local version and run a small proof. If setup is missing or broken, show the diagnostic in the user's language. Offer “Install Lean 4 for me”, “Skip for this intent”, and “I'll install it, then retry”. Explain that installation downloads Lean 4.8.0 via elan, adds a private elan if needed and leaves PATH and project defaults unchanged. Enabling verification alone does not approve installation. Only after explicit installation consent repeat the same selection with `--lean on --install-lean`. For skip use `--lean off`. For manual setup retry `--lean on`. Preserve the four model choices. If setup fails offer retry or skip. Never send installation prompts to a planning worker.
6. Prepare an input file with the intent, planning instructions, plan contract, repository evidence, and acceptance criteria. Run `models run --host HOST --project ROOT --operation plan --policy POLICY --input INPUT --output CANDIDATE`. The dispatcher attaches the selections to the candidate. Use that file for the existing create or new-intent workflow. After user feedback or refinement, run the selected planner again with the revisions before publishing. Starting a successor repeats selection once. Legacy plans continue through their existing workflow.

## Lean planning checks

For an enabled intent, keep the choice through plan, replan and expand. Supply original requirements and constraints. The runtime checks intent criteria against success evidence, outcomes against intent criteria, then contributing children against parents and leaves against success evidence. Each layer checks joint consistency, sufficiency, coverage per goal and necessity by removing one contributor at a time. Audit gates supply no assumptions. Review `model_run.lean.contracts` against the user’s words, constraints and non-goals before publishing. Explain uncovered semantics. Treat failed necessity as a redundancy hint and preserve independently useful controls.

Generate the candidate and formulas in the same Plan turn. Keep success requirements and verified layers fixed during local formula repair. An initial plan with invalid evidence supports links can use the same one-call budget to correct only those links. Review any recorded repair against the original text. If the plan itself lacks an obligation, revise the affected work through planning.

Use at most ten shared Boolean facts and 64 claims. Unsupported models, missing tools and timeouts are unknown. Report the limitation and retry with a faithful smaller model or resolve tooling. For a counterexample, show its assignment and fix the missing guarantee before retrying. Never weaken the goal to get a pass. Plan checks cannot satisfy delivery audits. Noninteractive selection without `--lean` enables checks. Existing policies without a Lean flag retain their original behavior. If Lean is unavailable, help the user set up Lean 4 or explicitly opt out before drafting. Never silently skip a requested check.

## Dispatch subsequent work

Run `models run --project ROOT --host HOST --operation OP --input INPUT --output OUTPUT`. Supply `--node ID` for node work, audit and expansion. INPUT is UTF-8, OUTPUT is a new temporary JSON file. Pyramid supplies the stage context automatically. Put the specific instruction, fresh source excerpts, diffs and new observations in INPUT. Workers return JSON. For a patch, request a JSON object containing the patch. Review and apply it through the existing host and worktree workflow, run the required checks, then give the worker the observations for its final result.

| Operation | Selection and output |
|---|---|
| plan, replan, expand | Plan drafts the candidate or expansion proposal. Replan retains the current selections. |
| work | Claim or resume first. Contract uses Plan. Implementation, integration and risk-control use Execute. Research uses Advise. Audit nodes use Check. Obtain the existing agent-result-v1 for the terminal update. |
| audit | Check receives the target’s audit blockers and recorded evidence. Add fresh observations and submit the returned audit-result-v1 for pass or fail. |
| advise, review | Advise investigates a question. Check reviews a draft or evidence. Supply a node for a task-scoped helper. |

Intent, outcome, capability, work-package and decision are Plan structures. Deriving or displaying them incurs no inference. For routed work, run each substantive stage on the selected model. The coordinating session applies authorized actions and owns graph lifecycle. Parallel work continues to use the same scoped guards.

## Automatic Check after implementation

Submitting an accepted routed `update --status implemented` starts the selected Check worker as part of the same call, after the implementation commits and releases its project lock. Use `--context-bytes N` on the update to choose the Check packet budget. The response includes `stage_checks`. A ready entry contains the audit candidate path and verified model receipt. Review the candidate, then submit it using the normal guarded `audit` command. Provide fresh independent observations through a new audit dispatch when the recorded evidence is insufficient. A verdict advances verification only through ordinary audit submission.

The runtime derives pending checks from primary implemented nodes awaiting verification. A successful audit also rechecks pending implementations for newly satisfied prerequisites. A per-node process lock prevents concurrent automatic workers. A verified candidate for the same binding and packet can be reused after a restart. A failed host leaves the implementation committed and returns a retryable reason. Resume pending work using `models pending-checks --host HOST --project ROOT [--node ID] [--context-bytes N] --json`. Waiting entries identify missing prerequisites. When a process exits before dispatch, its pending implementation is still discoverable through this command.

## Stage memory

Preview the automatic handoff with `models context --project ROOT --host HOST --operation OP --node ID --json`. Omit the node for an intent-wide operation. Use the same policy and arguments as the intended run. Preview reads the project without calling a model. A run records the SHA-256 of the context it delivered and checks its freshness again before issuing a receipt.

| Destination | Context carried forward |
|---|---|
| Plan | Initial planning starts from the new user brief. Replanning receives the current plan and primary node states. Expansion receives the target contract and its incident edges. |
| Execute | The node and its dependencies supply the write scope, decisions, acceptance criteria, prior results, evidence references and blockers. After a failed audit, the next attempt gets the failed checks and repair recommendation. |
| Check | The target and covered nodes supply recorded changes, checks, acceptance evidence and proof run IDs. Audit also checks current proof readiness. Historical results retain their current execution and verification status. |
| Advise | The node and its dependencies supply assumptions, prior findings and relevant supporting or contradictory evidence. An intent-wide question uses the primary nodes. |

Work, Advise, review and audit workers can return `continuation_notes` with up to six short findings, unresolved questions or next steps (400 characters each). Include source identifiers. Pyramid carries the latest notes per intermediate operation within the task or intent scope. A plain claim can carry advice from immediately before the claim. A changed contract, completed task or failed audit starts a fresh scope. Notes in accepted work and audit records stay with those records and can reach dependent nodes. Worker notes are leads for investigation. The usual proof requirements apply.

A resumed task includes the recorded handoff with its decisions, checks, remaining risks, next action and any stale drift accepted on resume. Pyramid takes stage memory from project records. Host transcripts stay in their original sessions.

The default budget for automatic context is 48 KiB of compact UTF-8 JSON. Pyramid reserves space for the applicable contracts, status and evidence summaries, then includes whole background records while they fit. Each background entry has a project-relative source and a content hash. A worker that needs omitted detail returns `{"status":"needs_context","source":"…","sha256":"…","index":61}`. It may use a single object `key` instead of a zero-based array index. Pyramid checks the original host identity, current binding, advertised reference and digest against data already loaded by the canonical context builder. It places one excerpt of at most 4,096 serialized UTF-8 bytes in `resolved_context` and retries the same selected model in a fresh session. The entire enriched packet must still fit the original budget. Only the final worker output can be submitted. Its receipt links the first session, request, original packet digest, excerpt and final packet digest. A stale guard, invalid selector, budget overflow or second request stops the dispatch. If required information alone exceeds the budget, Pyramid reports the minimum size before launching the model. The explicit INPUT and output schema are additional to this budget.

## Verification boundary

The dispatcher starts a fresh worker on the selected host for each invocation. Codex confirms the effective thread model before the turn; the dispatcher explicitly pins the turn and rejects a reported model reroute. For Claude, selection pins the picker value and its resolved model ID. The fresh catalog, initialized worker and assistant messages must agree with that pin. An unavailable selection, mismatched host, fallback, interrupted turn, or stale guard produces no accepted artifact. A selection alone cannot switch the model generating the open coordinator chat.

A successful run binds the exact JSON output to the host, requested and effective model, session and turn, intent, operation, node and guard. The runtime checks the receipt before accepting routed plans, replans, expansions, implemented results and audit verdicts. Successful events retain the receipt. Routed state uses schema 2 and pins the policy hash, so older runtimes reject it when loading the project. Receipts establish local host provenance; filesystem access has the same trust boundary as other Pyramid records. Proof validation and lifecycle approval still apply.
