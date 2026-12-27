# Pyramid Task

**Plan a change, pick it up in another session, and see what still needs testing.**

Pyramid Task is a plugin and standalone skill for **Codex** and **Claude Code**. It saves the goal, tasks, handoffs, and test evidence in your project's `.pyramid/` directory. A new session can use those records to decide what to do next.

[Install](#install) · [Standalone skill](#standalone-skill-no-plugin-required) · [First prompt](#run-your-first-intent) · [Local demo](#try-the-example) · [Interactive walkthrough](https://kmerdan.github.io/pyramid-task/#walkthrough) · [What's in 5.3](docs/releases/5.3.0.md) · [简体中文](README.zh-CN.md)

> **“Yesterday we fixed the CSV importer. Can I safely retry a failed upload?”**

| What the next session needs | Example handoff |
|---|---|
| What changed? | The importer now skips rows it has already saved. |
| What passed? | Importing the same complete file twice produced no duplicates. |
| What's still open? | Nobody tested a failure halfway through the file. |
| What should I do next? | Stop after row 50, retry all 100 rows, then verify each of the 100 IDs appears exactly once. |

The patch stays **implemented**. Recovery stays **unverified** until an independent check confirms the retry worked.

## Install

You need Python 3.10+ and a plugin-enabled host. Choose your host below and start a fresh session after installing.

New intents default to verification assessment. Your selected Plan model recommends where [Lean 4](docs/releases/5.2.0.md) can check planning or both planning and acceptance. Review benefits, limits and costs, then choose the scope. Local setup is checked only after opting in. Installation requires separate approval. [Command guide](plugins/pyramid-task/references/model-routing.md).

**Stable** [5.3.0](https://github.com/KMerdan/pyramid-task/releases/tag/v5.3.0) from `main` · [Release notes](docs/releases/5.3.0.md) · [System architecture](#system-architecture)

Use `inspect --status` to see which checks still block delivery and which evidence you can reuse. The default budget allows two concurrent subagents. [Task scope checks and isolated build outputs](docs/releases/5.0.0.md#optional-safeguards) are opt-in.

For long jobs, use `models pin` to keep a stable runtime outside the cache. Use `models collect` to join independent node reviews. [Recovery guidance](plugins/pyramid-task/references/dispatch-recovery.md) covers conflicting findings, context budgets and interrupted checks.

Preview large requests locally with `models preflight`. Use `inspect --status NODE` to spot repeated review rounds and stale checks. [Optional change reviews](plugins/pyramid-task/references/review-efficiency.md) preserve all required checks. When both are needed, `inspect --audit-readiness NODE --with-harness` returns complete eligibility and capture information together.

For self-contained drafts, `--context-profile minimal` leaves project records local. Use `task` for the current contract and keep full context for submission and audit. See [request previews and local decision records](plugins/pyramid-task/references/model-disclosure.md).

### Codex

```bash
codex plugin marketplace add KMerdan/pyramid-task --ref main
codex plugin add pyramid-task@kmerdan-skills
```

### Claude Code

```bash
claude plugin marketplace add KMerdan/pyramid-task
claude plugin install pyramid-task@kmerdan-skills
```

<details>
<summary>Update an existing installation</summary>

Before updating, finish any active batch or keep its exact runtime in a stable location outside the cache. An update can remove older cached versions. Start a new session and verify the loaded version before using new commands.

**Codex**

```bash
codex plugin marketplace upgrade kmerdan-skills
codex plugin add pyramid-task@kmerdan-skills
```

**Claude Code**

```bash
claude plugin marketplace update kmerdan-skills
claude plugin update pyramid-task@kmerdan-skills
```

Restart the host. Update every client that writes to the project. Keep ordinary archive directories while older readers are in use. If you still see an older build, use `codex plugin marketplace list` or `claude plugin marketplace list` to check whether the marketplace points to GitHub or a local checkout.

</details>

### Standalone skill (no plugin required)

Install `pyramid-task-standalone` to use the full Pyramid Task V3 runtime without installing the plugin, adding a plugin marketplace, running Monitor, or opening Orca. It shares the same Python runtime and V3 contracts as the plugin. Requires Python 3.10+.

```bash
# From a Pyramid Task checkout
python3 compat/pyramid-task-standalone/scripts/pyramid_skill.py install --host codex
python3 compat/pyramid-task-standalone/scripts/pyramid_skill.py install --host claude

# Or build a portable directory for machines without a checkout
python3 compat/pyramid-task-standalone/scripts/pyramid_skill.py build --output /path/to/build-dir
python3 /path/to/build-dir/pyramid-task-standalone/scripts/pyramid_skill.py install --host codex
```

- **Install locations**: Claude Code uses `$CLAUDE_CONFIG_DIR/skills/pyramid-task-standalone` (fallback `~/.claude/skills/pyramid-task-standalone`); Codex uses `~/.agents/skills/pyramid-task-standalone`; use `--skills-dir DIR` for any custom path.
- **Verify and invoke**: Start a new session, run `python3 scripts/pyramid_skill.py verify --project /path/to/your/project` from the installed skill directory (or pass `--host`), and invoke `$pyramid-task-standalone` (Codex) or `/pyramid-task-standalone` (Claude Code).
- **Coexistence**: Maintenance requests for the standalone copy (install, verify, repair, roll back, uninstall) and requests that explicitly name `pyramid-task-standalone` use the standalone copy; for all other workflow requests, installed `pyramid-task:*` plugin skills take precedence by default. Compare `runtime_version` before switching an existing project between them.

<details>
<summary>Upgrade, roll back, or uninstall the standalone skill</summary>

After argument parsing succeeds, commands print one JSON object and exit `0` on success or `2` on refusal (`--help` and argument errors print usage text). Add `--dry-run` to preview without writing. Project `.pyramid/` data, checkpoints, usage records, other skills, plugins, and host settings are never modified or removed.

```bash
# Upgrade or repair (keeps the last intact different version in .previous/)
python3 compat/pyramid-task-standalone/scripts/pyramid_skill.py install --host codex

# Roll back to the previous intact version (re-run verify --project afterwards)
python3 compat/pyramid-task-standalone/scripts/pyramid_skill.py rollback --host codex

# Uninstall only this standalone skill directory
python3 compat/pyramid-task-standalone/scripts/pyramid_skill.py uninstall --host codex
```

Local edits inside the installed skill directory block replacement or removal unless `--force` is passed. See the [Standalone skill guide](docs/standalone-skill.md) for resource resolution, failure recovery, host discovery notes, and verification boundaries.

</details>

## Run your first intent

An **intent** is a result you want someone to be able to demonstrate. In a project with no Pyramid plan, paste this into your agent chat.

```text
Use pyramid-task:create to plan a CSV import that can resume after a failure.
Retrying the same file must leave exactly one record per row.
Show me the first task and how we'll prove recovery works.
```

1. **Review the plan.** Choose models for Plan, Execute, Check, and Advise together. In an existing codebase, the agent also records current behavior and the parts the change may affect.
2. **Start work.** Ask “Take the next ready task, implement it, and record the checks you ran.” Pyramid tracks dependencies and who owns each task.
3. **Verify the result.** Ask “Audit recovery after a partial import. Show me the evidence.” An independent Check compares the recorded observations with the acceptance criteria.

Already have a plan? [Inspect it](plugins/pyramid-task/skills/inspect/SKILL.md) first. Use [new-intent](plugins/pyramid-task/skills/new-intent/SKILL.md) when you want to switch goals.

## Resume work with prior evidence

Version 5.3.0 can [save a private working checkpoint](plugins/pyramid-task/references/working-checkpoints.md) with a handoff delta, selected temporary files and decision locators. It leaves the lease intact and calls no model. Use `inspect --project ROOT --continuation --json` to locate active work, then `--continuation NODE` to reconcile one task. Only paused tasks use `resume`. Recheck unsaved changes, processes and authorization.

After a restart, ask the agent to inspect the current state before changing anything.

```text
Use pyramid-task:inspect to find the last import check and the saved handoff.
Compare them with the current code. What is still unverified, and who owns it?
```

| What you find | Next step |
|---|---|
| The previous session stopped | Check ownership, the lease, and local changes. Resume the paused task or reclaim it when eligible. |
| The code looks complete but a test trace is missing | Record a `proof_gap`, collect the missing evidence, and request a fresh independent Check. |
| The test shows duplicate rows | Repair the implementation within the current task and rerun affected checks. |
| The plan cannot meet the requirement | Preview the smallest correction and review affected tasks. Changing the protected intent requires owner approval. |

Look up prior evidence when a handoff leaves a question open. In a [120-project controlled comparison](docs/releases/4.5.0.md#controlled-benchmark), repeat requests for unchanged facts fell from 24 to 9. When the handoff was already complete, lookups added time. The study did not establish a reduction in overall time or rework.

## Try the example

Run this from the repository root in a POSIX shell. It uses a temporary project and the Python standard library. No plugin installation, model call, or Docker engine is needed.

```bash
demo="$(mktemp -d)"
pyr=plugins/pyramid-task/scripts/pyramid.py
python3 "$pyr" create --project "$demo" --actor demo \
  --plan plugins/pyramid-task/assets/example-plan.json >/dev/null
python3 "$pyr" inspect --project "$demo" --summary
python3 "$pyr" visualize --project "$demo" --output "$demo/report.html"
echo "$demo/report.html"
```

The bundled project models recovery after a failed operation. The summary lists `RESEARCH-101` as the only ready task. Open the printed HTML path to see why it comes first.

## Visualization

Ask **“Open the live Pyramid view”** to follow work as it changes, or **“Save a standalone HTML report”** for a snapshot. The Intent observer shows what passed and what needs attention. The History observer traces earlier decisions. The Technical graph shows dependencies.

<details>
<summary>View a screenshot of a blocked task and its next action</summary>

[![Intent observer showing a blocked task, its reason, and the next action](docs/images/pyramid-task-map.png)](docs/images/pyramid-task-map.png)

</details>

<details>
<summary>Inspect a task or open a live report from the command line</summary>

Run from the source checkout. Replace the project path and task ID with yours.

```bash
pyr=plugins/pyramid-task/scripts/pyramid.py
project=/path/to/your/project
python3 "$pyr" inspect --project "$project" --knowledge TASK-201 --json
python3 "$pyr" visualize --project "$project" --live --open --json
```

The read-only lookup returns up to 14 whole records within 8 KiB, with sources, freshness, and omissions. Check the current source if records disagree. Keep the live process running while viewing the report.

</details>

<details>
<summary>Preview the experimental explanation reader</summary>

Compare the [experimental report](docs/images/pyramid-task-explanation.png), rendered by [QingYunA's Answer me with HTML](https://github.com/QingYunA/answer-me-with-html), with [Pyramid's built-in rendering](docs/images/pyramid-task-explanation-builtin.png) in the [interactive preview](https://kmerdan.github.io/pyramid-task/#report-image). The stable plugin uses the observer views above.

</details>

## Storage and resources in 4.6

**Opt-in.** The active V3 workspace stays online. From the repository root, set `project` to an existing Pyramid project. These commands leave its files untouched.

```bash
pyr=plugins/pyramid-task/scripts/pyramid.py
project=/path/to/your/project
python3 "$pyr" storage status --project "$project"
python3 "$pyr" storage plan --project "$project"
python3 "$pyr" resources inspect --project "$project"
```

- **Find what's growing.** See event, evidence, and archive sizes. Active events stay intact. The newest rollback point stays available.
- **Avoid copies.** Managed Git worktrees can omit tracked Pyramid data after review. Projects that already ignore it may see no savings.
- **Track ownership.** Hosts can record which tasks still need a worktree, container, or image. Releasing a claim never authorizes deletion. Pyramid runs no global cleanup.
- **Keep a recovery path.** Exporting a verified archive takes extra space. Retiring its source requires a separate approval, exclusive access, a verified backup, and enough net savings.

In [36 controlled A–F runs](docs/releases/4.6.0-rc.1.md), three managed worktrees avoided about 2 MiB of duplicate metadata but took longer to create. Offloading one compressible archive reduced allocated file bytes by **51.35%** after two retained copies. Volume free space showed no measurable change. Cold restore p95 was **2.93×** stock. Real Docker savings remain unmeasured.

[Storage, recovery, and downgrade](docs/storage-4.6.md) · [Git and Docker ownership](plugins/pyramid-task/references/resource-claims.md)

## Usage guide

<details>
<summary>Find a skill by what you want to do</summary>

| I want to… | Skills |
|---|---|
| Start a plan or understand an existing system | [create](plugins/pyramid-task/skills/create/SKILL.md) · [assess](plugins/pyramid-task/skills/assess/SKILL.md) · [impact](plugins/pyramid-task/skills/impact/SKILL.md) |
| Find ready work and record progress | [inspect](plugins/pyramid-task/skills/inspect/SKILL.md) · [take](plugins/pyramid-task/skills/take/SKILL.md) · [update](plugins/pyramid-task/skills/update/SKILL.md) |
| Hand off a task or continue it | [pause](plugins/pyramid-task/skills/pause/SKILL.md) · [resume](plugins/pyramid-task/skills/resume/SKILL.md) |
| Check an outcome or see the project | [audit](plugins/pyramid-task/skills/audit/SKILL.md) · [visualize](plugins/pyramid-task/skills/visualize/SKILL.md) |
| Split a task, correct a plan, or review complexity | [expand](plugins/pyramid-task/skills/expand/SKILL.md) · [replan](plugins/pyramid-task/skills/replan/SKILL.md) · [simplify](plugins/pyramid-task/skills/simplify/SKILL.md) |
| Coordinate independent tasks | [orchestrate](plugins/pyramid-task/skills/orchestrate/SKILL.md) |
| Close a goal, switch goals, or trace a decision | [lifecycle](plugins/pyramid-task/skills/lifecycle/SKILL.md) · [new-intent](plugins/pyramid-task/skills/new-intent/SKILL.md) · [history](plugins/pyramid-task/skills/history/SKILL.md) |

</details>

## System architecture

Skills guide the agent's decisions. The coordinator submits project changes through the Python runtime, which validates the submitted changes, records events, and computes ready tasks. Isolated workers return their changes and evidence to the coordinator.

![The coordinator and model roles use the Python runtime. Project records feed views and verified archives. Git and Docker hosts check resource claims separately.](docs/images/pyramid-task-logical-workflow.svg)

**What survives a restart?** Pyramid keeps the plan, state, events, handoffs, completion reports, and proof files. An append-only history preserves decisions across goals. The runtime can rebuild the task graph, task pages, and HTML views from those records. Keep the original evidence when cleaning up.

<details>
<summary>How models hand off work and review corrections</summary>

Plan drafts the work. Advise investigates uncertainties. Execute implements the change. A routed implementation can trigger Check when the evidence is ready. The coordinator reviews the proposed verdict and submits the audit. A diagnosed proof gap requires fresh evidence and an explicit new check.

Workers get a focused context packet and can look up missing facts on demand. The executor can repair work within scope. When the plan itself blocks the goal, preview a corrective replan. Only the owner can approve a change to the protected intent.

[Model routing](plugins/pyramid-task/references/model-routing.md) · [Corrective planning](plugins/pyramid-task/references/corrective-planning.md) · [Test evidence](plugins/pyramid-task/references/development-harness.md) · [Existing systems](plugins/pyramid-task/references/brownfield-assurance.md)

</details>

[Architecture](docs/architecture.md) · [Standalone skill](docs/standalone-skill.md) · [Runtime and tests](docs/runtime-navigation.md) · [Contributing](CONTRIBUTING.md) · [Release history](CHANGELOG.md) · [MIT license](LICENSE)
