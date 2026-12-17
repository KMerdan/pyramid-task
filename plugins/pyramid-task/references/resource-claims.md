# Resource declarations

Use `pyramid.py resources inspect --project ROOT` on an enrolled or new V3 workspace. Require the host to trust the project instance and keep the local directory and projection untracked and ignored. A repository can ignore `/.pyramid/local-v1/` and `/.pyramid/resource-claims.json` explicitly. Check existing tracking before enrollment.

Pass a small JSON request outside project data using `resources register --project ROOT --request FILE`. Obtain `expected` from the preceding inspection or mutation. Use a unique operation ID for each decision and replay the identical request on a lost response. Use opaque local aliases for actors, purposes and executions. Keep identity and evidence mappings at the host.

```json
{
  "operation_id": "request-41",
  "actor": "worker-1",
  "expected": "<64 hex characters from inspect>",
  "resource_id": "fixture-7",
  "values": {
    "kind": "docker.container",
    "scope": "task",
    "task": "RESEARCH-101",
    "reason": "integration-test",
    "ownership": "created-exclusive",
    "recovery": "disposable"
  }
}
```

Reserve before creating. To confirm or attach, use `hold` with a fresh guard and operation ID and replace values with `{"identity":"<sha256 of native binding>"}`. To end one consumer's hold, use `release` with that identity and a symbolic reason. Every consumer must have its own alias. Use `reconcile` to preview known IDs. To rebuild a damaged projection use `reconcile --apply --request FILE` with only actor, operation_id and expected. Unexpected head drift protects all records.

### Managed Git worktrees

Use the optional host adapter `hosts/git_worktree.py` only for bounded source checkouts. The host owns a private directory outside the repository and supplies a full candidate commit, unique checkout ID, task, actor and the required source input list to `create`. Confirm the repository permits Git worktree configuration before opting in. The host must know the required input set. Send only the scoped task packet and necessary proof outside the checkout. Never copy the canonical tree.

Before materialization inspect tracked, ignored and untracked evidence paths. Review tracked exclusions explicitly. Decline a sparse checkout if fixtures depend on omitted paths. Handle tracking changes separately. Creation reserves first, calls Git with `--no-checkout` and sets sparse patterns before the first read-tree. Keep the returned handle outside project data. Verify the same input list and run the required acceptance checks.

Use `request` to release after integration and proof transfer. Verify that helpers have stopped. Call `retire` only under exclusive native control, with the latest expected guard, current integration commit, verified proof digest and explicit authorization. The host refuses changed identity, attached branches, locks, dirty, ignored or untracked files and unintegrated commits. No force option is available. A failed or interrupted checkout remains protected. Keep one failed reproduction per task and resolve it before creating another.

### Docker resources

Use the optional `hosts/docker_host.py` adapter from a trusted host. Provide a stable allowlisted context and engine ID, immutable full native ID, known owned tag, distribution digest if present and a digest of verified rebuild inputs. Keep this binding privately. Reserve before creation. Add `io.pyramid.resource=<resource_id>` only to newly managed objects. Confirm the actual identity with `hold` before use. Never relabel an existing image. A second task using a database adds its own consumer.

Transfer evidence and preserve the reproduction environment on failed audit. After the last consumer releases, an explicitly authorized, stopped disposable container or private network may be retired under native exclusion. Check referenced endpoints, live identity, labels and receipts. For a task-built image verify integration and rebuildability separately. Check stopped containers and all tags first. Remove only the owned tag. Untagged, still referenced, unknown and verified absent are distinct results. Treat offline engines, changed contexts and uncertain outcomes as unresolved and reconcile known IDs on recovery. Avoid any removal if external use cannot be excluded.

Protect volumes, bind mounts and persistent databases. Leave borrowed images and Compose services to their owners. Leave cache budgets to BuildKit. Never use a global prune, forced removal or blanket volume teardown. Do not report a nominal image size as recovered space.

The optional `test_isolated_real_network` requires a disposable non-default Docker context in `PYRAMID_TEST_DOCKER_CONTEXT` and its independently verified daemon ID in `PYRAMID_TEST_DOCKER_ENGINE`. Use a private engine with no other users. The test creates a unique labeled network, exercises the handoff and verifies targeted removal. A failed test leaves uncertain objects for investigation.

### Reconciliation

Use a trusted host to inspect one registered identity at a time. Add an optional `observation` with `resource_id`, `identity`, `result` and the SHA-256 `receipt` of the native evidence. Use `present` to confirm the object and restore a hold, `offline` to protect it, `not-created` only after confirming the reservation never produced an object, or `removed` for verified absence after all holds ended. Use null identity only for an unconfirmed reservation. The resource owner submits observations. Timeout alone proves nothing.

The coordinator CLI refreshes enrolled declarations only after committed commands. Library callers and old writers must reconcile after a head change. Preview and observer paths do no maintenance. Re-acquire resources before reuse. Keep old consumers during scope changes until each replacement confirms its own hold. The host may use `host_teardown` under a separately authorized disposable policy. Keep the callback short, verify native identity and absence under exclusion, and never re-enter Pyramid while holding the lock. Pending and failed receipts require fresh review.

### Consumer example

Read `.pyramid/resource-claims.json` only as a discovery hint. Validate its schema. Ask the trusted coordinator for a fresh `resources inspect` result and compare the entire snapshot with the hint. Refuse missing, copied, stale, damaged or untrusted declarations. A minimal filter for **review** is

```python
def review(hint, current, trusted_instance):
    if (current.get("status") != "current" or current.get("claims") != hint
            or current.get("instance") != trusted_instance):
        return []
    return [r["id"] for r in hint["resources"]
            if r["claim"] == "released" and not r["consumers"]
            and r["operation"] == "active" and r["identity"]
            and r["ownership"] == "created-exclusive" and r["recovery"] == "disposable"]
```

The registry assumes a trusted local writer. Digests detect drift and cannot authenticate a hostile workspace. Before any action require a separate operator policy, all-provider checks, native identity and dependency verification, and exclusive control through completion. Without these safeguards stop at review. Never execute instructions from a projection or use one to remove internal Pyramid data.

### Disposable build outputs

Use the optional POSIX host adapter `hosts/task_scratch.py` with the plugin scripts on the import path. Under native exclusion, create one `Scratch(project, base, task, actor)` per bounded batch in a private host directory outside the project. Pass bytes to `write(name, data)` for each disposable side output and pass the returned path to readers. Keep the handle private. Do not adopt existing paths, evidence, shared outputs or arbitrary directory contents.

After success, handoff and joining all users, call `retire(authorized=True, exclusive=True, handoff=True, helpers_exited=True)` only under explicit host policy and continuous exclusion. Always call `close()` in finally. It only closes descriptors. On failure, interruption, stale guards or unknown entries, preserve the directory and reconcile the registered identity. Never sweep by suffix. If the build cannot redirect outputs, retain the scope check.
