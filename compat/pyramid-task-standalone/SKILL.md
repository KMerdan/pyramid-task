---
name: pyramid-task-standalone
description: Run Pyramid Task V3 from a self-contained skill with no plugin installed. Use to plan, claim, update, pause, resume, audit, close, inspect or visualize .pyramid work when no pyramid-task plugin skill is available, or when the user asks for the standalone copy. Also use to install, verify, roll back or remove this skill.
---

# Pyramid Task standalone

Resolve every path below from this skill's directory.

## Handle maintenance first

For a request to install, repair, upgrade, verify, roll back or remove the standalone copy, follow `references/installation.md` and stop there, even when the plugin is installed. Do not require a passing `verify` before installing, repairing, rolling back or removing.

## Choose one runtime

For all other requests, use this copy when the user asks for the standalone copy or names `pyramid-task-standalone`, or when no `pyramid-task:*` plugin skill is available in this session. Otherwise use the plugin skills and stop here. Keep one runtime for a task. Tell the user before switching runtimes on an existing project.

## Verify once per session

```bash
python3 scripts/pyramid_skill.py verify --project <project-root>
```

Require Python 3.10 or later; substitute that interpreter for `python3` here and in every workflow command. Stop on failure, report the printed error and repair through `references/installation.md`.

## Route to one workflow

Read only the workflow that matches the request, then follow it.

| Request | Read |
| --- | --- |
| First plan from an intent | `.runtime/skills/create/SKILL.md` |
| Another goal after a finished plan | `.runtime/skills/new-intent/SKILL.md` |
| Status, readiness, evidence gaps, usage | `.runtime/skills/inspect/SKILL.md` |
| Claim ready work | `.runtime/skills/take/SKILL.md` |
| Progress, blockers, completion, release | `.runtime/skills/update/SKILL.md` |
| Hand off claimed work | `.runtime/skills/pause/SKILL.md` |
| Continue paused or interrupted work | `.runtime/skills/resume/SKILL.md` |
| Acceptance decision | `.runtime/skills/audit/SKILL.md` |
| Close, reopen, archive, reset, restore | `.runtime/skills/lifecycle/SKILL.md` |
| Baseline an existing system | `.runtime/skills/assess/SKILL.md` |
| Change impact, findings, scope drift | `.runtime/skills/impact/SKILL.md` |
| Revise the path or proof contracts | `.runtime/skills/replan/SKILL.md` |
| Split one broad task | `.runtime/skills/expand/SKILL.md` |
| Review and reduce a plan | `.runtime/skills/simplify/SKILL.md` |
| Coordinate several ready tasks | `.runtime/skills/orchestrate/SKILL.md` |
| Past intents, provenance, replay | `.runtime/skills/history/SKILL.md` |
| Observer or graph report | `.runtime/skills/visualize/SKILL.md` |

Inside those files, resolve relative paths from the file's own directory, so `../../scripts/pyramid.py` is `.runtime/scripts/pyramid.py`. In reference files, resolve a bare `scripts/pyramid.py` from `.runtime`. Where they name `pyramid-task:<name>`, read `.runtime/skills/<name>/SKILL.md`.
