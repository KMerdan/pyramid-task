# Project rules

Use when a decision must still bind later work, or when a preview returns `rules`. A project without rules needs nothing: propose none and ask nothing extra.

This version records rules and their authority. Audits, closure and task packets neither read nor enforce them yet, so a recorded rule is no evidence of compliance.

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

Routed planning models do not see current rules. When one has to change, put the relevant `inspect --rules` entries in the planning request.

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
