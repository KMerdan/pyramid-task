# Runtime navigation

Start with the row for the changed behavior. Read its implementation and matching test; expand to concrete dependencies when the change consumes them. The compatibility facade is an API lookup, not required reading for pure-rule work. Full import closures and unmet budgets are in the [final report](releases/4.2.1.md), separately from this navigation guide.

| Change | Implementation entry | Verification entry |
| --- | --- | --- |
| Intent model selection and host identity | `pyramid_cli_models.py`, `pyramid_model_policy.py`, `pyramid_model_hosts.py` | `test_model_routing.py` (catalog, alias pinning, reroutes) |
| Stage memory, receipt and automatic Check | `pyramid_stage_context.py`, `pyramid_stage_dispatch.py`, `pyramid_model_receipts.py`, `pyramid_stage_runner.py` | `test_model_routing.py` (byte budget, excerpt recovery, stale output, pending checks) |
| Check authorization and saved stops | `pyramid_check_holds.py`, `pyramid_check_legacy.py`, `pyramid_interruptions.py` | `test_check_authorization.py` (both entry points, 5.3 stops, process exits), `test_open_findings.py` (5.3 receipts) |
| Model change for an active intent | `pyramid_model_reselect.py`, `pyramid_open_findings.py` | `test_reselection_workflows.py`, `test_open_findings.py` (what the preview lists) |
| Model activity, attempt provenance and optional estimates (`models activity`) | `pyramid_model_activity.py`, `pyramid_activity.py`, `pyramid_cli_models.py`, `pyramid_model_receipts.py`, `pyramid_stage_dispatch.py`, `pyramid_usage.py`; schemas `model-activity.schema.json`, `model-run.schema.json` | `test_model_activity.py`; see [model activity and provenance](model-activity-provenance.md) |
| State, guard, ownership | `pyramid_state.py`, `pyramid_errors.py` | `test_runtime_modularization.py`; named guard/claim cases in `test_runtime.py` |
| Replan / expansion candidate | `pyramid_topology.py`, `pyramid_validation.py` | `test_validation.py`, `test_runtime_modularization.py` |
| Plan/assurance errors | Ordered phases in `pyramid_validation.py`, `pyramid_assurance_contracts.py` | `test_validation.py`, `test_assurance_modularization.py` |
| Packet / graph / Markdown values | `pyramid_projection.py` | `test_runtime_modularization.py` |
| Paths, lock, JSON, event/head commit | `pyramid_files.py`, `pyramid_storage.py` | `test_storage_modularization.py` (real processes/faults) |
| Graph-last / report publication | `pyramid_publication.py` | `test_storage_modularization.py`, existing publication cases in `test_runtime.py` |
| Handoff values and read/write | `pyramid_handoff.py`, `pyramid_handoff_io.py` | Handoff/pause/recovery cases in `test_runtime.py`, `test_task_modularization.py` |
| Current intent and node status | `pyramid_queries.py`, `pyramid_status.py` | `test_delivery_status.py` |
| Isolated submission scope | `pyramid_submission_scope.py`, `pyramid_task_commands.py` | `test_submission_scope.py` |
| Disposable build outputs | `hosts/task_scratch.py`, `pyramid_resources.py` | `test_task_scratch.py` |
| Changed-file rules and inspection effects | `pyramid_changes.py`, `pyramid_change_io.py` | `test_task_modularization.py`, assurance/scope cases in `test_runtime.py` |
| Claim / update / audit / pause / amend / reopen | `pyramid_task_commands.py`, `pyramid_results.py`, `pyramid_proof_io.py` | `test_task_modularization.py`, `task_modularization_support.py` |
| Create / replan / expand / close | `pyramid_plan_commands.py`, `pyramid_plan_bundle.py` | `test_plan_modularization.py`, `plan_modularization_support.py` |
| Archive / reset / restore / clean / new intent | `pyramid_plan_lifecycle.py` | `test_plan_modularization.py`, lifecycle cases in `test_runtime.py` |
| Assess / impact | `pyramid_assurance_commands.py` | `test_plan_modularization.py`, brownfield cases in `test_runtime.py` |
| Project / history / diff / readiness queries | `pyramid_queries.py`, `pyramid_project_queries.py` | `test_query_modularization.py`, `query_modularization_support.py` |
| Project and worktree identity (`inspect --identity`) | `pyramid_identity.py`, `pyramid_identity_io.py`, `pyramid_worktree.py`, `hosts/git_worktree.py`, `pyramid_cli_queries.py`; schemas `identity-observation.schema.json`, `identity-decision.schema.json` | `test_identity.py` (shared fixture `tests/fixtures/identity/cases.json`), `test_identity_reselection.py` (unfinished model change), `test_parallel.py` (pure-module facade boundary); see [identity contract](identity-contract.md) |
| Project rule authority, revision, and retirement (`inspect --rules`) | `pyramid_rules.py`, `pyramid_rule_io.py`, `pyramid_state.py`, `pyramid_validation.py`, `pyramid_plan_commands.py`, `pyramid_plan_lifecycle.py`, `pyramid_plan_bundle.py`, `pyramid_cli_plan.py`, `pyramid_cli_queries.py`; schemas `rule-view.schema.json`, `new-intent-preview.schema.json`, `plan.schema.json`, `state.schema.json`, `event.schema.json` | `test_principle_authority.py`, `test_parallel.py` (pure-module facade boundary); guide [Project rule authority](project-principles-authority.md) ([简体中文](project-principles-authority.zh-CN.md)) |
| Approved execution and closure | `pyramid_probe_spec.py`, `pyramid_probe.py`, `pyramid_probe_worker.py`, `pyramid_probe_gate.py`, `pyramid_trust.py`, `pyramid_close_verify.py` | `test_execution_probes.py`, `test_close_verify.py`, `test_trust.py`, [paired replay and limitations](soundness-record.md) |
| Read-only observation snapshot (`inspect --snapshot`) | `pyramid_snapshot.py`, `pyramid_snapshot_io.py`, `pyramid_cli_queries.py`, `pyramid_queries.py`, `pyramid_storage.py`, `pyramid_checkpoint.py`; schema `schemas/snapshot.schema.json` | `test_snapshot.py`; see [observation snapshot](observation-snapshot.md) |
| Opt-in run explanation / readiness summary | `pyramid_verification.py:query_harness`, `pyramid_output.py:readiness_summary`, `pyramid_cli_queries.py`; response `schemas/proof-inspection.schema.json` | `test_proof_inspection.py`, real consumer-growth subprocess case in `test_verification.py`; unchanged acceptance validators |
| Line coverage evidence and audit/closure gate | `pyramid_coverage_collect.py`, `pyramid_coverage_inputs.py`, `pyramid_coverage_io.py`, `pyramid_coverage_reports.py`, `pyramid_coverage_policy.py`, `pyramid_coverage_planning.py`; `schemas/coverage-evidence.schema.json`, `schemas/coverage-status.schema.json` | `test_coverage_evidence.py`, `test_coverage_reports.py`, `test_coverage_planning.py`, `test_resource_schedule.py`, `tools/check_coverage_compatibility.py`; guide [Coverage enforcement](coverage-enforcement.md) ([简体中文](coverage-enforcement.zh-CN.md)) |
| Local test and coverage summaries (`measure`) | `pyramid_measurements.py`, `pyramid_measurement_reports.py`, `pyramid_coverage_inputs.py`, `schemas/measurements.schema.json` | `test_measurements.py`, [Import existing reports](../plugins/pyramid-task/references/code-coverage.md#import-existing-reports-for-monitor) |
| CLI flags / dispatch / output | `pyramid_cli_options.py`, `pyramid_cli_plan.py`, `pyramid_cli_task.py`, `pyramid_cli_queries.py`; entry `pyramid.py` | Query/CLI independent oracle; CLI cases in `test_runtime.py` |
| History contract / loaded read model / durable ledger | `pyramid_history_contracts.py`, `pyramid_history_model.py`, `pyramid_history.py`; read-only root/lock guard in `pyramid_files.py`, `pyramid_queries.py`, `pyramid_schedule.py` | `test_history_modularization.py`, `test_history_read_only.py`, history/recovery cases in `test_runtime.py`; see [read-only history guide](history-read-only.md) |
| Freshness / blockers / explicit defaults | `pyramid_assurance_rules.py`, `pyramid_assurance_defaults.py`; clock compatibility in `pyramid_assurance.py` | `test_assurance_modularization.py` |
| Requested repository footprint | `pyramid_assurance_io.py` | Footprint oracle and ordinary-query no-scan traps |
| Observer values / resource assembly / live service | `pyramid_observer.py`, `pyramid_visualizer.py`, `assets/observer.html`, `assets/live.js`, `pyramid_live.py` | `test_observer_modularization.py`, existing static/live `.cjs` smoke and actual image review |
| Opt-in dependency analysis | `pyramid_dependencies.py`, `pyramid_proof_analysis.py`, `pyramid_benchmark.py` | `test_dependencies.py`, `test_proof_analysis.py`, hash-bound corpus benchmark |

All Python filenames above are under [plugin scripts](../plugins/pyramid-task/scripts/), tests under [plugin tests](../plugins/pyramid-task/tests/). Existing runtime test IDs remain valid apart from the one documented [S1 mapping](releases/4.2.1.md#compatibility-and-verification). Support files define fixture/oracle inputs; their full inherited setup is counted in the context report.

The transaction route is command → explicit value checks → locked storage reread/guard → event/state/head commit → graph-last publication → read projection. History ledger append/repair has its own durability route. Immutable named TaskPorts/PlanPorts/QueryPorts preserve old fault/clock seams; they are not arbitrary transition registries. Defaults bind concrete lower owners. Pure modules do not import the facade or perform file/clock/process access.

Use the [architecture](architecture.md) for authority and integration rules. Read the [release qualification](releases/4.2.1.md) for measurements and limits; historical stage evidence is retained separately. Optional dependency scanning is explicit; normal queries neither discover ast-grep nor traverse the repository. Large dependency/verification/parallel implementations and the historical runtime test fixture remain intentionally outside this refactor's additional splitting scope.

## Local operations in 4.6

| Behavior | Implementation | Coverage |
|---|---|---|
| Dispatch and resource declarations | `pyramid_schedule.py`, `pyramid_resources.py`, `pyramid_resource_contract.py`, `pyramid_local.py` | `test_resources.py`, `test_resource_schedule.py` |
| Private incremental inventory store | `pyramid_inventory.py`, `pyramid_inventory_io.py`, `pyramid_schedule.py`; schema `schemas/inventory-record.schema.json` | `test_inventory.py`; see [private inventory store](private-inventory-store.md) |
| Optional native operations | [Git host](../plugins/pyramid-task/hosts/git_worktree.py), [Docker host](../plugins/pyramid-task/hosts/docker_host.py) | `test_git_worktree_host.py`, `test_docker_host.py` |
| Inventory, archive eligibility and packaging | `pyramid_cli_storage.py`, `pyramid_storage_plan.py`, `pyramid_packing.py`, `pyramid_pack_io.py` | `test_storage_plan.py`, `test_storage_packs.py` |
| Directory retirement, materialization and recovery | `pyramid_cold.py`, `pyramid_storage_transaction.py` | `test_storage_cold.py`, `test_storage_qualification.py` |

Archive and qualification tests live under [maintainer tests](../tools/tests/). The [release notes](releases/4.6.0.md) link the benchmark and downgrade procedure.

## Standalone skill packaging

| Behavior | Implementation | Documentation |
| --- | --- | --- |
| Self-contained skill router and installer (`build`, `install`, `verify`, `rollback`, `uninstall`) | [standalone skill](../compat/pyramid-task-standalone/SKILL.md), [pyramid_skill.py](../compat/pyramid-task-standalone/scripts/pyramid_skill.py), `pyramid_runtime_pin.py` | [Standalone skill installation](standalone-skill.md) ([简体中文](standalone-skill.zh-CN.md)), [Standalone runtime baseline](standalone-baseline.md) |
