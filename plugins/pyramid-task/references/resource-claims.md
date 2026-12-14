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
