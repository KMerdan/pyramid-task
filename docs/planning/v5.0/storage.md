# Storage contract and compatibility baseline

The v4.4 reference is 7413cae. Project format V3 supports plan schema 1 and harness schema 2. Reject earlier missing manifests before creating a lock. Read from a verified snapshot using project_paths and load_project. Treat the project root as the isolation boundary. Never publish raw artifacts, customer records, local paths or receipts with documentation.

| Logical identifiers and paths | Writer and lifetime | Integrity, recovery and sharing |
| --- | --- | --- |
| project.json, plan.json, state.json, baseline.json, assurance.json | create, topology, lifecycle and task commands under project lock, active intent | head file hashes and context. Restore the whole snapshot together. Share only authorized requirements. |
| head.json, events/ | storage publication, immutable events per intent | graph version and chained digests. Preserve event order and restore the matched head. Never regenerate facts from projections. |
| lock, handoffs/ | exclusive process lock, pause/resume | Lock lifetime is the open descriptor. Keep its inode stable. Preserve hash-bound handoffs through recovery. Private. |
| reports/, dossiers/ | proof runner and lifecycle, durable claim lifetime | head collection hashes and proof references. Restore original bytes, including proof-artifacts. Restricted. |
| model-runs/ | dispatcher, durable provenance | Verify accepted output bindings against host, guard and policy. Preserve original receipts. Never treat a loose file as approval. |
| history/records, head and transaction | history append, cross-intent | Immutable start, chronicle and binding chain. Recover prepared transactions via history repair. Rebuild index only. |
| archives/ | lifecycle, retained snapshots | Validate archived project and manifest before restore. Keep source until explicit disposition. |
| graph.json, ready.json, pyramid.html, docs/tasks, history/index.json | compiler, renderer and indexer, disposable | Rebuild from verified sources. Consumers check current context. Review rendered content before sharing. |

Resolve identity by project root, plan_id and intent ID, then stable requirement, node, criterion, asset or evidence ID. A revision scopes a claim. A graph version alone cannot identify its source. Anchor user outcomes in the start plan and explicit subsequent authorizations. Engineering assumptions remain revisable. Retain original decisions and reasons through revision events. Follow source_requirements, proof bindings and verification inputs to affected consumers. Read across intents only through the same project's verified ledger. The runtime owns publication. Skills judge meaning.

## Reproduction

Run unittest discovery on test_v5_storage.py. Build the example locally, exercise active, held, completed and archived paths, compare the CLI validation result and every file digest before and after reads, then corrupt a copy. The fixture uses no host model. Existing harness, brownfield, unsupported-format and history recovery tests cover the other boundaries. Record elapsed process time per run rather than comparing timestamps in generated files. Human prompts, model calls and rework in this synthetic baseline are zero. Live provider costs remain unknown.
