# Coverage at planning time

## Confirm the decision

After scoping an intent, inspect the repository instructions, CI, test runner and any `.pyramid-coverage.json` at the project root. Ask the user whether to require a minimum percentage of executable lines covered. Present the available scope, minimum, exclusions and test command. Reuse an explicit decision already made for that intent.

**This build records hard gates and cannot certify coverage.** Explain this before the choice. A hard gate blocks joint audit, final intent audit and formal closure until a coverage-verifying runtime accepts current evidence. Keep applicable work open or archive it as incomplete. Do not represent a planning record, a manually supplied number or an older approval as a passing measurement.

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

## Enforce a repository minimum

A repository can declare its standing rule in a regular `.pyramid-coverage.json` at the project root. Use the fragment above and **omit `base` even for `changed`**. The runtime rejects a repository rule containing `base`. Each approved changed-line plan and its planning input must supply its own fixed commit. Later intents can choose different starting commits under the same rule. The approved plan must match the rule's scope, source patterns, exclusions, format and command. Its minimum may be higher.

Review the proposed command independently. A repository file never grants approval to execute anything. Keep separate CI and repository obligations in force, including those that cannot be expressed by this policy. Arbitrary CI and prose rules require explicit review.

Routed planning accepts `--coverage-gate off` or `--coverage-gate FILE` on the initial `models context`, `models budget`, `models preflight` and `models run` commands. Supply the same approved JSON fragment each time. The runtime binds that decision before recording a model receipt. It upgrades a routed schema-2 harness candidate to schema 3 for a hard gate and rejects a model's conflicting policy. Check the candidate before publication.

## Compatibility, upgrade and recovery

Project format V3 and the existing state schema remain unchanged. Only the plan version changes. The 5.3.0 writer rejects schema 3 before creating, updating or restoring a gated plan. Existing schema-1 and schema-2 plans keep their behavior.

Install a schema-3-aware runtime on every writing host before enabling a gate. Check capability with a disposable candidate and inspect its warnings. Older hosts ignore the repository rule on ungated plans. The current runtime checks it again at every passing audit and when closing an active plan, including plans created before the rule. A mismatch or unreadable policy blocks acceptance. Failed audits can still be recorded.

Use `inspect --status`, `inspect --summary`, `inspect --audit-readiness <id>` or `lifecycle` to diagnose a mismatch without running the configured command. `validate` checks structural integrity. Its success alone does not establish compliance.

When a rule is introduced or its minimum rises, obtain approval and preview a complete `replan` candidate. Adopt schema 3 with proof contracts and the approved gate, or raise the existing minimum. Review invalidated audits and dependent claims before guarded apply. Omitting an existing gate from a schema-3 candidate preserves it. Even `--allow-intent-change` cannot remove a gate, lower its minimum or replace the scope, source patterns, exclusions, command, format or baseline. If coverage was unspecified and no repository rule applies, a replan can record an approved `"off"`.

For an incompatible policy change, start a separately approved intent through the [new-intent workflow](new-intent-contract.md). Archive unfinished work explicitly if necessary. Use the same capable runtime to restore an archive. Keep its Git base available. Restore checks the archived plan against the live repository rule even if the current plan no longer meets it. Resolve policy conflicts before retrying. Preserve a complete backup including Git history, the project manifest, head, state, events and archives. Never strip a gate or downgrade a schema to work around a rejected write.
