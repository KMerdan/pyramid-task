---
name: pyramid-task-planner
description: Compatibility router for old Pyramid Task Planner installations. Use when a legacy `$pyramid-task-planner` invocation asks to decompose a feature, idea, architecture proposal, or new intent; delegate all planning and lifecycle mutations to the installed Pyramid Task V3 plugin or standalone skill instead of writing `docs/tasks` directly.
---

# Pyramid Task V3 Compatibility Router

Do not create task Markdown files directly. Locate the installed `pyramid-task` plugin, or the `pyramid-task-standalone` skill when the plugin is absent, and let its runtime own `.pyramid` canonical state and generated projections. With the standalone skill, read its workflow for each `pyramid-task:<name>` below.

Route requests as follows:

- First intent with no `.pyramid/plan.json`: use `pyramid-task:create`.
- New intent after an existing or completed cluster: use `pyramid-task:new-intent`.
- V2/V2.1 project data or a missing V3 manifest: stop and report unsupported format; migration is no longer available. Never fabricate the manifest or overwrite existing work.
- Current execution, audit, inspection, or lifecycle work: use the corresponding Pyramid Task V3 skill.

Treat `.pyramid/project.json` as the V3 project-format marker. `plan.json` and `state.json` are compatible canonical contracts and do not identify the installed runtime version.

If neither is available, stop and ask the user to install or enable `pyramid-task` or `pyramid-task-standalone`; do not recreate its state protocol from memory.
