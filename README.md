# Pyramid Task

Pyramid Task is a plugin for Codex and Claude Code that helps a coding agent plan a change, carry it across sessions, and show what actually works. You describe an **intent** in terms of what a user should be able to do. The agent breaks it into outcomes and tasks, then checks each outcome against recorded evidence.

For example, a recovery patch can be implemented while its outcome is still open. To verify recovery, someone has to trigger a partial failure and check the resulting state. Pyramid keeps the implementation task, its acceptance criteria and the audit connected, so you can see which part is finished and which still needs proof.

**4.6 release candidate** · Inspect storage growth, declare resource ownership and verify a cold archive before changing retention. Read the [storage operator guide](docs/storage-4.6.md), [resource handoff contract](plugins/pyramid-task/references/resource-claims.md) and [A–F results](docs/releases/4.6.0-rc.1.md). These features are opt-in on the development branch. The [4.5.0 release](docs/releases/4.5.0.md) remains the stable version.

[Explore the interactive workflow](https://kmerdan.github.io/pyramid-task/) · [Install](#install) · [Run your first intent](#run-your-first-intent) · [Resume work](#resume-work-with-prior-evidence) · [Read a visual report](#visualization) · [Find a skill](#usage-guide) · [System architecture](#system-architecture)

## Install

Use Python 3.10 or newer and a host with plugin support. Run the commands for your host, then open a fresh session in the project you want to work on.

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

Update every host that writes to the same project before using 4.5 audit diagnoses. A 4.4 writer lacks the new evidence and intent checks. Start a fresh host session to load the updated skills. If a refresh still shows an older build, check the marketplace source with `codex plugin marketplace list` or `claude plugin marketplace list`. The install commands above register the GitHub repository. A marketplace registered from a local directory reads that directory.

</details>

## Run your first intent

In your project chat, use the create skill and describe a behavior you can test. [First-plan workflow](plugins/pyramid-task/skills/create/SKILL.md)

> Use pyramid-task:create to plan this change. The executor should reject invalid input before changing state and leave recoverable state after a partial failure.

1. **Choose the models.** Pyramid shows Plan, Execute, Check and Advise together. Accept the suggestions or pick any model from your host’s catalog for each role. The planner returns the first outcome, how to demonstrate it, and which task can start now.
2. **Do the work.** Ask “Take the next ready task, carry it out, and record what you checked.” In the example, the input-format survey comes first. Its findings guide the contract, which the implementation depends on. Repeat as the next task becomes ready.
3. **Verify the outcome.** Ask “Audit the recovery behavior. What happened when execution failed partway through?” The audit checks the evidence against the acceptance criteria. The final gate exercises the contract and executor together. Missing evidence keeps the outcome open.
4. **See where you stand.** Ask “Open the live Pyramid view and show me what’s still waiting for proof.” Follow the outcome to its contributing tasks and recorded checks.

In an existing codebase, the agent also records the behavior already in place and the components the change could affect. If an audit is waiting for that evidence, use `assess` to establish the baseline and `impact` to identify the necessary inspections. Each audit requires current evidence even when inspections are batched. [Working with an existing system](plugins/pyramid-task/references/brownfield-assurance.md)

## Resume work with prior evidence

After an interruption, check who owns the task, whether its lease is current, and what changed on disk. Resume paused work or reclaim an expired lease through the normal workflow. If the handoff already contains the current rule and its source, continue from there.

When a detail is missing, ask your agent for a focused lookup.

> Use pyramid-task:inspect to find the last recovery check for TASK-201. Which input was tested, and what still needs proof?

From a source checkout, replace the path and task ID with your own.

```bash
python3 plugins/pyramid-task/scripts/pyramid.py inspect --project /path/to/project --knowledge TASK-201 --json
```

This read-only lookup returns up to 14 whole records within 8 KiB, with sources, freshness labels and an omission count. It reads existing project records and starts no model. If a source changed, records disagree or the view omits a key fact, check the current source before acting.

| What you find | What to do next |
| --- | --- |
| A check exposed a bug | Repair it within the task’s scope and rerun affected checks. |
| The implementation is complete but the recovery trace is missing | Have Check record a `proof_gap`. Keep the implementation, collect the trace and explicitly request a fresh independent check for each unresolved ID. Verification stays pending. |
| The current plan cannot meet a requirement | Show the conflict and preview the smallest correction. Review affected claims and inspections. Changing the protected intent requires the owner’s approval. |

[Corrective planning and audit examples](plugins/pyramid-task/references/corrective-planning.md)

<details>
<summary>When did the lookup help in testing?</summary>

In a 120-project controlled benchmark, workers made **9 repeat requests for unchanged source facts with the lookup, versus 24 without it**. The benefit came from brief handoffs. With a complete handoff and unchanged rules, adding a lookup took 15.6% longer in this sample. Overall, neither elapsed time nor uncached tokens met the 10% reduction target. All four groups passed on the first submission, so the trial could not establish whether the lookup reduces rework or improves quality. [Results and limitations](docs/releases/4.5.0.md#controlled-benchmark)

</details>

## Visualization

Ask your agent to **“Open the live Pyramid view”** while work is underway, or **“Save a standalone HTML report”** to share a snapshot. The 4.5 viewer opens on **Intent observer**, alongside **History observer** and **Technical graph**. [Viewer guide](plugins/pyramid-task/skills/visualize/SKILL.md)

**Design preview.** The following screenshots show a reader under development. The 4.5 release uses the observer views described above. Both screenshots show the same recovery report from the bundled example. The contract and executor still need a joint audit. The evidence panel shows that no check has been recorded for the outcome.

| Answer me with HTML | Pyramid’s built-in fallback |
| --- | --- |
| [![Recovery report with a branching audit diagram in the Answer me with HTML paper theme](docs/images/pyramid-task-explanation.png)](docs/images/pyramid-task-explanation.png) | [![The same recovery report in Pyramid’s built-in reader, with the audit flow and recorded-check panel](docs/images/pyramid-task-explanation-builtin.png)](docs/images/pyramid-task-explanation-builtin.png) |

**Renderer credit.** In the preview, Pyramid supplies the question, task relationships and recorded checks. QingYunA’s **Answer me with HTML** renders the left-hand report. Pyramid’s built-in Python renderer produces the right-hand report and provides the fallback when the optional renderer is unavailable. [Answer me with HTML on GitHub](https://github.com/QingYunA/answer-me-with-html)

| In the new reader | Use it to answer |
| --- | --- |
| **Explanation** | What is the answer to my question, and what remains to be verified? |
| **Evidence** | Which task, acceptance criterion or recorded check supports the answer? |
| **Outcome explorer** | What contributed to this particular outcome, and what do its checks say? |
| **History** | Why did an earlier intent end, and what evidence did it leave? |

To inspect both renderings at full size, open either screenshot above or switch renderers in the [interactive report preview](https://kmerdan.github.io/pyramid-task/#report-image).

<details>
<summary>Render the released viewer from a source checkout</summary>

Run from the Pyramid Task repository root. Point `project` at a project with an existing Pyramid plan.

```bash
project=/path/to/your/project
python3 plugins/pyramid-task/scripts/pyramid.py visualize --project "$project" --output pyramid-report.html --json
```

Open `pyramid-report.html` in a browser. For a live view, run the following command and keep it running while you work.

```bash
python3 plugins/pyramid-task/scripts/pyramid.py visualize --project "$project" --live --open --json
```

</details>

## Usage guide

Ask for the action in chat or name its skill, for example `pyramid-task:inspect`.

| When you need to… | Use | What it gives you |
| --- | --- | --- |
| See what is ready, blocked or waiting for audit | [inspect](plugins/pyramid-task/skills/inspect/SKILL.md) | A next action and the reason it is eligible or blocked. |
| Start work or record a result | [take](plugins/pyramid-task/skills/take/SKILL.md) · [update](plugins/pyramid-task/skills/update/SKILL.md) | A scoped task, followed by a record of changes, checks and blockers. |
| Interrupt work and pick it up in another session | [pause](plugins/pyramid-task/skills/pause/SKILL.md) · [resume](plugins/pyramid-task/skills/resume/SKILL.md) | A saved handoff with evidence and a next action. |
| Verify one task or a set of tasks working together | [audit](plugins/pyramid-task/skills/audit/SKILL.md) | A verdict against the acceptance criteria or a list of missing prerequisites. |
| Split a large task or change direction | [expand](plugins/pyramid-task/skills/expand/SKILL.md) · [replan](plugins/pyramid-task/skills/replan/SKILL.md) | Expansion breaks down a task with the same outcome. Replanning corrects a path that cannot meet the authorized intent. |
| Run independent tasks in parallel | [orchestrate](plugins/pyramid-task/skills/orchestrate/SKILL.md) | A group of ready tasks with separate scopes and a common verification step. |
| Close this intent or start the next one | [lifecycle](plugins/pyramid-task/skills/lifecycle/SKILL.md) · [new-intent](plugins/pyramid-task/skills/new-intent/SKILL.md) | A closure record and a transition that preserves earlier work. |
| Explain a past decision or trace a file to an intent | [history](plugins/pyramid-task/skills/history/SKILL.md) | The recorded rationale, evidence and available Git provenance. |

[All skills](plugins/pyramid-task/skills) · [Planning demonstrable increments](plugins/pyramid-task/references/demonstrable-increments.md) · [Defining checks and reusing proof](plugins/pyramid-task/references/development-harness.md)

## System architecture

The coordinator asks for work through skills. The Python runtime records the plan and current task state in `.pyramid/`, derives which work is ready, and validates each change. Task updates use guards scoped to the node or audit. Plan-wide changes use the current graph context. Accepted changes append immutable events. The HTML report and generated task pages are views of these records.

![Pyramid system diagram connecting skills, model selection, task context, the runtime and the evidence ledger](docs/images/pyramid-task-logical-workflow.svg)

### How a task changes models

The four choices belong to the intent. The operation determines which model receives the next turn. Planning the recovery feature uses **Plan**, investigating input formats uses **Advise**, implementing recovery uses **Execute**, and auditing it uses **Check**. Claiming a task just records ownership.

After a routed implementation is accepted and its proof prerequisites are ready, Pyramid starts the selected Check worker with the changes and recorded evidence. The coordinator submits the resulting verdict through the guarded audit command. Implementation defects and unclassified failures go back to Execute. A diagnosed proof gap waits for an explicit Check with fresh evidence. Each worker starts with a fresh context packet. When background material exceeds the budget, the worker can request one verified excerpt from an omitted record. [Dispatch sequence](docs/architecture.md#stage-dispatch-and-memory) · [Model selection and stage memory](plugins/pyramid-task/references/model-routing.md)

[Graph and state contracts](plugins/pyramid-task/references/graph-contract.md) · [Runtime modules and tests](docs/runtime-navigation.md) · [Contributor guide](CONTRIBUTING.md) · [Release history](CHANGELOG.md) · [MIT license](LICENSE)
