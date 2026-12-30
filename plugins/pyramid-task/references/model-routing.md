# Intent model routing

Choose [a disclosure profile](model-disclosure.md) before routing. Prefer `minimal` for self-contained examples and `task` for scoped drafts. Use full context for terminal work, required reviews and independent Check. Preserve explicit data boundaries across handoffs.

Use [review preparation](review-efficiency.md) at role selection and before sending new categories of data. Honor prior authorization within scope. Never automatically retry a denied request. Use `models preflight` for large inputs and `--review-base` only for optional intermediate reviews.

For parallel reviews, budget estimates, interrupted checks and long-lived runtime copies, follow [dispatch recovery](dispatch-recovery.md).

The coordinator asks once per new intent. The host runs a selected worker for each stage. Keep canonical mutations, user approvals, integration, and proof collection in the coordinating session.

Confirm the [line-coverage decision](code-coverage.md) after scoping a new intent. Include the same `--coverage-gate FILE` or `--coverage-gate off` in each routed planning step. Replan inherits the decision.

## Choose four models

1. Identify the current host from the invoking session (`codex` or `claude`). Run the bundled `scripts/pyramid.py models catalog --host HOST --project ROOT`. Use the same host executable, account, provider and project settings as the session. If discovery fails, report the error and retry in that host.
2. Present Plan, Execute, Check and Advise together. Show the returned labels and suggestions. Offer “use these four” or edits to any subset in one answer. Use a numbered list when the host form cannot fit the catalog. Wait for the user's choice. Preserve exact catalog values, including aliases and context-window suffixes.
3. Save the user's goal, constraints, available evidence and relevant project facts in BRIEF. Use fresh temporary paths outside the project. Run `models select --project ROOT --host HOST --expected-catalog CATALOG_SHA256 --plan VALUE --execute VALUE --check VALUE --advise VALUE --input BRIEF --output REVIEW`. Plan assesses suitability by default. REVIEW is pending, never a policy. Retry incomplete assessments. Only an explicit prior choice may bypass assessment via `--lean off` or `--lean on` with optional acceptance flags, writing POLICY directly.
4. In the user's language show each recommendation, reason, alternative evidence and the returned pros and cons. Explain local Lean, additional tokens, time and possible repair. Proof covers formalized rules only. Offer recommended, planning only for recommended areas, all (requires every area to support exhaustive evidence), off, or custom. Wait even when all recommendations are off. Run `models confirm --project ROOT --host HOST --input BRIEF --assessment REVIEW --choice recommended|planning|all|off|custom --output POLICY`. For custom repeat `--scope REQ-001=off|planning|both` for every ID. Never infer consent from silence.
5. Only confirmed Lean use triggers a local probe. If missing, offer guided installation (Lean 4.8.0 via elan, private elan if necessary, unchanged PATH and project defaults), manual setup then retry, or skip. Only with separate installation consent repeat confirmation with `--install-lean`. For skip confirm off. Keep the same roles. Do not pass installation prompts to workers.
6. Run `models run --host HOST --project ROOT --operation plan --policy POLICY --brief BRIEF --input INSTRUCTIONS --output CANDIDATE` with repository facts and planning contract. For explicit bypass omit --brief and include the goal in INSTRUCTIONS. Use the candidate for create or new-intent. Reuse POLICY for retries, preview and apply. Reassess changed goals. Replan and expand preserve confirmed scope. Report any unsupported scope and ask before revising the decision. Legacy plans retain their workflow.

## Lean planning checks

For an enabled intent, keep the choice through plan, replan and expand. Supply original requirements and constraints. The runtime checks intent criteria against success evidence, outcomes against intent criteria, then contributing children against parents and leaves against success evidence. Each layer checks joint consistency, sufficiency, coverage per goal and necessity by removing one contributor at a time. Audit gates supply no assumptions. Review `model_run.lean.contracts` against the user’s words, constraints and non-goals before publishing. Explain uncovered semantics. Treat failed necessity as a redundancy hint and preserve independently useful controls.

Generate the candidate and formulas in the same Plan turn. Keep success requirements and verified layers fixed during local formula repair. An initial plan with invalid evidence supports links can use the same one-call budget to correct only those links. Review any recorded repair against the original text. If the plan itself lacks an obligation, revise the affected work through planning.

Use at most ten shared Boolean facts and 64 blocks. Each claim takes one block per started group of twelve clauses. Unsupported models, missing tools and timeouts are unknown. Report the limitation and retry with a faithful smaller model or resolve tooling. For a counterexample, show its assignment and fix the missing guarantee before retrying. Never weaken the goal to get a pass. Plan checks cannot satisfy delivery audits. Noninteractive selection without explicit Lean flags produces a pending assessment and requires a decision. Existing policies without a Lean flag retain their original behavior. If Lean is unavailable, help the user set up Lean 4 or explicitly opt out before drafting. Never silently skip a requested check.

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

Submitting an accepted routed `update --status implemented` starts the selected Check worker as part of the same call, after the implementation commits and releases its project lock. Use `--context-bytes N` on the update to choose the Check packet budget. The response includes `stage_checks`. A ready entry contains the audit candidate path and verified model receipt. Review the candidate, then submit it using the normal guarded `audit` command. When `audit` would refuse the saved result, for example a pass that does not account for an unresolved check, the entry is `waiting` and names the file and the reason. Scans do not ask the model again for the same packet, so send an explicit audit that settles the reason. Provide fresh independent observations through a new audit dispatch when the recorded evidence is insufficient. A verdict advances verification only through ordinary audit submission.

The runtime derives pending checks from primary implemented nodes awaiting verification. A successful audit also rechecks pending implementations for newly satisfied prerequisites. A per-node process lock prevents concurrent automatic workers. A verified candidate for the same binding and packet can be reused after a restart. Another `--context-bytes` repeats a completed Check only when no completed one got that packet. If only the packet with an added record differs, only that packet is sent. Every other attempt starts with the first packet, unless the saved stop names the requested record. A budget that cannot hold the packet sends nothing, spends no approval and reports the minimum size. If the budget holds the first packet but not the record that the worker asks for, every scan sends the first packet again. Then raise the budget to the reported minimum. A failed host leaves the implementation committed. Inspect the interruption category and resolve waiting checks before resuming. Resume pending work using `models pending-checks --host HOST --project ROOT [--node ID] [--context-bytes N] --json`. Waiting entries identify missing prerequisites. When a process exits before dispatch, its pending implementation is still discoverable through this command.

Direct audits and automatic Checks share one claim, one authorization rule and one saved stop per implementation. A replan, archive restore, model change or process exit keeps the stop. A new implementation starts without it. An outcome or intent has no implementation of its own, so its stop lasts for the whole plan.

The saved stop keeps a refusal in `denied`, apart from its `category`. The category only explains the cause, so a refusal can carry `disclosure`, `proof` or `side-effect`. The following stops need the owner's decision before any further send:

| Saved stop | Before deciding |
|---|---|
| `denied: true` with any category | Review the recipient, the payload and the earlier decision. |
| `unconfirmed` | Verify whether the earlier request ran. |
| `context-request`, or any stop with `context_recovery` | Review the requested record. `models preflight --operation audit` shows the packet that a direct audit would send. A scan can add a record that a completed Check asked for. Its report then names that record. |

Nobody refused the remaining stops. A direct audit can follow them up once their cause is resolved. Naming the task in `models pending-checks` can follow up an approval timeout. Broad scans wait on every stop.

Inspect a stopped Check with `models pending-checks --host HOST --project ROOT --node ID --json`. Both entry points report the saved `interruption` and its current `hold_sha256`. A `ready` entry can carry them too. Its candidate is complete, so review and submit it instead of sending again. Only after authorization for that specific send, append `--retry-denied HOLD_SHA256 --approval-reference REFERENCE` to the targeted pending Check or `models run --operation audit`. One authorization covers one request. It is consumed before anything is sent, unless the budget cannot hold the packet. After a local failure, a host error or a request for more context, obtain a fresh decision for the new `hold_sha256`.

An authorized result answers that request and stays ready until submitted. It does not withdraw the refusal. When a model change, restore, replan or another change to the task or the work it covers retires the candidate, the next send needs another decision.

`audit` accepts a result only while its node is as it was when the Check was sent. After a rework, an accepted verdict or an archive restore, run a new Check. Do the same when a failure, a reopening or scope drift elsewhere has marked the node at risk, or when a gate that only validates an outcome has changed. Several results can concern the same version of a node, and submitting one retires the others. So the `reason` in the report of every scan and direct audit names the others with findings, also those that `audit` would refuse. Read them before you submit a result.

### Which changes require another Check

Every Check covers its own node. The node kind determines which other versions count. Blocking edges are `requires`, `contract-requires`, `integration-requires` and `validation-requires`.

- A task covers only itself. A gate also covers all work reached by following blocking edges. For both kinds, a `validated-by` edge alone leaves the validating gate out of the receipt.
- An outcome, capability or work package covers all direct and indirect contributors along `contributes-to` paths. A decision has only itself in its guard. The intent covers all primary nodes. For all five kinds, the receipt also covers direct blocking and `validated-by` targets outside the guard.

After a Git branch switch, a scan can offer an earlier direct pass for an unchanged task without sending a new request, even if a dependency changed. The same applies to a gate when only its `validated-by` target changed. Check each changed dependency and validating gate separately. Run fresh Checks for the higher gates, outcomes and intent that cover the changed work. If a reopening marks the task at risk, check the task again too.

### Upgrade from 5.3.0

Run a fresh Check for every pending gate whose only receipt is from 5.3.0. It cannot prove which implementation was checked. A scan can run the new Check when authorized. Run `models run --operation audit` separately for each outcome, capability, work package or decision whose guard omits a dependency. This includes `validated-by`, `requires`, `contract-requires`, `integration-requires` and `validation-requires` targets outside the guard. A decision covers only itself. The other three kinds cover work that contributes to them along `contributes-to` paths. Both rules apply even to projects that have never switched branches.

A scan or direct audit lists unsubmitted 5.3.0 results with a matching binding but insufficient proof under `refused`. This includes a failure whose original packet can no longer be established after a review note changes. Even when the first packet exceeds the budget, the direct audit error lists these results. Review the file, reason, notes and any failed checks before submitting the fresh result. The model change preview shows the same reason and file in `dropped_notes[].refused`. When the result file is missing, the file shown is the receipt. A 5.3.0 receipt preserves notes but cannot recover failed checks. Neither a refusal nor a new Check deletes the earlier evidence.

Unless a restore intervened, the guard can still prove the version of a task or the intent. A task's guard covers only the task itself. For an outcome, capability or work package whose guard covers all its dependencies, the ledger and Check packet must also prove the version. A restore requires fresh Checks for earlier pending results and renewed approval before sending. The ledger keeps every accepted verdict.

## Stage memory

Preview the automatic handoff with `models context --project ROOT --host HOST --operation OP --node ID --json`. Omit the node for an intent-wide operation. Use the same policy and arguments as the intended run. Preview reads the project without calling a model. A run records the SHA-256 of the context it delivered and checks its freshness again before issuing a receipt.

| Destination | Context carried forward |
|---|---|
| Plan | Initial planning starts from the new user brief. Replanning receives the current plan and primary node states. Expansion receives the target contract and its incident edges. |
| Execute | The node and its dependencies supply the write scope, decisions, acceptance criteria, prior results, evidence references and blockers. After a failed audit, the next attempt gets the failed checks and repair recommendation. |
| Check | The target and covered nodes supply recorded changes, checks, acceptance evidence and proof run IDs. Audit also checks current proof readiness. Historical results retain their current execution and verification status. |
| Advise | The node and its dependencies supply assumptions, prior findings and relevant supporting or contradictory evidence. An intent-wide question uses the primary nodes. |

Work, Advise, review and audit workers can return `continuation_notes` with up to six short findings, unresolved questions or next steps (400 characters each). Include source identifiers. Pyramid carries the latest notes per intermediate operation within the task or intent scope, retaining concurrent sibling notes together. A plain claim can carry advice from immediately before the claim. A changed contract, completed task, failed audit, model change or archive restore starts a fresh scope. Notes in accepted work and audit records stay with those records and can reach dependent nodes. Worker notes are leads for investigation. The usual proof requirements apply.

A resumed task includes the recorded handoff with its decisions, checks, remaining risks, next action and any stale drift accepted on resume. The coordinator retains absolute context locators and external session IDs. The stage receives project references, counts for withheld locators and a digest of the complete handoff. Check free text and commands separately with preflight. Consult the original locally if evidence is missing. [Private checkpoints](working-checkpoints.md) never enter automatic model context. Host transcripts stay in their original sessions.

The default budget for automatic context is 48 KiB of compact UTF-8 JSON. Pyramid reserves space for the applicable contracts, status and evidence summaries, then includes whole background records while they fit. Each background entry has a project-relative source and a content hash. A worker that needs omitted detail returns `{"status":"needs_context","source":"…","sha256":"…","index":61}`. It may use a single object `key` instead of a zero-based array index. Pyramid checks the original host identity, current binding, advertised reference and digest against data already loaded by the canonical context builder. It places one excerpt of at most 4,096 serialized UTF-8 bytes in `resolved_context` and retries the same selected model in a fresh session. After an authorized Check retry it saves the request instead and waits for the owner's decision. The entire enriched packet must still fit the original budget. Only the final worker output can be submitted. Its receipt links the first session, request, original packet digest, excerpt and final packet digest. A stale guard, invalid selector, budget overflow or second request stops the dispatch. If required information alone exceeds the budget, Pyramid reports the minimum size before launching the model. The explicit INPUT and output schema are additional to this budget.

When two background values have the same canonical digest, `value_from` can refer to the zero-based index of an earlier complete value. Preserve both sources. Treat only entries with neither `value` nor `value_from` as omitted. Repeated evidence counts once.

## Change the selections of an active intent

A replan preserves the four selections. Use `models reselect` only when the owner moves an active intent to another host or model, for example to continue a Codex intent in Claude.

1. Work from the new host. Run `models catalog --host HOST --project ROOT` and present the four roles together, as for a new intent. Wait for the owner's choice.
2. Run `models reselect --project ROOT --host HOST --expected-catalog CATALOG_SHA256 --plan VALUE --execute VALUE --check VALUE --advise VALUE --actor ACTOR --reason REASON --preview --json`. Review `before`, `after`, `orphaned`, `holds`, `dropped_notes` and any `unmatched_check_files` with the owner. Include the owner’s decision reference in the reason before the final preview.
3. Replace `--preview` with `--apply`. Supply `--expected-preview PREVIEW_SHA256 --expected-version GRAPH_VERSION --expected-context CONTEXT_ID` from `preview_sha256`, `graph_version` and `context.id`. Keep the catalog fingerprint, four choices, actor and reason unchanged. If any input, pending hold, open finding or project guard changed, review a fresh preview with the owner.

| `orphaned` | Effect of the change |
|---|---|
| `working` | A claimed task keeps its lease. An output produced under the old selections and not yet submitted needs a new run. |
| `paused` | The handoff reports plan drift. Review it, then use `resume --accept-stale`. |
| `awaiting_check` | The next automatic Check runs on the new Check model. |
| `held_checks` | Count of pending implementations with a saved stop. A refused one still counts when its authorized result was never submitted. The separate `holds` list identifies them. Read the new `hold_sha256` after the change before authorizing a send. |

`dropped_notes` lists every open finding with its `node`. The change retires these findings together with the old outputs. The new models do not receive them, so show the owner each entry before the decision.

| Entry | Meaning |
|---|---|
| `operation` is `advise`, `review` or `work` | The `notes` that the next worker would receive in `worker_notes`. A finding about the whole intent has the node `null`. |
| `operation` is `audit` | The `notes` and `failed_checks` of a completed Check that nobody submitted, for a task, gate, outcome, capability, work package, decision or intent. Versioned findings retire on rework or submission. An unsubmitted 5.3.0 result that cannot establish the version of the node or a dependency stays visible as refused while its binding matches. Unless the entry has `refused` or `unreadable`, `audit` accepts this result. |
| `refused` | `audit` would refuse this result as it is. The field contains its `output_sha256` and the `reason`. When a node or dependency version cannot be established it also names the `file` to inspect. |
| `unreadable` | Names a file or folder that is missing or that cannot be read or trusted. The node is `null` when nobody can tell it. The entry does not block the change and hides no other finding. A file that still exists can contain one, so inspect it first. When it is an index in `notes`, the list also contains findings that a later answer settled, because only the index tells them apart. |

If several receipts could match a damaged file, inspect `unmatched_check_files` with the owner too. The preview lists that file once, separately from the findings each receipt preserves in `dropped_notes`. Both lists count toward `preview_sha256`.

The `audit` command, every scan and this list use the same rules, including the proof required for a 5.3.0 result. Two things only `audit` can tell. It alone runs a Lean acceptance proof, and without the result file the list knows only the receipt. The preview fails when the names of the saved results or stops cannot be listed.

The change is one `plan.models-reselected` event. The revision, contracts, claims, verification, mutation guards and confirmed Lean scope stay as they are. Each switch and each restore of a routed archive starts a new selection generation identified by its event ID. Restoring even the same archive twice requires fresh receipts, Check candidates and disclosure decisions. 5.3.0 starts no generation, but `audit` and every scan find its restore in the ledger and ask for new Checks as well. Ask again before the first send. Existing verification decisions and receipts in the restored history remain intact.

On interruption, run `validate` with the same runtime to recover under the project lock. `inspect --identity` only reports `unverified`. The committed head determines whether to keep the new route or restore the previous files. A response of `status: applied` with `projection_status: pending` means the route has committed. Resolve the local write error and run `compile`. Never repeat the switch to repair projections.

## Verification boundary

The dispatcher starts a fresh worker on the selected host for each invocation. Codex confirms the effective thread model before the turn; the dispatcher explicitly pins the turn and rejects a reported model reroute. For Claude, selection pins the picker value and its resolved model ID. The fresh catalog, initialized worker and assistant messages must agree with that pin. An unavailable selection, mismatched host, fallback, interrupted turn, or stale guard produces no accepted artifact. A selection alone cannot switch the model generating the open coordinator chat.

A successful run binds the exact JSON output to the host, requested and effective model, session and turn, intent, operation, node and guard. The runtime checks the receipt before accepting routed plans, replans, expansions, implemented results and audit verdicts. Successful events retain the receipt. Routed state uses schema 2 and pins the policy hash, so older runtimes reject it when loading the project. Receipts establish local host provenance; filesystem access has the same trust boundary as other Pyramid records. Proof validation and lifecycle approval still apply.

## Optional Lean acceptance

For an explicit schema 2 bypass, use `--lean on --lean-acceptance auto` for eligible outcomes or `--lean on --lean-acceptance strict` for the entire plan. The bare flag means strict. Omit the acceptance flag to retain planning alone. Explain that this adds gate and evidence checks before publication and at each passing audit. It requires complete external observation tables, additional planning tokens and local proof time. Leave it off for other domains. Follow [the harness instructions](development-harness.md#lean-acceptance-for-boolean-rules). Preserve the confirmed setting on replan and expansion.
