# Outcome-scoped development harness

Use this contract when planning or changing proof, setting up a missing probe, collecting evidence, or recovering stale evidence. The harness grows with the current outcome, not with a tool checklist. `plan.json` owns it; `docs/tasks/DEVELOPMENT_HARNESS.md` and task packets are generated views. Do not maintain a second handwritten acceptance guide in `CLAUDE.md` or `AGENTS.md`; link to the generated view if useful.

For exact Python unittest targets, use [approved execution probes](execution-probes.md). Pin reviewed tests before implementation and collect the host receipt after the implementation update.

## Plan the smallest sufficient proof

Define commands and inputs together. Wide package globs can invalidate many
producers during unrelated implementation; do not narrow inputs while leaving
a whole-package procedure unchanged. Keep real shared dependencies and unknown
relationships covered. For producer/write overlap and optional source facts, use
`inspect --proof-analysis <node>` and read `proof-analysis.md`. This projection
has measured limitations and cannot authorize input removal. Inspection refresh
labels do not waive asset/frontier staleness. Use guarded contract changes and
fresh affected proof; measure workflow savings separately.

Smaller implementation files do not automatically shrink a procedure's dependency
set. Reuse current contract sections; module boundaries guide navigation, not
proof eligibility.

1. Inspect the actual project phase, existing tests, launch commands, browser tools, data fixtures, logs and probes. Identify the claims and failure modes of the next outcome, including inherited behavior it can affect.
2. Map those claims to existing procedures first. One well-chosen run may cover several criteria, tasks, an outcome and an inspection. Do not add a unit, integration, browser and visual-regression test for the same claim by default. Different observations of one run are not separate test suites.
3. Choose external, internal and visual observations by the claim. Inspect relevant internal invariants—not every variable or table. A visible interface normally needs a real rendered capture and model inspection; API/DB success alone cannot establish layout, clipping, readability, overlays or error presentation. A documentation/layout outcome may also need visual inspection. Explain genuinely inapplicable channels rather than forcing a fake UI onto a headless outcome.
4. Reuse the available project-fit browser path: host browser tooling, Chrome DevTools MCP, existing Playwright, or another suitable capture mechanism. Do not install all of them or require a baseline pixel-diff suite. A screenshot must show the intended route, viewport, fixture and candidate; the agent must actually open/view it and record what it observed. DOM text or a saved image's existence is not visual review.
5. Add only missing capability: for example an existing test fixture, a read-only debug probe, a stable local launch command, or one capture procedure. Represent real setup work using existing implementation/contract/integration nodes, or a bounded deliverable of an existing task. If shared or prerequisite setup needs a separate task, make the acceptance gate depend on it. Product work that does not need that capability can proceed in parallel. Setup must be runnable before collecting acceptance proof, not merely described in Markdown.
6. Keep write scope and generated/evidence outputs explicit. Prefer a project-relative evidence staging directory outside `.pyramid/`, generated `docs/tasks/`, and source inputs. Do not classify source, tests, fixtures or configuration as evidence outputs to suppress invalidation. Probe setup must use safe fixtures and avoid exposing credentials or production data.

## Proof contracts in plan schemas 2 and 3

Use `schema_version: 2` for ordinary proof contracts or `schema_version: 3` with a [hard coverage gate](code-coverage.md). Both use project format V3. Model routing determines the state schema. Every primary acceptance criterion must be covered by a `required_evidence[].verification` entry. Prefer one procedure covering several criteria when it is sufficient:

```json
{
  "id": "EV-SIGNUP",
  "type": "browser-scenario",
  "description": "Signup renders correctly and persists one valid account",
  "verification": {
    "criteria": ["AC-SIGNUP-01", "AC-SIGNUP-02"],
    "method": "browser",
    "procedure": "Use the existing local signup fixture; submit a new account, query its test DB record, and capture and inspect desktop and narrow-screen success/error states. Reuse scripts/check-signup if available; establish it only if needed.",
    "inputs": ["src/**/*.ts", "src/**/*.tsx", "tests/signup/**", "package-lock.json", "config/test-env.json"],
    "observations": ["external", "internal", "visual"],
    "not_applicable": {},
    "environment": "Local test server built from this candidate; isolated signup fixture; record route, viewport and build identity in evidence"
  }
}
```

This is a shape example, not a command or a mandatory stack. Select existing patterns that match the actual repository; every declared input pattern must match files before collection. Include the procedure implementation, behavior-affecting dependencies, fixtures and environment configuration. A `review` may have no repository inputs only for a genuinely non-repository claim; retain the inspected source as an artifact. `method` is `command`, `browser` or `review`; it does not launch a tool automatically.

A gate or parent that needs the **same proof**, not another test execution, declares:

```json
{"criteria": ["AC-OUTCOME-01"], "reuse": "TASK-SIGNUP/EV-SIGNUP"}
```

Reuse must establish the consumer's actual criterion. New composition, safety or release claims still need their own observation. Reuse references must resolve to a primary requirement and cannot cycle. Separate unrelated proof families to avoid unnecessarily broad invalidation.

## Reuse, review and stop

Keep one parameterized project runner/result builder per proof family. Use the
existing `agent-result-v1`, `audit-result-v1`, `proofs` and `reuse_run` contracts;
do not copy a script for each round or add a parallel acceptance ledger. Repair
a shared builder defect at its source. A rehearsal can supply acceptance proof
when its procedure, declared inputs, observations and actual environment qualify;
another consumer or a "formal" batch label alone does not require another run.

Retain real failures, incomplete attempts and uncertain environment identity.
Before reusing a RUN after a relevant failure, identify the failed attempt/check,
its candidate and environment, affected claims, and the reason it is now resolved
or inapplicable. Put that disposition and its evidence references in the existing
result checks/risks, audit checks, finding or handoff; do not create another ledger.
A same-payload failed check is rejected, but V3 does not veto an old RUN merely
because an earlier audit failed: retake + implemented can restore readiness, and
a later passing audit replaces the current failed assessment. A valid RUN or a
ready query therefore cannot establish failure resolution. Do not approve reuse
with an unexplained relevant failure; keep it blocked or at risk through existing
health/finding controls. Re-observe the affected check after a relevant repair,
input/environment change, flaky investigation or required repeat sampling. Reuse
unaffected observations when their existing contracts still qualify. Preserve the
original failure and bounded resolution evidence rather than copying all logs.
The CLI cannot discover an unsubmitted external failure. Explanation diagnostics
inspect current state only; after a later audit, consult the referenced prior
result/event when the failure history matters.

Give another review a concrete trigger: a new finding, related edit, changed
environment, unresolved coverage, applicable risk requirement or human gate.
Stop when the current contract is sufficiently covered and blockers are resolved.
Keep required independent, semantic and visual review; a run ID is not reviewer
authentication. Do not add a fixed number of review rounds.

Keep bounded acceptance results and necessary failure/capture evidence. Reference
the original material instead of copying it into README, claims replay,
carried-review or hash-list chains. Generate those only for an actual contract or
new judgment; formally revise an existing material requirement before dropping it.
Check newly added content and the final new evidence set for secrets using the
project's effective controls. Do not repeatedly rescan unchanged material or
delete required artifacts to meet a size target.

Determine the minimal inspection refresh set from current readiness **after**
relevant implemented updates and impact reconciliation. Refresh labels schedule
work; they never waive asset/frontier staleness. Reuse still-current packets and
validation rather than loading full graphs/history at every step. Measure actual
runs, environment starts, review triggers and all new material, not JSON lines.

## Collect and submit

For simultaneous capture and eligibility checks, `inspect --audit-readiness <node> --with-harness --json` returns both full responses from one read. Recheck after edits or new evidence. Never carry a preparation result across a mutation.

1. Read the task packet and use `inspect --harness <node> --json` (with the normal `--project` argument). It returns only that node's contracts, pre-run candidate templates, setup blockers and reusable run references. Prefer a currently valid reusable run when it proves the claim; do not rerun a test solely because another node owns acceptance.
2. Capture the template **before** running checks. Resolve any setup blocker, launch/rebuild the actual candidate, perform the procedure, and observe all required channels. For browser or external state, verify the server/build and fixture identity; a repository hash alone does not identify a remote process or database. Record relevant identity in artifacts and observations. A read-only helper can execute or review against an isolated immutable candidate, subject to `intra-task-helpers.md`; revalidate the candidate on join before promoting its result. Run checks that may write in a disposable checkout you own: `git worktree add` at the candidate commit with a sparse checkout that leaves out evidence directories, never a copy of the repository. Use the managed Git host rules in `resource-claims.md`. Join helpers, transfer proof, confirm integration and check all consumers before targeted removal. Preserve unresolved work and stop creating diagnostic copies until the previous one is resolved.
3. Fill each observation with `result: "passed"`, a concrete `summary`, the actual `reviewer` (agent/tool identity), and artifact objects containing a project-relative `path` and the file's `sha256`. The template's `not-run` observations cannot pass. Visual observations require a PNG, JPEG or WebP capture **and actual model review**. Use bounded reports, never raw secrets or unbounded logs. Limits are 16 MiB per artifact, 16 artifacts per observation, 32 MiB per run.
4. Add the resulting template under `proofs` in the normal `agent-result-v1` or `audit-result-v1`. Or use a returned `{"requirement":"EV-ID","reuse_run":"RUN-..."}` reference. The runtime generates check/criterion summaries when omitted or empty; supplied failed checks are never replaced by passing ones. The remaining result fields and brownfield assurance assertion are unchanged. An executable task's passing audit may omit `proofs` to revalidate its last implementation proof; a parent with no implementation submits explicit proof/reuse references.
5. Stage artifacts outside canonical storage. The normal guarded update/audit ingests them into content-addressed `.pyramid/reports/proof-artifacts/`, deduplicates bytes, and publishes paths with the existing event/head boundary. Do not copy evidence into that directory yourself. Normal task packets carry contracts, not logs, images, historical runs or the full guide.
6. Before audit, use `inspect --audit-readiness <node>`. Missing submitted proof is a blocker, not a demand to repeat a run: query `--harness` for reusable proof. On runtimes providing `--harness <node> --explain`, inspect aggregate current-state validation counts and failure context; use `--explain-page N` for 10 pairs and `--full` for complete page text. Follow returned detail queries for templates and assessments, and compare context plus scan identity across pages. This is not target acceptance or a full history search. `--audit-readiness <node> --readiness-summary` preserves the full computed ready value and reports omissions; follow `details_query` for full detail. Context changes require a fresh read, and source/environment may change without a context change. Audit rechecks candidate fingerprints and related prerequisite evidence; closure does the same for all primary claims. Graph mutation guards and source fingerprints have different jobs; retain both.

`RUN-...` identifies observation content, not a process-execution attestation. Hashes establish declared input/artifact identity, not test quality, honest tool execution or unchanged external state. The agent must substantiate those claims. Never claim that the runtime independently judged an image. If environmental state can change independently, capture it through a reproducible local fixture/manifest, refresh that manifest before reuse, and re-observe when identity is uncertain.

## Evolve, recover and retire

Keep fresh task/audit authority outside reviewed procedure source; follow the
two-identity recipe in `agent-contracts.md`. Renewed authority does not alter the
source fingerprint, grant host permission or certify an older observation.

| Transition | Required behavior |
| --- | --- |
| Create / new intent | Design bound proof for the current outcomes in schema 2 or 3 |
| Take / implement | Establish missing capability before acceptance; implement independent work concurrently where safe |
| Update / audit | Check source identity, actual observations and artifacts; reuse valid proof rather than duplicating tests |
| Replan / expand | Preserve stable IDs and useful capabilities; change only affected contracts; update generated guide through compilation |
| Pause / resume | Preserve commands, fixture/process references, partial evidence and cleanup ownership in the existing handoff; recapture current inputs on resume; a live process is not durable proof |
| Reopen / failure | Preserve failed observations and history; repair or replan the affected claim; do not weaken acceptance to pass |
| Close | All primary proof must still match current declared inputs; retain residual limits and meaningful human decisions |
| Archive / reset / restore | Proof artifacts follow existing report snapshots; restore evidence history, not confidence in a different working tree; rerun readiness |

Replanning invalidates changed claims, shared proof families, and old/new dependent ancestors while preserving implementation records and unaffected branches. Candidate hashes exclude graph counters and timestamps; unrelated updates do not invalidate proof. Source/dependency changes inside a declared scope do. Evidence-only reports remain excluded from implementation invalidation and must not be verification inputs.

In 4.1, proof identity covers the producer's contract and relevant prerequisites,
not every incoming consumer. Adding a consumer can preserve unchanged producer
proof; the consumer and changed parent composition still need their own acceptance.
Stored 4.0 proof is not automatically current: a guarded replan may add an explicit
compatibility binding only after checking its exact old contract hash, run identity,
inputs and artifacts. It does not rewrite observations or migrate on read. Query
`--harness` and `--audit-readiness`; status or unchanged source alone is insufficient.
4.0 cannot use that binding. Recovery needs matching runtime and canonical snapshot,
with later history preserved, not a blind runtime downgrade.

Existing schema-1 plans stay readable/executable in legacy-unbound mode. To adopt bound proof, replan with a complete schema-2 or schema-3 candidate. Fill the contracts, preview affected claims and use the usual guarded apply. Do not auto-migrate all projects on plugin install or silently claim old reports were candidate-bound. Downgrading an active schema-2 or schema-3 plan is rejected. Writers that do not support the plan schema reject the plan. Snapshot/Observer verification is recorded historical state; `--harness`, `--audit-readiness` and closure verify against the current working tree, which the graph event watcher does not monitor.

Use deterministic assertions for measurable behavior and model inspection for visual/semantic claims. Use a separate reviewer for consequential joint claims when useful. Reserve human decisions for material acceptance ambiguity, required authority, irreversible/high-impact actions or unresolved consequential risk—not routine screenshots and test logs. Stop a repair loop when the same failure repeats without new evidence; diagnose or replan instead of retrying indefinitely or escalating every ordinary defect to the user.

## Lean acceptance for Boolean rules

Use the confirmed strategy when present. Only `both` areas receive acceptance proofs. Keep mixed root audits on ordinary evidence. Stop if a confirmed branch lacks a complete observation chain.

When the policy enables `lean_acceptance`, review the input partition, gate criteria and producer guarantees against the original brief and actual procedure. Every outcome needs a primary audit gate via `validated-by`. Use one shared vocabulary of at most ten Boolean atoms. Budget 64 blocks including gates and producers. Each formula uses one block per started group of 12 clauses. The runtime splits long formulas and conjoins every block under the original ID. Review `model_run.lean.acceptance_blocks` for costs and keep every constraint. Every producer needs an external channel. Link each criterion only to evidence that tests it. Check the planning receipt at `model_run.lean.acceptance`.

Collect one external JSON artifact per producer using `schemas/lean-observation.schema.json`. Use exactly one internal report per producer as specified below. Retain raw logs separately. For example, capture a function that copies a Boolean input like this.

```json
{"schema":"lean-observation-v1","owner":"GATE-190/EV-190","inputs":["x"],"rows":{"0":{"y":false},"1":{"y":true}}}
```

Use the plan's input order, most significant bit first. Record every input exactly once and capture actual outputs directly. Never fill rows from expected values. An omitted output remains unconstrained. Keep the same audited RUN when reusing evidence. Changed contracts or inputs require fresh proof.

On audit pass the runtime checks the scoped dependency chain, proves observed rows imply producer guarantees and linked criteria, then checks gates against outcomes and outcomes against intent and success requirements. Inspect `payload.lean_acceptance` in the audit event. Fix counterexamples or submit a failed audit. Missing Lean or unsupported models block acceptance. Review provenance, actual execution, wording, environment and unmodeled constraints separately. Hashes bind submitted bytes but cannot establish honest collection.

### Scope and internal consistency

In auto mode mark exhaustive Boolean producers with evidence type `boolean-table`, method `command`, and exactly `external` and `internal` observations. Mark qualitative evidence with its actual type. Review `model_run.lean.acceptance_scope` before publishing. Every dependency of a formal outcome must qualify. An intent containing a standard outcome retains ordinary acceptance. A failed proof never changes the selected scope. Planning checks still apply to every primary non-audit criterion.

For each formal RUN supply exactly one internal artifact following `schemas/lean-internal.schema.json`. Use `lean-internal-v1`, the same owner, SHA-256 of the exact external bytes in `external_sha256`, the actual command `exit_code`, exhaustive row count in `checked`, `mismatches` and a nonempty `checks` object mapping named checks to `passed`. Submit failures through the failed audit path. Never replace a failure with a passing summary. Recollect any legacy unstructured reports. Verify actual tool provenance independently.
