# Coverage at planning time

## Import existing reports for Monitor

After a successful `update`, use `measure` to share test counts or line coverage from the same run. This also works on its own without a threshold or coverage policy. Use the Git worktree root as the project, keep `.pyramid/local-v1/` ignored and untracked, and pass the exact report paths. The command reads existing reports and never starts a test runner.

For a task, copy the update event's `graph_version` and `context_id` into the version and context guards. Pass the full commit captured when running the tests. Use the same run ID, task and attempt for reports arriving separately.

```bash
python3 ../../scripts/pyramid.py measure --project "$project" --task TASK-203 \
  --run-id ci-483 --attempt 1 --commit "$tested_commit" --expected-version "$version" \
  --expected-context "$context" --junit "$reports/junit.xml" --json
python3 ../../scripts/pyramid.py measure --project "$project" --task TASK-203 \
  --run-id ci-483 --attempt 1 --commit "$tested_commit" --expected-version "$version" \
  --expected-context "$context" --lcov "$reports/lcov.info" --scope changed --base "$base_commit" --json
```

- For Vitest's JSON reporter, use `--vitest "$reports/vitest.json"` in place of `--junit`. Pending and todo tests count as skipped. Supply either test format alone or combine it with `--lcov` in a single import. Omit `--task` for a project run.
- LCOV defaults to `--scope project`, counting executable lines listed in the report. Use `--scope changed --base` with a full local commit to count only reported lines changed in the worktree, including untracked files. A zero denominator means no applicable lines. `coverage.files` counts all sources named by LCOV before filtering. Check this number before drawing conclusions about a whole project. Only referenced sources are checked. Reports and source files may each be up to 8 MiB, with at most 2,048 sources and 64 MiB of source data.
- Use a fresh run ID for each independent run. Set `--completed-at` to the actual UTC finish time (for example `2026-01-03T12:04:05Z`) when importing later. The default is the first import time for that attempt. Replays do nothing. A higher attempt replaces the entire older attempt. Conflicting data for one attempt is rejected.
- The [local index](../schemas/measurements.schema.json) retains up to 32 runs in `.pyramid/local-v1/measurements.json`, newest first. It stores counts and up to 20 relative uncovered locations per run, excluding test names and raw output. A different plan context, graph version, plan revision or HEAD invalidates the index. A commit ID alone cannot establish whether uncommitted inputs matched the run.

These measurements have no effect on acceptance, audits, closure or an existing gate. An import failure leaves the task update committed. Retry only the import.

## Confirm the decision

After scoping an intent, inspect the repository instructions, CI, test runner and any `.pyramid-coverage.json` at the project root. Ask the user whether to require a minimum percentage of executable lines covered. Present the available scope, minimum, exclusions and test command. Reuse an explicit decision already made for that intent.

A hard gate blocks joint audit, final intent audit and formal closure until collected evidence passes for the current project. Explain this and the command that collection executes before the choice. Keep applicable work open or archive it as incomplete. Do not represent a planning record, a manually supplied number or an older approval as a passing measurement.

- If the user declines an additional gate and the repository permits it, record `"coverage_gate": "off"` in a schema-2 plan. Existing plans may omit the field. Omission preserves legacy behavior and provides no evidence of a user decision.
- For an approved hard gate, start with the schema-2 [proof contracts](development-harness.md), set the plan's `schema_version` to `3` and add the following fragment with the agreed values. Never edit canonical state by hand.

```json
{
  "coverage_gate": {
    "scope": "project",
    "minimum": 85,
    "include": ["src/**/*.py"],
    "exclude": ["src/generated/**"],
    "format": "coverage-json",
    "command": ["python3", "-m", "pytest", "--cov=src",
                "--cov-report=json:{report}", "--junitxml={junit}"]
  }
}
```

Use an integer minimum from 1 through 100. Project scope covers the included source. Changed-line coverage requires the Pyramid project at the Git worktree root. For a subdirectory project or an unborn repository, use project scope if policy permits. For changed executable lines, set `scope` to `changed` and add `base` with the full local Git commit ID of the approved starting point. Resolve it once per intent. A branch name, abbreviated hash or moving HEAD is insufficient.

Use repository-relative source patterns. A recursive `**` must occupy an entire path component. Explain each exclusion. The runtime rejects identical include and exclude patterns and obvious exclusions of every included subtree, such as `src/**` for `src/**/*.py`. A verifier must still reject an empty set of executable lines. Choose `coverage-json` or `lcov` for the line report. Include exactly one `{report}` and one `{junit}` placeholder in the runner arguments. Use a JSON argument list and keep credentials, private paths and secrets out of arguments. Planning, inspection and approval never run this command.

## Collect and read evidence

```bash
python3 ../../scripts/pyramid.py coverage --project <project-root> --json
python3 ../../scripts/pyramid.py coverage --project <project-root> --collect --actor <actor> --json
```

The first command reads the state and never runs the configured command. It leaves interrupted model or project rule changes untouched. Use `validate` to recover the project before retrying.

`--collect` executes the approved command in the project root, within the host's usual permissions, and records the outcome. A recorded failure replaces earlier evidence. It exits 0 when the new evidence passes, 1 when the recorded result does not pass, and 2 when nothing was recorded. Add `--expected-version` and `--expected-context` to reject a stale request.

The evidence binds the project files and the approved policy, so a later edit or new file makes it `stale`. For a gated audit or closure, keep this order:

1. Finish every source change and write the evidence artifacts that observations reference.
2. Collect.
3. Fetch readiness and guards again, because collection advances the graph version. Observations captured before collection remain usable.
4. Submit, keeping result, audit and other scratch files outside the project. Writing one inside it makes the evidence `stale`.

The command must write its reports only to `{report}` and `{junit}` and leave the project tree unchanged, apart from unmeasured `.coverage` and `.coverage.*` files in the project root and folders named `__pycache__`, `.pytest_cache`, `node_modules`, `.venv` or `venv`. Those folders are neither measured nor bound, so a dependency change there does not make evidence stale. Current limits: any other symbolic link in the project stops collection, and other build or output folders count as project files. The command's output is discarded and it is stopped after 30 minutes. To diagnose a failure, run it yourself with temporary report paths.

Read `current` for eligibility now. `historical` is the verdict of the last applicable audit or closure and never makes the present candidate pass. Status, audit readiness, lifecycle and the final report carry the same `line_coverage` record.

| `current.reason` | Action |
| --- | --- |
| `passed`, `no_applicable_lines` | Proceed. The second means the project was measured and no changed line is executable. |
| `missing`, `stale` | Collect again after the last change. |
| `command_failed`, `tests_failed`, `tests_skipped`, `incomplete` | Repair the tests or runner. Every test must run and pass, and the report must cover each included source file. |
| `below_minimum` | Add tests. Do not weaken the policy. |
| `empty` | The included source has no executable line. Add the intended source. Different patterns need a new intent. |
| `policy_mismatch` | Bring the plan up to the repository rule through `replan`. |
| `baseline_unavailable` | Restore the approved base commit. |
| `invalid` | Fix unreadable inputs or damaged evidence, then collect again. |
| `off`, `unspecified` | No hard gate applies. |

## Enforce a repository minimum

A repository can declare its standing rule in a regular `.pyramid-coverage.json` at the project root. Use the fragment above and **omit `base` even for `changed`**. The runtime rejects a repository rule containing `base`. Each approved changed-line plan and its planning input must supply its own fixed commit. Later intents can choose different starting commits under the same rule. The approved plan must match the rule's scope, source patterns, exclusions, format and command. Its minimum may be higher.

Review the proposed command independently. A repository file never grants approval to execute anything. Keep separate CI and repository obligations in force, including those that cannot be expressed by this policy. Arbitrary CI and prose rules require explicit review.

Routed planning accepts `--coverage-gate off` or `--coverage-gate FILE` on the initial `models context`, `models budget`, `models preflight` and `models run` commands. Supply the same approved JSON fragment each time. The runtime binds that decision before recording a model receipt. It upgrades a routed schema-2 harness candidate to schema 3 for a hard gate and rejects a model's conflicting policy. Check the candidate before publication.

## Compatibility, upgrade and recovery

Project format V3 and the existing state schema remain unchanged. Only the plan version changes. The 5.3.0 writer rejects schema 3 before creating, updating or restoring a gated plan. Existing schema-1 and schema-2 plans keep their behavior.

Install a runtime with the `coverage` command on every writing host before enabling a gate; `coverage --help` confirms it. An earlier schema-3 runtime records the gate and cannot pass it. An audit or closure it recorded is not historical coverage evidence. Older hosts ignore the repository rule on ungated plans. The current runtime checks it again at every passing audit and when closing an active plan, including plans created before the rule. A mismatch or unreadable policy blocks acceptance. Failed audits can still be recorded.

Use `inspect --status`, `inspect --summary`, `inspect --audit-readiness <id>` or `lifecycle` to diagnose a mismatch without running the configured command. `validate` checks structural integrity. Its success alone does not establish compliance.

When a rule is introduced or its minimum rises, obtain approval and preview a complete `replan` candidate. Adopt schema 3 with proof contracts and the approved gate, or raise the existing minimum. Review invalidated audits and dependent claims before guarded apply. Omitting an existing gate from a schema-3 candidate preserves it. Even `--allow-intent-change` cannot remove a gate, lower its minimum or replace the scope, source patterns, exclusions, command, format or baseline. If coverage was unspecified and no repository rule applies, a replan can record an approved `"off"`.

For an incompatible policy change, start a separately approved intent through the [new-intent workflow](new-intent-contract.md). Archive unfinished work explicitly if necessary. Use the same capable runtime to restore an archive. Keep its Git base available. Restore checks the archived plan against the live repository rule even if the current plan no longer meets it. Resolve policy conflicts before retrying. Preserve a complete backup including Git history, the project manifest, head, state, events and archives. Never strip a gate or downgrade a schema to work around a rejected write.
