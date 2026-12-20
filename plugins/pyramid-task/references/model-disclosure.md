# Choose what a model sees

Use the smallest packet that can do the work. Keep raw diagnostic logs and proof files local. Prepare sanitized observations, minimal interfaces and synthetic reproducers. Never send credentials, user conversations, account configuration or unrelated projects. Respect the actual user decision and host policy throughout.

| Context profile | Automatic input | Appropriate use |
| --- | --- | --- |
| `minimal` | Draft format, profile, role and operation only | A self-contained example or algorithm |
| `task` | Also the current title, purpose, non-goals, write scope, acceptance criteria and required evidence | Intermediate implementation proposals or a targeted helper |
| `full` (default) | Existing contract, dependencies, evidence and scoped history | Terminal work, required reviews, planning and independent Check |

Drafts require a node and `work`, `review` or `advise`. Supply every necessary constraint, known counterexample and relevant interface in the explicit input. Put original evidence and its locator mapping in the coordinator's local files. The worker receives only the prepared input and draft fields. The host still starts in the project working directory and can add metadata. Do not claim an anonymous session or assume a local model.

A draft is a proposal under `proposal`. Preserve unresolved findings locally. Recheck patches against the complete contract and run tests on the integrated candidate. Finish through normal full-context work and independent audit. Draft receipts cannot satisfy those submissions. Do not combine drafts with changes-only excerpts. A request for more context stops without sending history. Decide what additional material is necessary and authorized before preparing a new request.

## Preview a draft locally

Use the actual project, selected host and node. Replace the example recipient with a non-secret provider/account label. Declare every input category using `--data-class` repeatedly as needed. The choices are `synthetic`, `interface`, `source`, `test-results`, `evidence` and `other`.

```sh
python3 scripts/pyramid.py models preflight --project ROOT --host codex \
  --operation work --node NODE --context-profile minimal --input INPUT \
  --recipient PROVIDER_LABEL --data-class synthetic --json
```

Inspect `disclosure` for the destination, binding digest, automatic fields and their UTF-8 sizes, explicit input categories and counts of local paths. The path filter covers common machine-local prefixes. It cannot detect all paths, secrets, private code, accounts or third-party data. Verify the actual host account and inspect the input. Data classes and recipient labels are declarations by the coordinator.

Both draft profiles replace recognized project prefixes and local file locations with aliases. Use `--show-prompt` to inspect the exact draft text locally. Protect that output like source code. If the supplied text changed, verify the aliases preserve semantics and pass `--expected-prompt-sha256` with the preview's `prompt_sha256` to `models run`. This pin is also available for other requests. A changed prompt or a request for additional context requires a fresh preview. Prepare an explicit safe example if path spelling itself matters. Full evidence remains unchanged.

## Carry a decision across sessions

At model selection or a genuine scope change, state the receiving provider, account label, models, material categories, intended tasks and exclusions. Refer to an existing explicit decision if it covers this work. Never infer data sharing consent from a model choice, prior success or a task handoff. Request clarification only for uncovered material. An exact decision applies to the reviewed text. Reuse across different inputs requires explicit authorization covering that category and purpose.

Keep preview metadata and a decision file in a private local directory outside the repository. Save the preflight JSON without `--show-prompt` as PREVIEW. Only after an explicit decision, record the user's actual choice and an opaque reference to it.

```sh
python3 scripts/pyramid.py models consent --project ROOT --host codex \
  --preview PREVIEW --decision DECISION --reference MESSAGE_ID --consent-file RECORD --json
```

- Use `allow-prompt` for the exact prompt. Only use `allow-scope` for expressly authorized draft categories within the same project, node, guarded revision, host, account label, model, operation, policy, profile and automatic context. Unclassified material cannot use this option.
- Use `denied` or `revoked` to hold a scope. Keep the same record for a withdrawal. Never reverse a denial without a new explicit decision. Record a host refusal in the handoff and stop the affected operation. A local note cannot override the host.
- Pass `--consent-file RECORD` to both preflight and run with the same declarations. Preserve that reference in the private handoff. Check `disclosure.consent`. A matching decision avoids asking the same question again while its conditions still hold. A missing, changed, denied or revoked record stops a tracked run before worker launch. Never drop the file or change labels to work around a refusal. Continue unrelated authorized work.
- Record comparison is optional and local to these commands. It does not authenticate user messages or inspect host account state. It never grants host approval, launches a worker or changes audit policy. Automatic Check uses its original full route. Verify the material for that route before submitting an implementation.

For the actual call replace `preflight` with `run`, omit `--show-prompt`, include any required preview pin and supply a fresh `--output` file. Keep the profile, host, node, input and applicable consent record unchanged.
