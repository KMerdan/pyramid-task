# Independent reviews and interruption recovery

## Preserve one runtime for long work

For a long job spanning upgrades, use a fresh private directory outside the project and disposable plugin caches. Keep its parent directory local and trusted.

```sh
python3 scripts/pyramid.py models pin --project ROOT --host codex --directory PRIVATE_DIR --json
python3 PRIVATE_DIR/pinned.py inspect --project ROOT --status NODE --json
```

Use the returned entry for subsequent CLI commands. Record the entry, version and content digest in the local handoff. The copy includes scripts, host helpers, schemas, assets, references and skills. It excludes project data, host accounts, model installations and Python itself. The launcher checks the files, project identity and format. On mismatch preserve progress, check the trusted original and resolve compatibility before any switch. A local digest detects accidental drift. It cannot authenticate a compromised directory.

## Independent node helpers

Keep the candidate and scope fixed. Use a distinct output path per helper. Sequence follow-up work that depends on another answer. For full node reviews and advice, join all assigned outputs before acting.

```sh
python3 scripts/pyramid.py models collect --project ROOT --host codex --node NODE --artifact LEFT --artifact RIGHT --json
```

Confirm that every assigned helper returned. The command checks each original path, output digest, model receipt and current task guard. It returns the supplied results in order, including conflicting findings and identical answers. It never votes, certifies completeness or changes task status. Inspect both automatic context and prompt identity. Different instructions may be intentional. Separately check candidate fingerprints and evidence freshness. Resolve disagreements against the evidence and retain unresolved risks. Keep this report local.

A helper can finish after another helper has added notes. Pyramid revalidates the original packet against fresh authoritative inputs. For note-only additions it preserves advisory results and merges unseen sibling notes. A later sequential update replaces that operation's notes. An explicit sequential empty list clears them. Inspect the original files even when notes are empty. Older single-note receipts remain readable. Keep one runtime for the entire batch.

If full work misses a concurrent work or review observation, the response has `reconciliation.status=draft-only`. Inspect the proposal and the unseen observations. Reuse valid investigation and edits, recheck the candidate, and obtain a current full result before submission. Formal audits, planning, changes to task ownership or contracts and context retrieval keep their strict checks. Drafts and excerpt reviews never count as full helpers.

## Prepare the request

```sh
python3 scripts/pyramid.py models budget --project ROOT --host codex --operation review --node NODE --json
python3 scripts/pyramid.py models preflight --project ROOT --host codex --operation review --node NODE --input INPUT --json
```

Use the actual operation, profile and budget. For a pending independent Check use `--operation audit`. The minimum includes all required fields, JSON syntax and background references. Per-field counts cover serialized values only. When `fits` is false the local preview shows the smallest complete context. Inspect the shortfall and remove avoidable duplication. Only use the displayed minimum as an explicit `--context-bytes` value if the material and recipient are authorized. The runtime never expands a real request automatically. A changed packet requires a fresh preview when pinning the prompt. Follow [model disclosure](model-disclosure.md).

## Recover without guessing

Check the returned interruption category. When a host stops a command before Pyramid starts, inspect the original error locally. For a saved individual error, use the following command.

```sh
python3 scripts/pyramid.py models diagnose --project ROOT --host codex --input LOCAL_ERROR --json
```

Treat this as advisory classification. It never transmits, authorizes, retries or records the supplied text. Respect the host's original decision. Separate missing evidence, unsafe side effects, scope changes and policy stops from review timeouts and service availability. Verify whether the previous command ran. Preserve the last confirmed checkpoint and continue independent work. Never retry a denied action unchanged. Ask only for new authority actually required.

A direct audit and an automatic Check share a local record for the same implementation. Broad scans, unrelated submissions, replans, model changes and archive restores leave stopped work waiting. Read `denied` first. Use `category` only for the cause.

- After a refusal (`denied: true`), review the current recipient and payload with the owner.
- If the outcome is `unconfirmed`, check whether the host already ran the request and fix any write error.
- After a `context-request`, review the requested record and preview the next packet with `models preflight --operation audit`. If the error then says that one context retry is available, the worker asked for a second record. Another approval alone sends the same packet. Add the missing evidence to the `--input` of the next authorized direct audit.
- In each case above follow the [one-time retry procedure](model-routing.md#automatic-check-after-implementation) with the current `hold_sha256` and a new approval reference. An authorization covers one attempt, even if nothing was sent. Only a budget that cannot hold the packet leaves it unspent.
- After an approval timeout without a refusal, verify the earlier outcome and authority before requesting a targeted `models pending-checks --host HOST --project ROOT --node NODE`.
- For missing proof without a refusal, gather fresh evidence and prepare an authorized `models run --operation audit`.
- If an audit completed but could not write `--output`, use the saved candidate named in the error. Do not send it again.
- If a message names a damaged record or one that no local history explains, inspect that file in `.pyramid/model-runs/checks` with the owner. Treat it as a refusal and decide with the reported `hold_sha256`. Do not delete it to release a Check.
- If a `ready` entry says that a saved result is incomplete or damaged, nobody refused anything. The Check ran again, so review the new candidate.
- If an entry names another result of the same version, read that file before you submit any result. If it cannot be used, its findings may be lost.
- If a `waiting` entry says that a saved result would be refused, read that result, gather what the reason asks for and send an explicit audit. Another scan does not repeat the Check.

Recheck the candidate and submit through normal audit guards. An implementation already committed remains implemented. Only the independent audit can advance verification.
