# Runtime Architecture

Pyramid separates deterministic state mechanics from agent reasoning. Skills decide how to gather evidence, choose work, and coordinate agents. Python validates contracts, derives state, and commits guarded mutations.

Demonstrable increments follow the same boundary. Creation and replanning reason from the current usable baseline to an ordered ladder of actor-visible outcomes. They encode each rung with existing outcome, audit, and typed-edge primitives. The runtime enforces those graph relations and audit transitions but does not add mutable increment state or reinterpret `wave` as delivery progress.

Plan refinement follows the same boundary. The `simplify` skill fact-checks and challenges a complete candidate, while `plan-review.schema.json` validates only the shape of its reasoning record. The review and its schema do not prove semantic claims, and candidate refinement does not mutate canonical state; changes to an existing graph still use replan preview and guarded application.

Intra-task helper delegation follows that boundary too. Skills decide when spare host capacity justifies a research or validation helper. `helper-job.schema.json` and `helper-result.schema.json` validate compact envelopes, but no runtime file stores helper lifecycle and no helper owns a graph mutation.

## Project records and optional local operations

![Pyramid Task 4.6 control flow and storage boundaries](images/pyramid-task-logical-workflow.svg)

The coordinator submits changes against the current graph context or the task or audit guard for the operation. Workers return evidence and proposed changes. The runtime checks those guards and preserves the event chain. A model's recommendation cannot grant permission to change a protected intent or remove a resource.

- **Project records.** The plan, state, handoffs, completion reports, proof files and dossiers participate in integrity checks. The append-only history keeps earlier decisions available to later intents. Use `inspect --knowledge NODE` for a bounded lookup when a handoff lacks a fact. Verify stale or conflicting sources before relying on them.
- **Generated views.** The graph, ready set, task pages and HTML visualization can be regenerated. Keep files in `.pyramid/reports/`, including proof artifacts, when rebuilding views.
- **Local coordination.** For enrolled projects the outer CLI refreshes a head-bound claim snapshot after successful mutations. A task lease, a consumer hold and an authorization to remove a resource are separate. Missing or stale records require reconciliation. Only the host acts on native resources after checking identity, consumers, authorization and exclusion.
- **Archive operations.** A successful outer intent switch can record a hint to review archives. A separate request or opted-in idle window can pack one eligible archive. Export retains the directory. Offload requires an exact preview, exclusive access and an independent verified backup. The runtime stages cold restores and records the transaction before switching generations.

[Operator guide](storage-4.6.md) · [Resource protocol](../plugins/pyramid-task/references/resource-claims.md) · [Identity contract](identity-contract.md) · [Corrective planning](../plugins/pyramid-task/references/corrective-planning.md)

## Project and worktree identity boundary

`inspect --identity` provides one read-only local identity contract shared by project principles (`#41`, `#44`) and per-user unfinished-work inventory (`#50`). `pyramid_identity.py` holds pure comparison rules (`decide`), `pyramid_identity_io.py` performs bounded read-only observation and lock-time guard confirmation (`confirm`), and `pyramid_worktree.py` shares Git common-dir and bidirectional worktree registration checks with `hosts/git_worktree.py`.

The trusted boundary is the real `ROOT/.pyramid` directory as published by `head.json`; symlinked metadata is refused (`metadata-redirected`), and uncommitted event writes are never exposed as verified revisions. Project policy binds only `identities.project` and committed `revision`, never per-user observation timestamps or paths, so missing or corrupt inventory files cannot affect policy enforcement. Divergent copies remain visible and separate, and ambiguous provenance surfaces for review instead of transferring ownership, granting waivers, or selecting a controlling policy. Existing V3 projects (including projects without `.pyramid/history`) and non-Git roots stay supported without altering canonical V3 formats. See [Project and worktree identity contract](identity-contract.md) ([简体中文](identity-contract.zh-CN.md)) for the full decision table and consumer boundaries.

## Private incremental inventory boundary

After a successful outer canonical project commit, `pyramid_schedule.dispatch_project` invokes `pyramid_inventory_io` to refresh one private per-project JSON shard (`pyramid-inventory-record-v1`, `authority: "reference_only"`, `freshness: "last_known"`) under `${XDG_STATE_HOME:-$HOME/.local/state}/pyramid-task/inventory-v1` (or `PYRAMID_INVENTORY_DIR`). Each shard embeds the verified live identity observation and summarizes current-plan unfinished `primary` executable tasks without storing checkpoints, evidence contents, secrets, or executable instructions. Storage unavailability, permission mismatches, or shard corruption never fail the canonical project command: they emit only a path-free warning to `stderr` and reconcile on the next successful commit or explicit `pyramid_inventory_io.refresh(project)`. See [Private incremental inventory store](private-inventory-store.md) ([简体中文](private-inventory-store.zh-CN.md)).

## Project rule authority boundary

Project rule authority separates candidate proposals (`rule_proposals`), append-only runtime records (`state.rules`, read exclusively via `inspect --rules [--full]` / `pyramid-rule-view-v1`), and explicit CLI approvals bound to a preview `rules_sha256` (`new-intent` and `replan`). Pure authority and revision rules live in `pyramid_rules.py` without importing `pyramid_core` or performing file I/O; bounded source document reads live in `pyramid_rule_io.py`. Unapproved sources — including undesignated project files, ADRs, plan decisions, execution results, and repeated suggestions — remain `observed` (with accepted intent text recorded as `established` at `intent` scope and digest-pinned owner-designated policy documents eligible for named-paragraph promotion). Editing, narrowing, downgrading, or retiring an `established` or `mandatory` rule requires explicit owner approval: a valid `--preview` exits `0` with `approval_required: true`, `without_approval: null`, and a fresh `rules_sha256`, whereas unapproved `--apply` (or malformed/stale proposals in either phase) exits `2` without mutating project files. Across `reset`, `new-intent`, and `restore`, complete revision chains for project- and component-scoped rules are preserved (preventing retired rules from resurrecting on archive restore while keeping intent-scoped rules confined to their intent). Existing V3 projects without rules omit `rules` entirely and preserve identical canonical outputs. See [Project rule authority contract](project-principles-authority.md) ([简体中文](project-principles-authority.zh-CN.md)).

## Stage dispatch and memory

The intent stores a host and four model selections. The coordinator invokes `models run` for substantive operations. The policy resolves the role from the operation and, for `work`, the node kind. Reads, claims, pauses and other bookkeeping use ordinary runtime commands. Dispatch starts a fresh Codex or Claude Code worker and checks the effective model. The coordinator owns file changes, proof collection and guarded lifecycle submissions.

The sequence below follows one routed implementation whose proof prerequisites are ready. The second dispatch starts inside the accepted update, after the project lock is released.

```mermaid
sequenceDiagram
    participant C as Coordinator
    participant R as Pyramid runtime
    participant M as Context builder
    participant E as Execute model
    participant K as Check model
    C->>R: Claim implementation node
    R-->>C: Task packet and mutation guard
    C->>R: Dispatch work with current observations
    R->>M: Build Execute packet for this node
    R->>E: Start selected worker with packet
    opt Required detail exists only in omitted background
        E-->>R: Request source, digest and one index or key
        R->>M: Verify reference and fit excerpt into original budget
        R->>E: Retry same model in a fresh session
    end
    E-->>R: Implementation result
    R-->>C: Output and model receipt
    C->>R: Submit implemented result and evidence
    R->>R: Validate and commit, release lock, check readiness
    R->>M: Build Check packet from committed evidence
    R->>K: Start selected auditor
    K-->>R: Audit candidate
    R-->>C: Candidate path and model receipt
    C->>R: Submit verdict with current guard and proof
```

- **Routing and authority.** `pyramid_model_policy.py` resolves the role. `pyramid_stage_dispatch.py` invokes the host adapter, checks freshness and obtains a receipt binding the output to its model, operation and project context. A mismatched model, stale guard or altered output prevents acceptance.
- **Memory.** `pyramid_stage_context.py` keeps the required contract and reserves references to background records before adding whole values in priority order. The default stage packet budget is 48 KiB. The caller’s explicit instructions and the output schema are additional. On a single recovery request, one array element or object member of up to 4,096 serialized UTF-8 bytes can be returned. Task evidence remains in canonical storage for later stages. Before a model change, `pyramid_open_findings.py` lists the worker notes and the unsubmitted Check results that the change retires. The report of a scan or direct audit takes the other results of the same version from this list.
- **On-demand evidence.** `inspect --knowledge NODE` uses `pyramid_knowledge.py` to read linked evidence, decisions, assumptions and recent node records from the V3 plan and state. It reports omitted records. This optional lookup is separate from the worker context packet and creates no persistent store.
- **Automatic Check.** `pyramid_stage_runner.py` claims each eligible node while producing an audit candidate. A successful audit rechecks waiting implementations. A host interruption leaves the implementation committed. `models pending-checks` first offers eligible direct or explicitly approved results for the current version. For automatic results it checks the exact packet that would be sent now. Each packet keeps its own candidate. `pyramid_audit_rules.py` decides for `audit`, every scan and the preview of a model change whether a result can be submitted. An unresolved diagnosed proof gap waits for an explicit Check with fresh evidence. Only the subsequent guarded audit can advance verification. [Routing contract](../plugins/pyramid-task/references/model-routing.md)
- **Check authorization.** `pyramid_check_holds.py` decides every Check send for direct audits and scans. It keeps one stop per `task.implemented` event, or per plan for a node without an implementation, outside the canonical graph. The stop separates a refusal from its cause. An authorization is spent before the send, and a marker written before each request turns an unknown outcome into a stop. `pyramid_check_legacy.py` finds the implementation or gate of a 5.3 stop in the current ledger and local archives. The answer is kept in `older-stops.json`, and a refusal stays where 5.3 looks for it.

### Which node versions a Check covers

`audit`, scans and the model change preview check both the receipt's audit guard and its `audited_sha256`. The latter records the audited node's state and implementation, the latest restore in the ledger and, for some kinds, direct neighbors outside the guard. A restore can replace the ledger without restoring working files. Even a 5.3 restore retires earlier pending results.

| Audited node | Versions covered by the guard | Additional neighbors in `audited_sha256` |
|---|---|---|
| Task (research, contract, implementation, integration or risk control) | The task itself | None |
| Gate (`audit`) | All nodes reached by following blocking edges, or the gate itself if there are none | None |
| Outcome, capability or work package | All direct and indirect contributors along incoming `contributes-to` edges, or the node itself if there are none | Direct blocking and `validated-by` targets outside the guard |
| Decision | The decision itself | Direct blocking and `validated-by` targets |
| Intent | Every primary node | Any direct blocking and `validated-by` targets outside the guard |

The blocking edges are `requires`, `contract-requires`, `integration-requires` and `validation-requires`. A `validated-by` edge alone never adds the validating gate to a task's or another gate's version. Each dependency and validating gate must pass its own Check. After a Git branch switch an unchanged task can keep its pass while a gate, outcome or intent covering changed work needs a new Check. A reopening that marks the task at risk changes the task itself.

5.3 receipts lack `audited_sha256`. A gate or a node with additional neighbors in the last column needs a new Check. Other receipts require proof from the guard and, where needed, the ledger and packet. While the binding still matches, the preview and Check reports show unsubmitted results that fail this proof as `refused`, including their findings.

## Current module boundaries

The [runtime navigation](runtime-navigation.md) maps behavior to its implementation and tests. Start with that row; expand to consumed dependencies instead of loading the full runtime and evidence history.

Pure state/topology/validation/packet rules consume explicit values. Task and plan commands compose those rules with a common storage/publication kernel. `pyramid_storage.py` owns locks, guarded canonical reads, state/event/head commits; `pyramid_publication.py` owns projections and graph-last publication. `pyramid_core.py` preserves public signatures and named clock/fault adapters; it has no domain implementation bodies or reverse imports from lower modules. Immutable TaskPorts/PlanPorts/QueryPorts preserve old seams without a generic transition registry.

Queries use concrete read owners. CLI options and named plan/task/query handlers retain parser and dispatch order; `pyramid.py` handles usage, output and the live process. History contracts and loaded-record models are pure; `pyramid_history.py` retains its independent append/fsync/head/pending/repair/Git protocol. Assurance contracts, freshness and explicit defaults are separate from opt-in footprint I/O; the compatibility clock entry preserves evaluation order.

`pyramid_observer.py` derives values from a loaded graph. `pyramid_visualizer.py` reads exact package-relative HTML/live resources and renders self-contained output. `pyramid_live.py` consumes validated publication. Schema, state, event, identity and serialized history contracts are unchanged.

The [4.2.1 qualification record](releases/4.2.1.md) summarizes executed frozen-source comparisons, retained tests, real process/fault evidence, package/browser/image checks and all twelve context cases. Static budgets are partly unmet; no measured agent productivity improvement is claimed. Source acceptance does not establish installed-host or release acceptance.

`pyramid_proof_analysis.py` projects declared producer families, write overlap,
current proof blockers and reuse through existing verification primitives. It
does not execute procedures or change contracts. The opt-in
`pyramid_dependencies.py` adapter owns filesystem snapshots and bounded optional
ast-grep execution on explicit request. Python is the default without executable
discovery; its stdlib lexer/AST and resolver return advisory facts with
unknowns. Rust file ownership follows a bounded tree of declared modules,
including inline declarations; supporting files participate in derived identity.
It abstains on ambiguous/re-exported ownership instead of inferring modules from
filenames. `pyramid_benchmark.py` scores independent hash-bound manifests. These
outputs have schemas but no canonical ledger, cache authority or scope-removal
permission. Normal inspect queries do not discover or launch an extractor.

```mermaid
flowchart LR
    K["Skills: reasoning and evidence"] --> CLI["CLI argument/output adapters"]
    CLI --> CMD["Task / plan / assurance commands"]
    CMD --> RULE["Pure state, validation, topology and result rules"]
    CMD --> STORE["Storage: locks, guarded reads, event/state/head"]
    CMD --> PUB["Publication: reports, projections, graph last"]
    PUB --> VALUE["Pure graph / packet / observer values"]
    PUB --> STORE
    CLI --> QUERY["Concrete query owners"]
    QUERY --> STORE
    QUERY --> HIST["History ledger + pure contracts/read model"]
    PUB --> HIST
    STORE --> VIEW["Validated graph publication"]
    VIEW --> LIVE["Live service and resource renderer"]
    FACADE["core legacy API + named clock/fault adapters"] --> CMD
    FACADE --> QUERY
```


The dependency direction is intentional:

- pure domain modules do not import `pyramid_core`;
- `pyramid_core` remains the compatibility facade; concrete storage/publication owners enforce the shared transaction boundary;
- the CLI translates arguments and errors but does not contain domain policy;
- live and static visualization consume validated projections, never partial canonical writes;
- the history module owns an independent append-only hash chain so reset and restore cannot roll cross-intent evidence backward;
- skills may coordinate sub-agents, while the runtime only returns deterministic scheduling facts.

The visualization runtime derives a disposable `observer` read model from the same validated graph projection. It summarizes intent, outcome gates, proof counts, active work, interventions, recommended action, and the selected-path hierarchy without adding mutable dashboard state. A separate compact history projection is derived from immutable chronicles for causal human reading. The browser renders the active semantics as its default landing view, offers the cross-intent History Observer beside it, and keeps raw graph topology as a technical drill-down.

## Development harness boundary (3.8.0)

`pyramid_verification.py` owns contract/reuse resolution, scoped fingerprints, observation validation, bounded content-addressed artifacts and generated guidance. It has no dependency on the transaction facade, model API, browser, process runner or scheduler. The facade owns publication under the existing project lock; skills choose, establish and run the project-fit procedures.

Canonical requirements are nested under existing evidence requirements in plan schema 2. Result/audit records retain runs, and report storage retains artifact bytes; there is no independently mutable harness ledger. Ordinary packets carry only the selected contracts. `inspect --harness` is read-only and captures pre-run fingerprints, setup blockers and current reusable references. No runtime query launches an application or installs tools.

Fingerprints bind declared source/fixture/environment files and the producer's criteria, requirements and procedure, not every consumer, global graph versions or timestamps. Consumers still need their own acceptance and composition proof. Shared run IDs bind observed content and are independent of artifact storage paths. Source inputs include matching dirty/untracked files. Rooted/specific proof-input overlap with evidence outputs, and repository-wide output globs, refuse capture. Whole-repository inputs may exclude dedicated evidence staging; amendment coverage excludes staging without treating it as covered source. Generated projections are excluded. An omitted dependency cannot be detected magically; planning must declare it. External process/DB identity and actual model visual review remain evidence-collection responsibilities.

The existing update/audit publication imports artifact bytes, updates state and event records, and publishes the canonical head. Ingestion errors clean up their own newly created blobs; interruptions after ingestion use the existing fail-closed head validation, not a second transaction protocol. Archive/reset/restore already retain or replace report storage, so proof shares those lifecycle boundaries. Restore does not assert current source identity; audit readiness and closure revalidate it. The Observer remains an event-driven view of recorded verification, not a working-tree monitor.

Line-coverage enforcement extends that boundary for schema-3 plans and repository `.pyramid-coverage.json` rules without altering project format V3 or state schema 1. `coverage --collect` is the only command that runs an approved coverage command; it commits a `coverage.collected` event (`pyramid-coverage-v1`), advances `graph_version`, and triggers the normal resource refresh boundary even when the recorded measurement fails. Read-only `coverage`, `inspect`, `lifecycle`, and final reports project `pyramid-coverage-status-v1`, keeping `current` eligibility separate from `historical` audit/closure verdicts. Exact integer ratio checks (`covered * 100 >= minimum * total`), non-empty full-project checks, clean JUnit execution, and bound project-file snapshots are enforced before any passing audit or formal closure. See [Coverage enforcement](coverage-enforcement.md).

Replan preserves implementation history but invalidates changed claims and their dependent closure in both old and new graphs. Relations are directional: a new incoming consumer does not change its provider, while new contributions change their parent. Valid recorded 4.0 runs may receive explicit per-run compatibility bindings only during guarded replan, after checking intact legacy identity, unchanged producer contract, inputs and artifacts. Historical runs are never rewritten. Optional binding metadata stays in existing state, not a new ledger; older runtimes must not be assumed compatible with it. Schema-1 adoption is a guarded replan, not an installation side effect. Project format V3 and state schema 1 remain unchanged; plan schema 2 prevents older runtimes from silently dropping enforcement.

## Bounded change and observation boundary (4.1 candidate)

Agents copy the current candidate and edit affected stable IDs/fields rather than redrafting unrelated contracts. The runtime still validates, recomputes and publishes the complete state under the existing lock. Ready/Markdown projections skip byte-identical writes; changed projections publish with atomic replacement, and the graph remains the last publication. Its current timestamp normally changes, so it is not a write-free cache. Canonical writes and event/history semantics are unchanged.

Procedure source and invocation authority have distinct identities. The host passes a current guard as data and the runtime validates it; renewal does not require rebaking source literals. Current source fingerprints, helper snapshot reconciliation and external permissions remain independently enforced. The on-demand operational-language reference clarifies decisions without a parser, new state, universal runner or automatic acceptance.

`inspect --footprint` calls an optional metadata walker in `pyramid_assurance.py`, separate from its pure assurance rules. It scans at most 10,000 entries by default (explicit maximum 100,000), never follows symlinks, excludes reported dependency/metadata directories and exposes at most 100 detail rows. Totals are logical bytes, and capped/unreadable scans are partial. Classes come from declarations and current result/audit references, not file extensions. Unknown historical/handoff ownership is not deletion eligibility. Normal readiness/task queries do not invoke this walk, and no query cleans files.

`inspect --snapshot` (`pyramid_snapshot.py`, `pyramid_snapshot_io.py`, `schemas/snapshot.schema.json`) exposes a single coherent, allowlisted `pyramid-snapshot-v1` read for external read-only consumers, combining context, status, readiness, frontier, `reference_only` continuation, allowlisted evidence (`line_coverage` and proof freshness), bounded activity summary, independent `revisions`, and a verifiable incremental event cursor (`--after`, up to 50 events, 65,536-byte UTF-8 response cap). Reads never mutate project files, launch workers, or run coverage commands, and fail closed (`retry`, `stale`, `unsupported`) rather than mixing contexts or downgrading unsupported gates. See [Observation snapshot](observation-snapshot.md) ([简体中文](observation-snapshot.zh-CN.md)).

## Amendment and output boundaries

`pyramid_amendment.py` prepares a strict additive candidate without persistence. The transaction facade checks ownership/lease, exact existing files, concurrent write scopes, brownfield asset mapping and schema-2 proof-input coverage before any write. Preview binds the proposal, actor and canonical context; apply validates again under the project lock, retains ownership and publishes a `task.amended` event with a fresh task guard. Only write/context additions are permitted. Semantic acceptance, procedure, dependency or authority changes remain replans.

Amendment coverage and input capture share one matcher in `pyramid_verification.py`, including recursive globs, resolved reuse and evidence-output exclusions. Missing future setup may block proof collection without blocking an already-covered amendment. No amendment silently broadens verification inputs. An unchanged contract/fingerprint need not lose valid proof because of a graph revision; subsequent source edits still invalidate it. The agent must review procedural sufficiency, which file coverage alone cannot establish.

`pyramid_output.py` is a CLI-only projection after the normal runtime operation, enabled by default (also selectable with `--compact`). It replaces event snapshots with an explicit reference while retaining payloads. For update it omits static task/harness fields only when the packet and event identify the same committed context; an intervening mutation returns a full packet. Failures, warnings, invalidations, dependencies, ownership, capture pointers and guards remain available. Take/resume retain complete contracts. `--full` restores the original complete command response when needed; Python APIs and canonical records remain unchanged. No second compact state is persisted, and no hook is needed to select this default.

Skills select only the references needed for the current decision. Candidate refinement remains required, but generic repeated review, full-graph reloads on task updates and full replans for eligible amendments are avoided. Context-size tests do not assert end-to-end model token savings.

## Usage measurement boundary (4.0.0)

`pyramid_usage.py` observes the CLI boundary, not graph transitions or skill execution. It maintains a separate user-local SQLite database of daily aggregate counters. One short transaction records invocation before dispatch; another records exit outcome, elapsed milliseconds and emitted JSON bytes. No transaction is held while project work runs. Unfinished invocations remain visible after hard termination, and SQLite transactions serialize concurrent processes without read/modify/write races. Lock waits are bounded; storage failures warn but never invalidate successful project work.

`inspect --usage` reads this database without project access, initialization or self-counting. It lists the current command catalog, retains older recorded commands and optionally breaks down modes, versions and output format. The data contains no project identity or raw arguments and has no relationship to canonical evidence, mutation guards, closure or retirement. Collection is local and best-effort, requires an authorized writable directory, and can be disabled. Internal Python API calls and agent-only skills remain outside its coverage. This is a usage diagnostic, not an assurance audit or a model-token profiler.

## Model activity and attempt provenance boundary

`pyramid_model_activity.py` stores local worker attempts (`request`, `context_retry`, `repair`) in `model-activity.sqlite3` alongside `usage.sqlite3`, while `pyramid_model_receipts.py` attaches an optional `attempt` reference (`pyramid-attempt-ref-v1`) to `model-run.schema.json` after recording an actual run. `models activity --project ROOT [--unbound] --json` and `pyramid_activity.activity_summary(paths, plan, state)` expose a lock-free, write-free `pyramid-model-activity-v1` summary capped at 50 attempts and 50 accepted results without persisting prompts, answers, or account details. Disabling collection (`PYRAMID_USAGE=off`) or encountering an unavailable storage directory never alters routing or task execution; legacy receipts without an attempt identity remain explicitly `unlinked`, and optional `PYRAMID_TEXT_ESTIMATES=on` estimates (`utf8_bytes_div_4`) are heuristics rather than measured usage. See [Model activity and provenance](model-activity-provenance.md) ([简体中文](model-activity-provenance.zh-CN.md)).

## Supported project boundary (4.0.0)

Only project format V3 is supported for existing-project operations and restore sources. Legacy migration commands, helpers and `new-intent` migration branches have been removed. Validation reports a missing manifest as unsupported, and the project lock boundary rejects it before mutation. Restore checks the source format before archiving or replacing the current project. Previously migrated V3 records keep their immutable provenance and assurance obligations; plan schemas 1 and 2 are independent of the project format and remain supported.

## Cross-intent history boundary

Per-plan events explain mutation order inside one active or archived graph. They do not by themselves provide a stable project narrative or a Git provenance claim. `pyramid_history.py` therefore owns a separate append-only ledger:

```mermaid
flowchart LR
    START["Intent start\nplan + source snapshot"] --> EVENTS["Plan events and task evidence"]
    EVENTS --> CLOSE["Completed or archived chronicle"]
    CLOSE --> HUMAN["History Observer\nwhy, path, turning points, ending"]
    CLOSE --> REPLAY["Replay context\nplans, bindings, checks, limits"]
    COMMIT["Clean descendant Git commit"] --> BIND["Immutable code binding"]
    CLOSE --> BIND
    BIND --> REPLAY
```

The chronicle copies the historical start and end contracts required for later interpretation; it does not copy historical nodes into the current graph. A later code binding appends evidence instead of mutating the closed chronicle. Each append is prepared in a recoverable transaction, then atomically publishes the immutable record and hash-linked head before rebuilding the disposable index. A pending transaction blocks mixed-state reads and can only be completed by deterministic repair. Generated indexes and dashboard summaries remain disposable projections. Read-only `history` queries (including `--doctor`, `--intent`, `--path`, `--commit`, and `--replay`) never create missing roots, `.pyramid/`, or `.pyramid/lock` files; see [Read-only history queries](history-read-only.md) ([简体中文](history-read-only.zh-CN.md)).

## Planning and delivery boundary

Planning has four separate dimensions:

| Dimension | Meaning | Canonical representation |
| --- | --- | --- |
| Level | Distance from the final intent | `node.level` |
| Wave | Earliest safe execution time | `node.wave` |
| Parallel batch | Current conflict-safe concurrency | Derived read-only projection |
| Demonstrable increment | Accepted actor-visible project state | Outcome plus `validated-by` audit gate |

The increment ladder is recorded in a selected-path decision and normally forms a cumulative outcome chain: each earlier increment contributes to the next and the final increment contributes to the intent. Each later gate depends on the previous verified increment outcome and repeats or otherwise establishes earlier observable scenarios against the current candidate. A separate final gate is needed only for additional direct intent branches or distinct release-level composition evidence. This structure keeps the plan backward-compatible while ensuring a delivery cycle ends at evidence, not at an arbitrary scheduler boundary.

`pyramid_parallel.py` is read-only. Its output is a disposable projection validated by `parallel-frontier.schema.json`; it is never written into canonical plan or state. A `PARALLEL-W…` ID deterministically correlates one derived plan/wave/task grouping, but it is not canonical identity, history, or a concurrency guard.

## Why not split everything at once

`pyramid_core.py` accumulated storage, validation, projection, query, and lifecycle responsibilities. A big-bang rewrite would create high regression risk in graph history, locks, lifecycle transitions, and serialized contracts. New behavior should land behind pure functions first, then existing functions can move without changing their public signatures.

## Incremental extraction sequence

1. **Graph primitives** — node lookup, typed edges, blockers, and availability. Extracted to `pyramid_graph.py`.
2. **Derived scheduling** — conflict and parallel-frontier analysis. Isolated in `pyramid_parallel.py`.
3. **Storage and publication** — paths, JSON loading, locks, atomic commits, head validation, and event writes.
4. **Projection** — graph, ready index, Markdown, archive, and browser payload compilation.
5. **Task lifecycle** — take, update, pause, resume, audit, and scoped guards.
6. **Topology lifecycle** — create, replan, expand, reset, restore, and new-intent transitions.
7. **Queries** — inspect, diff, readiness, and closure views.

Each extraction should preserve the compatibility imports from `pyramid_core.py`, add focused tests around the moved boundary, and avoid serialized changes unless a published schema is updated.

The completed extraction covers pure validation/state/topology/packet rules,
shared storage and publication, task and plan operations, queries and CLI,
history contracts/read models, assurance and the observer/resource renderer.
The [runtime navigation](runtime-navigation.md) maps these boundaries to checks;
the [4.2.1 release record](releases/4.2.1.md) states measured limits. Stage plans,
canonical state and full experimental traces remain development evidence rather
than installed skill context. The core facade delegates to concrete owners;
lower modules do not import it and no second transaction framework is added.

## Parallel orchestration boundary

The runtime answers “which current tasks are safe together?” using only current canonical and assurance state. It does not spawn agents or manage worktrees. One coordinator keeps the only mutable `.pyramid` root; executors work in isolated code worktrees and return patches for verified, sequential integration. The orchestration skill:

1. validates the project;
2. requests a derived group for the available slots;
3. claims tasks centrally and assigns exact packets to isolated executors;
4. verifies and integrates scoped patches before canonical task updates;
5. stops cleanly on unexpected overlap or drift;
6. refreshes shared inspections at the effective boundary required by audit freshness;
7. independently audits tasks and rejoins through the saved common gate;
8. recomputes the next frontier.

This keeps host-specific concurrency outside canonical state while retaining deterministic, testable safety decisions.

## Intra-task helper boundary

Task-level and intra-task parallelism are deliberately separate:

| Layer | Derived by | Unit | State |
| --- | --- | --- | --- |
| Graph-task batch | Deterministic runtime | Independently auditable task | Disposable `parallel-frontier` projection |
| Intra-task helper | Host coordinator reasoning | Read-only question against one snapshot | Ephemeral job/result envelope |

The coordinator reserves graph workers first, then assigns remaining slots to helpers. Preflight helpers read an immutable base and rejoin before relevant design decisions. Candidate helpers run review or validation against an isolated frozen candidate. A result from any other snapshot is stale and cannot become final evidence. Helpers never edit source, mutate `.pyramid`, spawn untracked agents, or publish/deploy.
