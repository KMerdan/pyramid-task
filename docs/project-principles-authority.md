# Project rule authority, revision, and retirement contract

[简体中文](project-principles-authority.zh-CN.md) · [Identity contract](identity-contract.md) · [Architecture](architecture.md) · [Runtime navigation](runtime-navigation.md)

Pyramid Task separates **proposals**, **committed rule records**, and **owner approval** so that model outputs, plan decisions, or unapproved project documents can never silently invent, weaken, or delete mandatory project rules. `authority` and `scope` are independent fields: an approved rule can be `mandatory` at `intent`, `component`, or `project` scope.

## Three separate concepts

| Concept | Where it lives | Who writes it |
| --- | --- | --- |
| Proposal (`rule_proposals`) | Optional top-level field in a candidate plan | Planning model or coordinator. A proposal is only a request and grants zero authority |
| Record (`state.rules`) | Optional append-only revision list in `state.json` (absent when no rules exist) | Runtime only. Always read rules via `inspect --rules [--full]` (`pyramid-rule-view-v1`), never by reading `state.rules` directly |
| Approval | CLI approval flags bound to the preview's `rules_sha256` | Coordinator, only after explicit owner agreement |

This contract does not bump plan schema version and adds no new canonical file, event type, or history record type.

## Source-to-authority decision table

| Source | Can an agent write this text without the owner? | Without rule approval | After owner approves `rules_sha256` |
| --- | --- | --- | --- |
| `intent`: verbatim constraints, non-goals, or statement from the accepted intent (`location` must be `statement`, `constraints`, or `non_goals`) | Drafted by planner and submitted by coordinator; later edits require `--allow-intent-change` | `established` (narrowed to `scope.level: "intent"`) **only when `statement` matches the quoted intent text verbatim and `counterexamples` is empty**; paraphrasing `statement` or adding `counterexamples` yields `observed` | Up to requested `authority` and `scope` |
| `document`: undesignated project file (including ADRs) | Yes — an execution task can edit and commit it | `observed` | Same as above |
| `document`: owner-designated policy file whose SHA-256 matches designation | No — changing one byte invalidates designation | Authorizes **only** verbatim entries named by `RULE-ID` within the designation's **authority and scope ceilings**: matching statement and exact matching exceptions (`counterexamples`) yield `established`; matching obligation as well yields `mandatory` (capped at `established` if the policy itself was approved only as `established`). Everything else (unnamed text, truncated fragments, unlabeled mentions of `RULE-ID`, mismatched exceptions, out-of-scope components/paths) yields `observed` | Same as above |
| `owner`: paraphrased owner statement | Yes — a model may misquote | `observed` with unresolved confirmation question | Same as above |
| `observation`: code conventions, tests, findings, execution/audit results, model suggestions, plan or baseline decisions, constraints from earlier intents, repeated suggestions | Yes | `observed` | Same as above |
| `--actor`, `decision.maker`, or approval text inside a proposal | Yes | No effect | No effect |

### Designating and reading policy documents

Submit a `"policy": true` proposal with `source.kind: "document"` and `authority` set to `"established"` or `"mandatory"`, then approve its preview hash; the runtime pins that file's SHA-256 digest. A `"policy": true` proposal with `authority: "observed"` is rejected in both preview and apply (`exit 2`, `policy needs established or mandatory`). Any subsequent file edit invalidates the designation until re-designated.

| Policy-file syntax | Meaning |
| --- | --- |
| `RULE-ID: <statement>` | The rule statement itself. Must appear **exactly once** for that ID |
| `RULE-ID <label>: <obligation>` | Verification obligation. Allowed labels (case-insensitive): `evidence`, `obligation`, `verification`, `verification obligation`, `证据`, `义务`, `验证`, `验证义务`. Multiple matching passages are joined in order with spaces into one obligation |
| `RULE-ID <label>: <exception>` | Exception / counterexample. Allowed labels (case-insensitive): `exception`, `exceptions`, `counterexample`, `counterexamples`, `例外`, `反例`. The proposal's `counterexamples` list must match the file's exceptions **exactly** (neither adding nor omitting any) |

Policy-file parsing and ceiling rules:

- **Complete paragraphs or list items only**: headings, fenced or indented code blocks, HTML comments, and blockquotes never count as rule statements.
- **Indented continuations**: indented lines beneath a list item belong to that item (for example a nested `"except during preview"` becomes part of the item text and causes a mismatch against an un-exempted proposal). Nested items starting with the same `RULE-ID` are evaluated separately.
- **Every mention of `RULE-ID` in paragraphs or list items**: any paragraph or list item — including blockquotes and tables — that mentions `RULE-ID` anywhere must use one of the three allowed forms above; otherwise the runtime cannot tell how that passage modifies the rule and disables automatic policy authorization for it (`observed`), for example `RULE-X status: rejected`, `Exception to RULE-X: ...`, `RULE-Y: Replaces RULE-X`, or `> RULE-X was never agreed`. Mentions inside headings, code blocks, and HTML comments do not affect authorization.
- **Authority and scope ceilings & multiple designations**: both the designated policy's `authority` and `scope` are upper bounds. A policy file approved only as `established` authorizes its rules up to `established` at most (never `mandatory`). Requesting a higher `scope.level` narrows to `intent` (when components/paths still fit); requesting components or paths outside the designated scope yields `observed`. When the same file has multiple designations, the runtime prefers one whose scope covers the request first, then the highest `authority`.
- **Retiring a designation**: retiring a `"policy": true` rule does not retire rules already recorded under it; those rules must be handled individually.

#### Positive and negative examples (policy document & `intent` quote)

```markdown
- RULE-RUNNER-CLOSED: Never bypass the batch check.
- RULE-RUNNER-CLOSED evidence: Run the batch job with the editor closed.
- RULE-RUNNER-CLOSED exception: Local dry-run preview
```

- **Positive (policy)**: proposing `RULE-RUNNER-CLOSED` with exact `statement`, exact `obligation` (matched by `evidence` / `证据` / `验证义务` etc.), exact `counterexamples: ["Local dry-run preview"]`, and scope within a `mandatory` designation's paths yields `mandatory` without extra approval (or caps at `established` if the policy was designated as `established`).
- **Negative (policy)**: quoting a truncated fragment (`"bypass the batch check."`), citing an example inside a fenced code block, omitting or inventing `counterexamples`, naming a path outside the designated scope, or having any unlabeled mention of `RULE-ID` in another paragraph/blockquote/table (`RULE-X status: rejected`, `Exception to RULE-X: ...`, `RULE-Y: Replaces RULE-X`) all stay `observed`. Submitting `"policy": true` with `authority: "observed"` is rejected (`exit 2`).
- **Positive (`intent`)**: copying an accepted `intent.constraints` entry verbatim into both `source.quote` and `statement` with no `counterexamples` yields `established` (`scope.level: "intent"`).
- **Negative (`intent`)**: paraphrasing `statement` or adding self-invented `counterexamples` downgrades an `intent` proposal to `observed`.

- **Unapproved scope narrowing**: without approval (and without a valid designated-policy match), scope is always narrowed to `intent`. Achieving `mandatory` requires approval covering both `statement` and `obligation`.
- **Intent-only constraints**: a constraint limited to the current intent records `authority: "mandatory"` + `scope.level: "intent"` when approval covers both statement and obligation, and `authority: "established"` + `scope.level: "intent"` otherwise.

## Proposal fields and strict validation

Each entry in `rule_proposals` is a closed JSON object (at most 50 entries per submission):

- `id`: uppercase stable identifier matching `RULE-...` (unique within one submission)
- `action`: `"record"`, `"revise"`, or `"retire"`
- `base_revision`: current revision the proposal targets (`0` for `"record"`)
- `statement`, `reason`: non-empty strings (for `"retire"`, only `id`, `action`, `base_revision`, `source`, `decision`, `reason`, and optional `replaced_by` are required)
- `source`: `{kind, location, quote}` where `kind` is `owner` | `intent` | `document` | `observation`. For `document`, `location` must be a project-relative path outside `.pyramid/`, `docs/tasks/`, and `.git/`. For `intent`, `location` must be `statement`, `constraints`, or `non_goals`. Quote any broader-applicability wording directly inside `source.quote` so the owner sees it in preview.
- `decision`: `{maker, basis}` — the proposer's attribution only; never grants approval
- `scope`: `{level, components, paths}` where `level` is `intent` | `component` | `project` (`component` requires at least one entry in `components` or `paths`; `scope` has no `grant` field)
- `authority`: `"observed"` | `"established"` | `"mandatory"` (`obligation` is required for `"mandatory"` and states what evidence proves compliance)
- Optional fields: `counterexamples`, `conflicts_with`, `policy`, `replaced_by`

Unknown proposal fields (such as `approved_by`, `authorization`, `status`, `exception`, or `scope.grant`) reject the entire candidate plan with exit code `2` in both preview and apply.

## Commands and runnable workflow

`create` and `reset` do **not** accept rule approval flags and therefore never elevate authority. To establish a mandatory rule on the initial plan, use `new-intent --preview` followed by `new-intent --apply` with both bound hashes. Approving a new intent (`--approved-new-intent-sha256`) does **not** approve its rule proposals; without `--approved-rules-sha256`, proposals are evaluated under `without_approval`.

Replace `/path/to/...`, `OWNER`, `REF`, `INTENT_HASH`, `INITIAL_RULES_HASH`, and `REPLAN_RULES_HASH` with concrete local values. When revising or retiring a rule via `replan`, use a **separate revised proposal plan file** and the **new `rules_sha256` from that `replan --preview`** (never reuse the initial plan file or an older preview hash):

```bash
# 1. Preview the initial plan containing rule_proposals (works with or without an active plan)
python3 plugins/pyramid-task/scripts/pyramid.py new-intent \
  --project /path/to/project --plan /path/to/initial-plan.json \
  --actor coordinator --reason "Adopt project rule" --preview --json

# 2. Apply the initial plan with owner approval bound to both preview hashes
python3 plugins/pyramid-task/scripts/pyramid.py new-intent \
  --project /path/to/project --plan /path/to/initial-plan.json \
  --actor coordinator --reason "Adopt project rule" --apply \
  --approved-by OWNER --approval-reference REF \
  --approved-new-intent-sha256 INTENT_HASH \
  --approved-rules-sha256 INITIAL_RULES_HASH --json

# 3. Preview a rule revision or retirement using a revised plan file (exits 0 with a new rules_sha256)
python3 plugins/pyramid-task/scripts/pyramid.py replan \
  --project /path/to/project --plan /path/to/replan-revision.json \
  --actor coordinator --reason "Revise rule" --preview --json

# 4. Apply that revision with owner approval bound to the replan preview's REPLAN_RULES_HASH
python3 plugins/pyramid-task/scripts/pyramid.py replan \
  --project /path/to/project --plan /path/to/replan-revision.json \
  --actor coordinator --reason "Revise rule" --apply \
  --approved-by OWNER --approval-reference REF \
  --approved-rules-sha256 REPLAN_RULES_HASH --json

# 5. Read committed rules (default current revisions; --full includes prior history)
python3 plugins/pyramid-task/scripts/pyramid.py inspect \
  --project /path/to/project --rules --json
python3 plugins/pyramid-task/scripts/pyramid.py inspect \
  --project /path/to/project --rules --full --json
```

### Preview `rules` object and `without_approval` shapes

`replan --preview` includes a `rules` object (`changes`, `unchanged`, `approval_required`, `rules_sha256`, with no `carried` field) only when the merged plan has non-empty `rule_proposals`. `new-intent --preview` includes `rules` (`changes`, `unchanged`, `carried`, `approval_required`, `rules_sha256`, where `carried` may be `[]`) when the candidate has non-empty `rule_proposals` or the project has rules to carry forward. Each item in `rules.changes[]` carries `id`, `action`, `from_revision`, `to_revision`, `current`, `record` (with `source.verified`), `needs_approval`, and `without_approval`.

`rules.changes[].without_approval` has **exactly three** public JSON shapes:

| `without_approval` value | Meaning if applied without `--approved-rules-sha256` |
| --- | --- |
| `null` | Whole submission is refused (`rules.approval_required: true`). A valid `--preview` still exits `0` and emits `rules_sha256` so the owner can review before approving; unapproved `--apply` exits `2` without mutating files |
| `{"unchanged": "<reason>"}` | Keeps the current revision unchanged (for example `same-proposal`, `same-source`, or `earlier-source`); applying with matching approval records the new revision |
| `{"authority": ..., "scope": ..., "unresolved": [...]}` | Records the rule at the downgraded `authority`/`scope` along with unresolved confirmation questions |

Directly idempotent proposals that produce no pending change at all are reported separately under `rules.unchanged[]` (`{id, revision, reason}`) and are distinct from `changes[].without_approval: {"unchanged": ...}`. When no change has `needs_approval: true`, `rules_sha256` is `null`.

**Scope of one approval**: passing `--approved-rules-sha256` approves **every** entry in `rules.changes[]` with `needs_approval: true` — including entries whose `without_approval` is `{"unchanged": "..."}`, even when top-level `rules.approval_required` is `false`. Always present both `current` and `record` for every `needs_approval: true` entry to the owner; if the owner declines any item, remove it from the plan and re-preview before applying.

## Ordered change, conflict, replacement, and retirement rules

The runtime evaluates each proposal in a fixed order:

1. **Idempotent repeat (`same-proposal`)**: exact match with any previously stored revision's proposal leaves the rule unchanged (checked before stale-revision checks and without re-reading the source, so retaining an old proposal in a plan never creates spurious revisions; if the latest revision still has a pending `requested` upgrade, preview lists it in `changes[]` with `without_approval: {"unchanged": "same-proposal"}` so matching approval can promote it).
2. **Same or earlier source (`same-source`, `earlier-source`)**: for the same rule ID, citing the current active revision's source place (`same-source`, regardless of edits elsewhere in the file) or an earlier revision's source place (`earlier-source`) with no approval keeps the rule unchanged (re-reading an older file never rolls back or resurrects a rule; if `base_revision` is stale, returns unchanged immediately; if fields differ, preview reports `needs_approval: true` and `without_approval: {"unchanged": "same-source" | "earlier-source"}` unless restated by a named policy-file paragraph).
3. **Duplicate under another ID (`duplicate-of:RULE-...`)**: when creating a new rule (`current` is absent), if another active rule already cites the same `(kind, location, quote, policy)` source place, no duplicate is created.
4. **Stale base (`base_revision` mismatch)**: rejected in both preview and apply (`exit 2`).
5. **Active `observed` rule / already retired**: an active `observed` rule may be revised or retired without owner approval; a `retire` targeting an already-retired rule is a no-op (`already-retired`) under `rules.unchanged[]`.
6. **Active `established` or `mandatory` rule**: any revision, retirement, scope narrowing, or authority downgrade requires owner approval — with the sole exception of a rule already authorized by a policy file whose new SHA-256 has been designated, with named paragraphs for statement, obligation, and exceptions, and unchanged `authority` and `scope`.

Additional invariants:

- **Omission is not deletion**: omitting an earlier proposal from a later plan never deletes or retires the rule.
- **Replacement**: either submit an approved `revise` (keeping the old source in the earlier revision) or record a new rule and `retire` the old one with `replaced_by`.
- **Conflict preservation (`conflicts_with`)**: both rules and both sources remain preserved; higher authority takes precedence (`controlling`), equal authority is surfaced as unresolved (`controlling: null` with a `question`), and declaring a conflict never weakens an existing rule. `retire` copies existing `conflicts_with` without re-checking those IDs (since a conflicting rule may already be retired or not carried).
- **No waiver path**: exceptions and waivers are outside this contract.

## Two-phase rejections vs. non-fatal downgrades

All rejections exit `2` with `{"ok": false, "error": "..."}` and leave every project file byte-identical, separated into two distinct phases:

### 1. Rejected in BOTH `--preview` and `--apply` (exit `2`)

| Rejected condition | Error substring |
| --- | --- |
| Malformed proposal, unknown field, duplicate ID in one submission, or `"policy": true` with `authority: "observed"` | `rule_proposals[` (`policy needs established or mandatory`) |
| Stale `base_revision` (not answered by idempotency) | `is based on revision` |
| `conflicts_with` or `replaced_by` names an unknown or retired rule | `names unknown rule` / `names retired rule` |

### 2. Valid `--preview` exits `0` (`approval_required: true`, `without_approval: null`, `rules_sha256`), rejected ONLY on `--apply` (exit `2`)

| Rejected condition on `--apply` | Error substring |
| --- | --- |
| Unapproved edit, narrowing, downgrade, or retirement of `established`/`mandatory` | `needs the owner's approval` (lists both active and proposed sources) |
| Incomplete approval flags | `requires --approved-by, --approval-reference and --approved-rules-sha256` |
| Approval hash mismatch (including stale hash) or no approvable rule changes | `Approved rules hash does not match` |
| Approver is the same identity as `--actor` | `cannot approve` |
| Approval reference points into `.pyramid/`, `docs/tasks/`, or a plan node | `approval reference` |
| Serialized rule record fails post-write validation (for example empty `--actor`) | `Rules cannot be recorded` |
| Another process changed rules before archive/apply on `reset`, `new-intent`, or `restore` | `Project rules changed during this command` |
| Project and archive hold divergent rule histories for the same ID on `restore` | `has one history in this project and another in the archive` |

**Non-fatal downgrades**: when a cited file or quote cannot be verified (`source-unverified`), or requested authority/scope lacks approval (`authority-not-approved`, `scope-not-approved`), the runtime downgrades the record to `observed` (or narrows scope) and records an unresolved question rather than invalidating the whole plan.

## Lifecycle boundaries, legacy V3 compatibility, and runtime limits

| Commands | Reads rules | Writes rules |
| --- | --- | --- |
| `create`, `replan` | Yes | When proposals are present |
| `new-intent`, `reset` | Yes | When proposals are present, plus carries forward non-intent revision chains |
| `restore` | Yes (verified current project rules) | Merges current and archived chains (no new revision, no re-read of source files) |
| `inspect --rules [--full]` | Yes | No (`authorization` uses `approval_reference` for owner grants) |
| `take`, `update`, `audit`, `close`, `reopen`, `archive`, `assess`, `impact`, `expand`, `amend`, `compile`, `storage` | No (preserves unchanged) | No |

- **Preservation across `reset`, `new-intent`, and `restore`**:
  - `reset` and `new-intent` carry forward the complete revision chains of rules that ever exceeded single-intent scope; intent-only rules stay in their archive and do not spill across intents.
  - `restore` treats the current project's verified rules as authoritative — preserving retirements, replacements, and authorized scope narrowings so restoring an older archive never resurrects retired or older revisions, while keeping the original archive and history chronicles intact.
  - If rules cannot be preserved safely (for example divergent histories between project and archive), the command fails with an explicit error and writes no partial state. Projects without rules retain original V3 behavior.
- Rules in task or audit results grant no authority. The Plan context includes durable candidates and their scope selectors before a target exists. Execute, Advise and Check contexts include applicable rules for the target and its dependencies, including automatic Check. A required rule travels in the core packet or stops dispatch on overflow. Restricted drafts signal `rules_withheld` without revealing the source or text. Routed receipts bind the rule packet digest.
- **Legacy projects without rules**: no `rules` field, warning, event payload change, or `new_intent_sha256` drift appears; outputs and canonical files remain identical to `571ac70`. `5.3.0` can read/write projects with rules without altering rule records, ignores `rule_proposals` (surfaced under `unrecorded` by `inspect --rules`), and does not preserve rules across its own `new-intent`, `reset`, or `restore`.
- **Runtime limits**: the runtime verifies quote presence, file digests, and preview hash binding, but cannot authenticate who spoke or interpret natural-language semantics. In particular, qualifiers in a policy document that do not name a `RULE-ID` (for example a separate paragraph stating "the rules above are suspended for now") cannot be detected automatically — the owner must review the full file before designating it, and whoever invokes the command is responsible for `--approval-reference`.

## Verification status

- **Documentation CLI smoke checks (isolated temporary project, `env -i`, `PYRAMID_USAGE=off`, `PYTHONDONTWRITEBYTECODE=1`, Python 3.12.13)**:
  - Verified `new-intent --preview` / `--apply`, `replan --preview` / `--apply` (including `replan` omitting `carried` and `new-intent` returning `carried`), `inspect --rules` / `--full`, unapproved `replan --apply` exiting `2` (`needs the owner's approval`) with `.pyramid/state.json` unchanged, `same-source` returning `without_approval: {"unchanged": "same-source"}`, and stale `base_revision` exiting `2` in `--preview`.
  - Verified policy-document and `intent` quote rules: `"policy": true` with `authority: "observed"` exits `2` (`policy needs established or mandatory`); an `established` policy designation caps a matching rule with obligation at `established` (even when `RULE-ID` also appears in a heading); a `mandatory` policy designation with exact named match (`证据` label + exact `exception` + within designated `paths`) yields `mandatory` (`needs_approval: false`); truncated fragments, fenced code blocks, unknown labels (`status: rejected`), unlabeled mentions in blockquotes (`> Note: RULE-MENTION was never agreed.`), omitted exceptions, and out-of-scope paths all stay `observed`; verbatim `intent` constraints with empty `counterexamples` yield `established` while paraphrased/exempted `intent` proposals stay `observed`.
- **Pending independent verification**: full source-to-authority matrix, policy-document invalidation on edit, `earlier-source` and conflict preservation, `reset`/`new-intent`/`restore` rule preservation, dual-version legacy V3 compatibility comparisons, and repository-wide `make check` remain pending independent verification.

## Project enrollment and recovery

The first publication of rule records also commits their SHA-256 digest in the V3 project manifest. The ordinary head binds the manifest and the records independently. A missing ledger in an enrolled project fails validation. An older V3 project without the marker remains readable. The next publication of its rules enrolls it. The digest detects omissions and substitutions while the manifest is intact. It cannot detect a rewrite of every local record by someone with filesystem access or the loss of both records and marker.

The rule approval digest includes the native checkout directory identity. Copied projects cannot replay a preview for another checkout. A policy update that changes an execution probe or grants exception permission requires direct owner approval. A designation alone cannot authorize either.

A rule-bearing creation, replan, reset or restore runs under the project lock. Publication saves short-lived undo data in `.pyramid/rule-publication.pending.json` before changing plan files. A switch reuses its committed archive for recovery. The atomic head replacement commits the new generation. After interruption, `inspect --rules` reports the incomplete publication without writing. Use `validate` on the original project to roll back unpublished changes or retain the already committed head. Then use `compile` to regenerate disposable views if needed. Keep the project and its archive together if recovery reports an inconsistency. The local recovery protocol assumes cooperative writers and atomic replacement on the project filesystem.

### Scoped inspection

`inspect --project ROOT --rules NODE --json` follows the selected node's required and contributing work. The compact response contains up to 64 current matches, 64 historic decisions and 64 blockers with independent omission counts. Request `--full` for the complete answer. A missing change list stays explicit. Current applicability depends on the last revision of each live rule. The resolver never searches the archive or per-user inventory. Reading and validating the underlying V3 ledger still costs time proportional to its serialized history.

An authorized scope can match any of the named requirements, workstreams, node IDs or affected assets. Path selectors match planned writes, required input paths or changed files. A task also snapshots watched inputs on claim and compares them on submission. This catches an edit outside a declared documentation scope, even when the worker omits it. Concurrent edits inside the watched scope can conservatively trigger review. A targeted snapshot reads at most 4,096 entries and 64 MiB per rule. Missing, redirected or oversized input coverage is reported separately from passing evidence. The input digest includes the native project identity, current rule revision, task contract, latest implementation and relevant input bytes. Unrelated path edits keep the same digest.

## Verification and evidence freshness

An owner can approve an exact `python-unittest-v1` probe and explicitly permit exceptions when authorizing a mandatory rule. A policy paragraph alone cannot grant either permission. The coordinator runs the approved targets against integrated inputs using `probe --node NODE --rule RULE-ID` and the returned execution approval digest. See the [rule workflow](../plugins/pyramid-task/references/project-rules.md) for commands and recovery.

The runtime checks the project, intent, task, controlling revision, source and current input digests before accepting evidence. A result file has no authority to create a rule verdict. Readiness, independent Check, guarded audit and closure use the same local checks. The final report and audit events carry `rule_decisions` with the proof ID or the distinct exception ID and expiry. Replacing a proof requires review against the new evidence, even when the graph version stayed constant.

A pinned test authenticates the planned source bytes within this local trust boundary. The owner and reviewer decide whether test behavior, fixtures and declared inputs cover the actual contract. The monitor, trusted execution environment and authority to execute project code remain independent of policy enrollment.
