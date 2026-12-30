# Project rules

Use when a decision must still bind later work, or when a preview returns `rules`. A project without rules needs nothing: propose none and ask nothing extra.

Use existing planning, assessment and review steps to look for durable decisions in authorized sources. Link the source, decide the scope and identify a concrete counterexample. A recorded rule alone provides no evidence of compliance.

## Read

```bash
python3 ../../scripts/pyramid.py inspect --project <project-root> --rules --json
```

`--full` adds earlier revisions. The response follows `rule-view.schema.json`. Check `in_force`, `authority`, `scope` and `unresolved`. `source_status` of `changed` or `missing` means the source needs another look. Surface `conflicts`. `unrecorded` lists proposals no revision answers. Never read or edit `state.rules` directly.

## Propose

Add `rule_proposals` to a candidate plan during a planning call you are already authorized to make. Propose only what a source states, in its words. Keep `scope.level` at `intent` unless those words grant more, and quote the granting words too. Repetition, code convention and task or audit results establish nothing.

```json
{
  "rule_proposals": [{
    "id": "RULE-RUNNER-INDEPENDENT",
    "action": "record",
    "base_revision": 0,
    "statement": "The batch runner works with the editor closed.",
    "source": {"kind": "document", "location": "docs/adr/0007.md", "quote": "The runner must complete with the editor closed."},
    "decision": {"maker": "owner", "basis": "ADR 7"},
    "scope": {"level": "project", "components": [], "paths": ["src/runner/**"]},
    "authority": "mandatory",
    "obligation": "Run the job with the editor closed and show that the runner produced the output.",
    "counterexamples": [],
    "reason": "Later work must keep this check."
  }]
}
```

- `source.kind` is `owner`, `intent`, `document` or `observation`. A `document` location is a project file, never Pyramid or Git output. An `intent` location is `statement`, `constraints` or `non_goals`.
- `authority` is `observed`, `established` or `mandatory`. `mandatory` needs `obligation`.
- `action: revise` repeats the fields with the current `base_revision`. `action: retire` takes only `id`, `base_revision`, `source`, `decision`, `reason` and optionally `replaced_by`.
- `conflicts_with` names rules that disagree. Both stay in force until the owner retires or revises one.
- Any other field, such as an approval or exception, rejects the whole plan.

Read `project_rules` in routed contexts. Initial planning receives durable candidates with their scope selectors. Apply them where the plan overlaps. Work, Advise and Check receive applicable rules for the target and its prerequisites. Check includes automatic review. Follow a compliant plan first. Escalate an unresolved conflict with both sources and a concrete proposal. Omit unchanged rules from `rule_proposals`. Never dispatch a worker just to copy a decision.

`rules_withheld` in a restricted draft means the recipient lacks obligations. Keep the work advisory. Use an authorized full context before submission. If required context overflows, inspect the minimum byte count and increase the budget within disclosure limits or narrow the task.

## What applies without the owner

| Source | Recorded as |
| --- | --- |
| Accepted intent text, with `statement` equal to the quote and no counterexamples | `established`, this intent only |
| Designated policy file that states the rule by its ID | `established`, or `mandatory` with a matching obligation, within the designation's authority and scope |
| Everything else: project files, ADRs, repeated owner wording, observations, results | `observed`, this intent only |

`--actor`, `decision.maker` and approval wording grant nothing. A quote that cannot be found is recorded as `observed` with a question.

## Approve

1. Run `replan --preview` or `new-intent --preview` and read `rules.changes`.
2. Show the owner **every** change with `needs_approval: true`: `current`, `record` and `without_approval`. Include entries marked `unchanged` and requests left in the plan by earlier submissions, even when `approval_required` is false.
3. `rules_sha256` approves all of those changes together and can weaken a rule. Delete from the candidate whatever the owner declines, then preview again.
4. Only after the owner agrees, apply with all three flags. `--approved-by` names the owner, never the submitting actor.

```bash
python3 ../../scripts/pyramid.py replan --project <project-root> --plan <candidate-plan.json> --actor <actor> --reason <reason> --apply --approved-by <owner> --approval-reference <reference> --approved-rules-sha256 <rules-hash> --expected-version <graph-version> --expected-context <context-id> --json
```

For `new-intent`, add `--approved-rules-sha256` to its apply command. Approving the intent does not approve its rules.

Without the rules hash, `without_approval` states the result: a lower authority or scope is recorded, `unchanged` keeps the current revision, and `null` refuses the whole apply with exit 2 and no writes. Changing or retiring an `established` or `mandatory` rule needs approval, except a restatement that its newly designated policy file carries at the same authority and scope.

`create` and `reset` never take an approval. To make a rule of the first plan mandatory, use `new-intent --preview` and `--apply` instead of `create`.

## Policy files

The owner can designate one project file by approving a `document` rule with `"policy": true` and `established` or `mandatory` authority. That authority and scope are the most the file can grant. It then speaks for the rules it states by ID, as whole paragraphs or list items:

```markdown
- RULE-RUNNER-INDEPENDENT: The batch runner works with the editor closed.
- RULE-RUNNER-INDEPENDENT evidence: Run the job with the editor closed and show that the runner produced the output.
- RULE-RUNNER-INDEPENDENT exception: Interactive preview inside the editor.
```

The proposal must match the statement, obligation and every exception (`counterexamples`) exactly. Label the obligation `evidence`, `obligation`, `verification`, `verification obligation`, `证据`, `义务`, `验证` or `验证义务`, and an exception `exception(s)`, `counterexample(s)`, `例外` or `反例`. Indented lines belong to their item.

Every paragraph or list item that mentions a rule ID, block quotes and tables included, must be one of these three forms, with one statement; otherwise that rule stays `observed`. Headings, code blocks and comments state nothing. The runtime cannot see a qualification that omits the ID, such as "the rules above are suspended", so the owner checks for it before designating. Any change to the file requires designating it again.

## Later changes

- A stale `base_revision` is refused. Read the rules again and resubmit.
- Retiring a designation does not retire the rules recorded from it.
- Dropping a proposal from a later plan deletes nothing. Retire the rule, or approve a revision.
- `new-intent` and `reset` keep every rule that ever applied beyond one intent. `restore` keeps the current history and refuses an archive whose history diverged.
- A 5.3.0 runtime drops all records on `new-intent`, `reset` or `restore`.

The runtime checks that quoted words exist and that an approval matches its preview. It cannot verify who spoke or what the words mean. An `established` rule may carry an obligation that only its proposer wrote.

## Check which rules apply

Run `inspect --project ROOT --rules NODE --json` to see current obligations of that node and its prerequisites. Read `matches`, the source, the evidence status and the next action. Keep historical outcomes separate. Use `--full` if a count shows omitted entries. An unreported change list gives no assurance that the source was untouched.

Use exact workstream names, requirement IDs, node IDs or affected asset IDs for `scope.components`. Use narrow project-relative paths for `scope.paths`. The runtime checks planned outputs, relevant context, declared changes and watched file differences during execution. A matching selector is sufficient. A scope with no selectors covers the whole project or current intent. Keep local choices at intent scope.

Compact views show at most 64 entries per section. Check `rules_omitted` and `conflicts_omitted` on the project view and the omitted counts under `applicability` on the task view. Repeat the same query with `--full` to include all entries.

In a shared checkout the runtime compares the watched files at claim and submission. Another task can account for an edit only when its submitted result names an approved write path and the runtime observed the same before and after content during both claims. The writer keeps its obligation. The runtime binds attribution to the overlapping claim, rule revision, path and observed change. A later repair preserves that attribution and gives no credit for a different edit. Missing observations, later changes and unmatched paths keep the check on the affected task. When a rule changes scope, the runtime compares previously observed paths with the current selectors, including deleted files. Earlier aggregate digests without paths cannot establish separate responsibility.

## Verify the mandatory revision

Read `inspect --rules NODE` at resume, before audit and before closure. Each mandatory rule needs an approved executable `probe` or a current, permitted exception. Treat a missing probe as a proof gap. An already recorded obligation stays binding when the next plan omits its proposal.

Use `probe-spec.schema.json` for a Python unittest probe with named targets, exact project-relative inputs and SHA-256 pins in `protected` for every test module. Pin fixtures that determine the result too. Submit the probe as part of the mandatory proposal and review its exact inputs and execution authorization with the owner. The rule's approval alone never runs code. Keep execution on the canonical coordinator checkout after integrating worker changes.

```bash
python3 ../../scripts/pyramid.py probe --project ROOT --node NODE --rule RULE-ID --json
python3 ../../scripts/pyramid.py probe --project ROOT --node NODE --rule RULE-ID --approve SHA256 --json
```

Read the preview and use `approval_sha256` only for an authorized execution. Run trusted inputs in an appropriate environment. The disposable input copy provides no security sandbox. Verify that the test actually distinguishes the failure from success. A scope match and successful command alone cannot establish that judgment.

For a passing audit relying on a mandatory probe, use a reviewer independent
of the contributing implementations. This also applies to aggregate audits.
Routed work requires a Check session distinct from the Execute sessions.
For local work the CLI compares the declaring actor with the implementers.
Actor names alone cannot establish a person's identity.

To verify the original revision and execution after a rule change, take the
proof ID from a recorded decision or `inspect --rules NODE --full` and run
`probe --project ROOT --node NODE --rule RULE-ID --proof-id PROBE-ID --json`.
Use the rule's original task as the node. This [historical check](execution-probes.md#review-a-past-execution)
keeps the current evidence unchanged.

Refresh `proof_gap` after checking missing, skipped, changed or mismatched inputs. Investigate `interrupted` before retrying. Report `implementation_defect` as a failed assertion. Repair through the normal workflow and collect fresh evidence. Review `exception` separately from `passed`. Read the guard and current probe ID again after any change. A replacement proof requires a fresh review of each affected verdict before closure.

## Request a limited exception

First try to satisfy the obligation. If a material conflict remains, inspect the
affected node and ask the approving owner of the mandatory revision. A rule
must already permit exceptions through an owner-approved `allow_exception: true`.
Keep independent work moving. A refused request changes no task.

```bash
python3 ../../scripts/pyramid.py rule-exception --project ROOT --node NODE \
  --rule RULE-ID --revision 1 --actor coordinator --reason 'One isolated rehearsal' \
  --until 2030-01-01T00:00:00Z --preview --json
```

Show the exact scope, obligation, candidate and exclusive UTC expiry to the
owner. Only on their explicit decision repeat the request, replacing
`--preview` with `--apply --expected-preview HASH --approved-by OWNER
--approval-reference DECISION-ID`. Use the returned `preview_sha256` and a
separate, opaque decision reference. A worker, model, report or monitor cannot
authorize the change. The host attests the owner's identity. The CLI checks
the attestation against the stored owner and cannot authenticate a speaker.

Keep the grant ID from `event.after.id`. To withdraw it use `--revoke ID` in
place of `--until TIME` and repeat preview and approval. The decision covers
only this project, intent, node, rule revision and candidate. A component,
requirement, asset or whole-project match binds the grant to the task's declared
inputs, write scope and reported changes even without rule path selectors.
Reassess on any change or restore. Describe an exception as a waiver and keep the original
rule, evidence and decision history intact.
