# ![Pyramid Task](docs/readme/cover.en.svg)

[日本語](README.md) · [简体中文](README.zh-CN.md) · **English** · [![CI](https://github.com/KMerdan/pyramid-task/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/KMerdan/pyramid-task/actions/workflows/ci.yml) · Python 3.10+ · [Apache-2.0](LICENSE)

**Pyramid Task is a planning and verification plugin for Codex and Claude Code.** Start with what a user needs to do. Work backward to the tasks that make it possible, then test the pieces together. A new session can see which behaviors passed and which still need a check.

[How it works](#how-the-pyramid-works) · [Install](#install) · [First prompt](#first-prompt) · [Architecture](#system-architecture) · [Integrations](#integrations)

## How the pyramid works

A user uploads a CSV with 100 unique contacts. The connection drops halfway through. Can they safely upload the same file again?

**Plan from the top down.** Put the goal at the top of the pyramid. Identify the outcomes someone can demonstrate, then break each outcome into concrete tasks.

| Layer | Question | CSV example |
| --- | --- | --- |
| Intent | What should the user be able to do? | Retry an interrupted import safely. |
| Outcomes | What would we see if it worked? | Saved contacts appear only once. Every remaining contact is added. |
| Tasks | What do we need to build and test? | Recognize saved rows by contact ID. Write a test that interrupts the import and retries it. |

**Verify from the bottom up.** Once the individual changes pass their checks, test them together. Stop the import just after row 50 is saved, upload the same file again, and compare the stored IDs with the original CSV.

> **100 rows can still mean one missing contact.** If ID `050` appears twice and `051` is missing, the test fails. An independent reviewer checks that each of the 100 original IDs appears exactly once.

## Install

Use Python 3.10 or later. Run the commands for your host, then start a new session in your project.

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

<a name="run-your-first-intent"></a>
## First prompt

In a project without a Pyramid plan, paste this into your agent chat.

```text
Use pyramid-task:create to plan a CSV import that can recover from a failure.
Retrying the same file must leave exactly one record per contact ID.
Show me the first available task and how we'll test an interrupted import.
```

Review the plan, then ask your agent to take one ready task, make the change, and record the tests it ran. Dependencies determine which tasks can start. If the retry test fails, the import still needs work even if each change passed its own tests.

<a name="resume-work-with-prior-evidence"></a>
**Picking up work in a new chat?** Open the same project and ask where to resume.

> Use pyramid-task:inspect to check the last handoff. Which behaviors did we test, and what still needs verification?

<a name="try-the-example"></a>

<details>
<summary>Run a local demo without installing the plugin</summary>

Use Git, Python and a POSIX shell to try the bundled recovery example. It creates a temporary project and makes no model calls.

```sh
git clone https://github.com/KMerdan/pyramid-task.git
cd pyramid-task
demo="$(mktemp -d)"
pyr=plugins/pyramid-task/scripts/pyramid.py
python3 "$pyr" create --project "$demo" --actor demo \
  --plan plugins/pyramid-task/assets/example-plan.json >/dev/null
python3 "$pyr" inspect --project "$demo" --summary
python3 "$pyr" visualize --project "$demo" --output "$demo/report.html"
echo "$demo/report.html"
```

`ready` should list only `RESEARCH-101`. Open the printed HTML file in a browser to see why the other tasks are waiting.

</details>

## System architecture

![Agents report changes and tests. The Python CLI checks and saves the project records that power the progress views.](docs/readme/architecture.en.svg)

The agent proposes a plan and decides how to test it. The Python CLI checks dependencies and saves the plan, owners, results and handoffs in your project's `.pyramid/` directory. The next session can trace each task back to the goal it supports.

[See a progress view](docs/images/pyramid-task-map.png) · [Interactive walkthrough](https://kmerdan.github.io/pyramid-task/#walkthrough) · [Planning outcomes](plugins/pyramid-task/references/demonstrable-increments.md) · [Test evidence](plugins/pyramid-task/references/development-harness.md)

## Integrations

Pyramid Task works on its own from planning through verification. Add these tools for team coordination or a live view of your work.

![Crew coordinates work. Monitor reads the project and shares the results with the Orca sidebar.](docs/readme/together.en.svg)

- [Pyramid Crew for Orca](https://github.com/KMerdan/pyramid-crew-orca) assigns implementation and review to separate agents.
- [Pyramid Monitor](https://github.com/KMerdan/pyramid-monitor) tracks progress for each registered worktree and produces weekly reports.
- [Pyramid Monitor for Orca](https://github.com/KMerdan/pyramid-monitor-orca) displays Monitor's readings for the active worktree in the Orca sidebar.

---

[Skills](plugins/pyramid-task/skills/) · [Architecture](docs/architecture.md) · [Contributing](CONTRIBUTING.md) · [Changelog](CHANGELOG.md) · [Releases](https://github.com/KMerdan/pyramid-task/releases)
