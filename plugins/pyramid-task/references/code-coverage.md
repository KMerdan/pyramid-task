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

Use an integer minimum from 1 through 100. Project scope covers the included source. For changed executable lines, set `scope` to `changed` and add `base` with the full local Git commit ID of the approved starting point. Resolve it once at the Git worktree root. A branch name, abbreviated hash or moving HEAD is insufficient. An unborn Git repository can use project scope.

Use repository-relative source patterns. A recursive `**` must occupy an entire path component. Explain each exclusion. Choose `coverage-json` or `lcov` for the line report. Include exactly one `{report}` and one `{junit}` placeholder in the runner arguments. Use a JSON argument list and keep credentials, private paths and secrets out of arguments. Planning, inspection and approval never run this command.

## Enforce a repository minimum

A repository can declare its mandatory gate in a regular `.pyramid-coverage.json` file containing the same fragment. The approved plan must match its scope, exclusions, source patterns, baseline, format and command. Its minimum may be higher. Review the proposed command independently. A repository file never grants approval to execute anything. Keep separate CI and repository obligations in force, including those that cannot be expressed by this policy. Arbitrary CI and prose rules require explicit review.

Routed planning accepts `--coverage-gate off` or `--coverage-gate FILE` on the initial `models context`, `models budget`, `models preflight` and `models run` commands. Supply the same approved JSON fragment each time. The runtime binds that decision before recording a model receipt. It upgrades a routed schema-2 harness candidate to schema 3 for a hard gate and rejects a model's conflicting policy. Check the candidate before publication.

## Compatibility, upgrade and recovery

Project format V3 and the existing state schema remain unchanged. Only the plan version changes. The 5.3.0 writer rejects schema 3 before creating, updating or restoring a gated plan. Existing schema-1 and schema-2 plans keep their behavior.

Install a schema-3-aware runtime on every writing host before enabling a gate. Check capability with a disposable candidate and inspect its warnings. Preserve the decision and version during replan. Even `--allow-intent-change` cannot lower the minimum, change exclusions, replace the command or remove the gate.

For a different policy, start a separately approved intent through the [new-intent workflow](new-intent-contract.md). Archive unfinished work explicitly if necessary. Use the same capable runtime to restore an archive. Keep its Git base available and check the current repository policy before restoring. Resolve policy conflicts before retrying. Preserve a complete backup including Git history, the project manifest, head, state, events and archives. Never strip a gate or downgrade a schema to work around a rejected write.
