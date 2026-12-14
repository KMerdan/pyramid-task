# Explicit layout upgrade

Keep the legacy layout until the owner schedules a maintenance window. Stop all writers, viewers and model dispatches. Back up the whole project privately, including .pyramid. Keep it out of Git. Require local advisory locking and a same-filesystem staging area. Recover pending history first. Finish or release active work. Resume held work through its normal ownership guard before attempting migration. Compile projections and validate the project.

Run from the plugin directory with an absolute project root.

```sh
python3 scripts/pyramid_workspace.py layout --project ROOT
python3 scripts/pyramid_workspace.py layout --project ROOT --action apply --actor OWNER --source DIGEST
python3 scripts/pyramid.py validate --project ROOT --json
```

Use the preview source digest. Review required space and keep the digest until rollback is no longer needed. V5 moves graph and ready to .pyramid/views. Resolve them through project_paths or compile output. Keep all canonical plan, state, history, receipt and proof paths. Existing V3 writers reject the new manifest. The migration records the operator and requires a verified local copy. Treat layout-backup as private. It contains both snapshots and can be large.

On interruption repeat apply with the same digest or run the command below. While the journal exists, keep writers stopped. A successful rollback restores the original bytes and retires the temporary backup. After any new publication, including recompilation, the digest guard can refuse rollback. Preserve newer data and reconcile from a separate copy. Never overwrite current work. Confirm validation and expected projection paths before reopening writers.

```sh
python3 scripts/pyramid_workspace.py layout --project ROOT --action rollback --actor OWNER --source DIGEST
```

A project can stay on V3. Older software cannot enforce new audit semantics. Keep projects using adaptive decisions on the current runtime, even when the physical layout has not been upgraded.
