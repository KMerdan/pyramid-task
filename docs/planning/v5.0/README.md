# Pyramid Task 5.0

[Master issue and original gate RFC](https://github.com/KMerdan/pyramid-task/issues/6) · Proposed implementation sequence. Check GitHub for live progress.

## v5.0 implementation plan · Adaptive planning and project knowledge

Keep the authorized outcome stable as the team learns. Give a new agent a bounded, evidence-linked answer to three questions. What are we trying to achieve? What changed our understanding? Which work can safely proceed?

AI skills interpret evidence, compare alternatives and review meaning. Deterministic Python validates references, authority, context, budgets and transitions. Only the runtime publishes canonical changes. This is a major-version roadmap. The compatibility statement in the original [#6](https://github.com/KMerdan/pyramid-task/issues/6) gate RFC applies to those additive fields only.

### Delivery order and exit criteria

- [ ] **1 · [#11](https://github.com/KMerdan/pyramid-task/issues/11) Storage contract.** Freeze anonymous fixtures and inventory writers, integrity boundaries, retention and recovery. Verify read-only access before changing any format.
- [ ] **2a · [#12](https://github.com/KMerdan/pyramid-task/issues/12) Project knowledge.** Build a disposable index and bounded views on existing records. A fresh session can trace a decision to its evidence without reading the full event log.
- [ ] **2b · [#7](https://github.com/KMerdan/pyramid-task/issues/7) Intent protection.** Guard same-ID edits and cumulative drift. Separate mutable assumptions from owner-authorized outcomes. Add persistent convergence limits.
- [ ] **2c · [#8](https://github.com/KMerdan/pyramid-task/issues/8) Gate diagnosis.** Start gate checks alongside [#7](https://github.com/KMerdan/pyramid-task/issues/7). Integrate per-check failure routing with protected scope. Preserve unrun obligations.
- [ ] **3 · [#9](https://github.com/KMerdan/pyramid-task/issues/9) Advisor.** Integrate [#7](https://github.com/KMerdan/pyramid-task/issues/7), [#8](https://github.com/KMerdan/pyramid-task/issues/8) and [#12](https://github.com/KMerdan/pyramid-task/issues/12). Prove that fresh evidence can change remaining tasks while repeated evidence causes no further mutation.
- [ ] **4 · [#13](https://github.com/KMerdan/pyramid-task/issues/13) Storage migration.** Once contracts stabilize, stage and verify the physical layout. Demonstrate interruption recovery and rollback on copies.
- [ ] **5 · [#10](https://github.com/KMerdan/pyramid-task/issues/10) Release acceptance.** Start measurement with [#11](https://github.com/KMerdan/pyramid-task/issues/11). Finish after all other children pass. Compare outcomes, rework and cost against the original workflows.

### Storage responsibilities

| Logical area | Source of authority | Reader contract |
| --- | --- | --- |
| Project | Project identity and authorized persistent constraints | Surface origin and scope. AI suggestions cannot create policy. |
| Intents | Authorized original, subsequent owner decisions and current plan | Trace each revision to requirements and changed assumptions. |
| Knowledge | Source records and evidence-linked observations | Derive facts, assumptions, decisions and lessons. Mark contradictions and staleness. |
| Runtime | Guarded state, head, events, handoffs and model receipts | Mutate through existing commands. Preserve lock and recovery semantics. |
| Evidence | Original artifacts and claim bindings | Resolve hashes, candidate and invalidating changes. |
| History | Append-only intent records, decisions and advice outcomes | Reference earlier evidence. Preserve rejected options and superseded paths. |
| Views | Rebuildable overview, current work, graph, ready set and role context | Expose context ID, freshness, omissions and source links. Never authorize a write from a stale view. |

Begin with logical separation. Keep one canonical owner for each value. Store new knowledge only when existing records cannot express it. An index or README can be regenerated. Preserve original proof, user decisions and history. Reuse historical lessons only after checking applicability. Exclude global cross-project memory, autonomous prompt changes and automatic upgrades.

### Execution loop

```mermaid
flowchart TD
    I["Authorized intent, constraints and required outcomes"] --> P["Plan drafts the path"]
    P --> E["Execute and collect evidence"]
    E --> C["Check verifies outcomes"]
    C -->|All obligations satisfied| F["Complete and stop"]
    C -->|Material new evidence| A["Advise compares continue, simplify and revise"]
    C -->|Routine repair or missing proof| E
    I --> A
    A -->|Continue| E
    A -->|Material change| R["Plan drafts a scoped revision"]
    R --> V["Fresh Check review against original intent"]
    I --> V
    V -->|Supported| G["Runtime validates context, coverage and budget"]
    G -->|Guarded application| E
    V -->|Scope conflict| H["Preserve scope pending owner decision"]
    G -->|Stale, repeated or exhausted| B["Keep current plan and surface blocker"]
```

### Model selection and authority

Reuse the four per-intent selections. Explain planning improvement when presenting Advise. A worker may flag a discovery but cannot select its own replacement or publish a change. The coordinator routes advice to Advise, material proposals to Plan, and semantic review to a fresh Check worker. Distinguish separate sessions from different model identities. Keep configured selections, receipts and context guards. No silent fallback. Legacy plans retain their supported path.

### Convergence contract

- Compare with the original authorized requirements and the latest accepted revision. Preserve constraints, non-goals, verified increments and evidence strength. Require explicit authority for scope changes. A matching identifier alone cannot establish equivalence.
- Default to continuing. Cite the triggering fact, affected requirement, alternatives, cost, invalidated proof, expected benefit and stopping condition. Transfer findings only to affected work. Reuse amend, expand and guarded replan.
- Bound each evidence checkpoint to one advice pass, one correction and at most one material application. No recursive advice. A new session, plan revision or lease expiry alone cannot reset the budget. Reject repeats and reversals without changed facts.
- Resume valid independent work or surface the exact blocker on exhaustion. Never pass unresolved claims. Stop once required outcomes are verified. Leave optional improvements for a future intent.
- Test both false acceptance and unnecessary rework. Replay the cases below and a release whose deployed migration ledger differs from local history. Check compatibility before expensive dependent work when accessible. Separate elapsed sleep from active work.

### Trigger and response policy

| Observation | Response |
| --- | --- |
| Ordinary success, unchanged evidence, expired lease | Continue or recover. No advisor call. |
| Observed product defect or missing evidence | Repair or collect proof. Keep unrun checks pending. |
| Shared dependency or repeated fault with new facts | Group affected work and evaluate once at a safe checkpoint. |
| Critical baseline mismatch | Hold dependent work, verify scope immediately and continue unrelated tasks. |
| Invalid gate or planning assumption | Compare continuing, simplifying and revising. Use the smallest justified operation. |
| Authority conflict | Preserve scope and ask for only the outstanding decision. |

### Release evidence

Replay the original Hana case in [#6](https://github.com/KMerdan/pyramid-task/issues/6) and a local-first upgrade against incompatible migration history. Include a denied prerequisite, changed business evidence under a stable ID, repeated inputs, interrupted migration and a fully verified intent with optional improvements. Measure active time separately from sleep, calls, available tokens, invalidated claims, rework and human requests. Record unknowns. Require zero unauthorized changes, false passes, lost receipts and duplicate applications. Show implementation progress, current verification, baseline compatibility and release readiness separately.

For every serialized or lifecycle change update schemas, validation, fixtures and legacy readers together. Run `python3 tools/validate_repository.py`, `make test` and `make test-maintainer`. Release only after verified rollback and operator documentation.

## Work packages

### Define storage ownership and freeze compatibility fixtures

First dependency for all v5.0 work. Map project_paths, storage publication, history, archives, handoffs, proof artifacts, receipts and generated consumers. Keep existing projects untouched.

- [ ] Publish a field/path inventory with authoritative writer, lifetime, integrity coverage, rebuildability, sharing restrictions and recovery procedure. Distinguish ephemeral locks from durable receipts.
- [ ] Define stable logical IDs and one owner per fact. Specify how to resolve an authorized intent, decisions, mutable assumptions and proof dependencies across revisions.
- [ ] Add anonymized current/legacy fixtures with active, paused, completed and archived states. Capture observable CLI outputs, hashes and negative corruption cases.
- [ ] Demonstrate unchanged reads without writes. Establish baseline test and model-call measurements for [#10](https://github.com/KMerdan/pyramid-task/issues/10).

### Build evidence-linked project knowledge and bounded role views

Depends on the storage inventory. Deliver read-only queries over existing records before introducing new writes.

- [ ] Index facts, assumptions, decisions and lessons by requirement, asset, task, evidence and scope. Link each to source, authority, candidate, validity and supersession. Distinguish observation from inference.
- [ ] Expose overview, current blockers, decision history and role-specific context with stable ordering, byte budgets, omission counts and source links. Detect stale contexts. Rebuild indexes without changing canonical records.
- [ ] Add guarded, schema-tested proposals only for information absent from existing records. Preserve contradictions and exclude stale facts from current claims. Revalidate historical lessons before reuse. Isolate projects.
- [ ] Test clean rebuild, missing evidence, conflicting decisions, changed baselines, cross-intent applicability and unrelated private data exclusion. No model call during retrieval.

### Protect authorized intent and bound repeated replans

Compare proposals against the authorized baseline and current plan. Start with the same-ID edit loophole in preview and apply.

- [ ] Protect the intent record, constraints and required coverage. Test ordinary task edits, cumulative drift and explicit owner changes.
- [ ] Bind advice to evidence and context across resumes. Reject duplicate changes and A → B → A reversals on unchanged facts.
- [ ] Enforce one material replan per checkpoint and at most one correction before acceptance. Continue independent work or report blockers on exhaustion.

**Implementation and dependencies**

Depends on [#11](https://github.com/KMerdan/pyramid-task/issues/11). Deliver intent protection first, then the checkpoint guard for [#9](https://github.com/KMerdan/pyramid-task/issues/9). In pyramid_topology.prepare_replan and the guarded apply path, compare statement, success obligations, constraints and non-goals with the authorized version even when the ID matches. Separate revisable engineering assumptions. Preserve explicit owner decisions with provenance. Verify full requirement traceability and require Check to review semantic equivalence.

Add a persisted checkpoint keyed to material evidence and affected scope. Session restarts, model retries, lease expiry, irrelevant log edits and plan revision alone cannot reset it. Test stale context, parallel application and recovery. Prove rejected previews and writes leave canonical records untouched.

### Diagnose acceptance failures and plan representative checks

Deliver the gate RFC in [#6](https://github.com/KMerdan/pyramid-task/issues/6). Check positive and negative examples, consistency, access and deployed baseline compatibility early.

- [ ] Distinguish bugs, missing proof, defective criteria, false plan assumptions, external prerequisites, interruptions and invariant conflicts per check.
- [ ] Keep unrun claims pending. Route defects to repair and flawed gates to guarded replan. Never weaken proof for schedule.
- [ ] Test mixed results, legacy input, unowned work, preview/apply parity and scoped invalidation. Update schemas for serialized changes.

**Implementation and dependencies**

Depends on [#11](https://github.com/KMerdan/pyramid-task/issues/11). Start skill guidance alongside [#7](https://github.com/KMerdan/pyramid-task/issues/7). Integrate runtime routing with [#7](https://github.com/KMerdan/pyramid-task/issues/7) before [#9](https://github.com/KMerdan/pyramid-task/issues/9). Use the original [#6](https://github.com/KMerdan/pyramid-task/issues/6) Hana replay for the acceptance contract. Check a passing witness, a known-bad case, joint consistency and baseline access before expensive dependent work. Never treat mock coverage as live evidence.

Bind diagnostics to individual checks. A successful browser case and an unrun live case must coexist. Preserve authorized scope, original obligation, owner, reason and recheck condition on deferral. Verify zero repeated requests on unchanged authorization. Keep reasoning in skills and validate IDs, evidence and transitions in Python.

### Integrate a bounded planning advisor into skills

Use discoveries to improve remaining work. Reuse audit findings, decisions, task results and guarded commands.

- [ ] On material evidence compare continuing, simplifying and revising. Cite requirement, evidence, affected tasks, invalidations, expected benefit and stop condition.
- [ ] Choose continue, amend, expand, replan or escalate. Require independent semantic review for material changes. Never self-invoke or self-approve.
- [ ] Test transferring regression findings to related tasks, unchanged facts, sleep recovery and stopping at verified completion.

**Implementation and dependencies**

Depends on [#7](https://github.com/KMerdan/pyramid-task/issues/7), [#8](https://github.com/KMerdan/pyramid-task/issues/8) and [#12](https://github.com/KMerdan/pyramid-task/issues/12). Reuse Advise for recommendations, Plan for revision, fresh Check for independent review and Execute for implementation. Keep the current four selections and model receipts. Never silently reroute a missing model. Preserve the legacy path.

Trigger on disproved assumptions, cross-task discoveries, invalid gates or repeated failure with new observations. Batch overlapping findings at safe boundaries. Review critical baseline threats before dependent work. A routine success, unchanged gate or sleep recovery adds zero advisor calls.

Record advice, alternatives, disposition and later observed outcome against stable evidence. Retain rejected decisions for reversal checks. Do not let advice become its own evidence. Apply through existing guarded operations only.

### Migrate .pyramid storage with verified recovery and rollback

After the storage inventory, intent protection, knowledge views and advisor contracts stabilize, implement path indirection and explicit migration. Leave legacy projects readable until an authorized upgrade.

- [ ] Map logical project, intents, knowledge, runtime, evidence, history and views areas. Move only paths with demonstrated benefit. Maintain existing CLI, report, archive and renderer consumers.
- [ ] Dry run shows path mapping, format, affected references and space. Refuse unsupported formats, unsafe concurrent writes, active ownership conflicts and corrupt inputs before modifying source.
- [ ] Stage a recoverable copy, verify hashes, event order, history bindings, model receipts, audit claims and view equivalence before switching. Preserve original evidence bytes and a rollback snapshot.
- [ ] Inject interruptions before and after switch. Test retry, rollback without overwriting newer work, paused sessions, archive restore, and rejection by incompatible writers. Supply operator instructions for [#10](https://github.com/KMerdan/pyramid-task/issues/10).

### Verify convergence, readiness reporting and v5.0 migration

Replay anonymized Hana and local-first release scenarios with only the evidence available at each checkpoint.

- [ ] Report implementation, valid proof, compatibility and readiness separately. Show missing facts, deferrals and resume conditions in inspection and final reports.
- [ ] Exercise oscillation, scope creep, evidence erosion, interruption and repeated input. Measure active time, model usage, rework and human interventions.
- [ ] Document breaking changes, migration, legacy read support and rollback. Run repository validation and full suites.

**Implementation and dependencies**

Start replay fixtures with [#11](https://github.com/KMerdan/pyramid-task/issues/11). Final acceptance depends on [#7](https://github.com/KMerdan/pyramid-task/issues/7), [#8](https://github.com/KMerdan/pyramid-task/issues/8), [#9](https://github.com/KMerdan/pyramid-task/issues/9), [#12](https://github.com/KMerdan/pyramid-task/issues/12) and [#13](https://github.com/KMerdan/pyramid-task/issues/13). Run Hana, incompatible release history, same-ID drift, repeated evidence, A → B → A, stale views, sleep/resume and completed intent scenarios. Compare against the frozen baseline. Report actual active time, calls, token usage when available, rework and human requests. Mark missing measurements unknown.

Require zero unauthorized scope changes, duplicate applications, false passes or lost records. Confirm no model invocation on routine unchanged evidence. Verify JSON and Markdown agree. Publish migration and rollback instructions with [#13](https://github.com/KMerdan/pyramid-task/issues/13) and run both unit suites and repository validation. A release tag is a separate action.
