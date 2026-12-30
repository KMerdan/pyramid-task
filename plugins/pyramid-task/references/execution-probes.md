# Approved unittest evidence

Use a probe when specific Python tests can check a criterion. Keep the regular
[development harness](development-harness.md) for observations, artifacts, reuse
and reviews. A probe adds a host-observed execution to those requirements. Existing
plans keep their current behavior until a primary requirement opts in.

## Declare the tests first

In a schema 2 plan, set the producer's `verification.method` to `command`.
Include the same ordered file list in `verification.inputs` and `probe.inputs`.
Add the following field to `verification`. Replace the digest with the SHA-256
of the actual reviewed test file.

```json
{
  "probe": {
    "adapter": "python-unittest-v1",
    "targets": ["test_operation.Check.test_supported", "test_operation.Check.test_unknown"],
    "inputs": ["operation.py", "test_operation.py"],
    "protected": {
      "test_operation.py": "849a01e698fd9efb2158f2e4d3cb4c7419464289d35b47ae0b44f71343968393"
    }
  }
}
```

Use exact `module.Case.test_method` identities. Declare 1–64 unique cases and
1–256 regular files under the project, at most 32 MiB in total. List every
imported module, fixture and package initializer the tests need. Globs, links,
compiled Python files, repository metadata and generated task pages are excluded.
Pin every target's source module in `protected`. Pin helpers and expected results
too when changing them would weaken the checks. For example, run this from the
project root after reviewing the assertions.

```sh
python3 -c 'import hashlib, pathlib; print(hashlib.sha256(pathlib.Path("test_operation.py").read_bytes()).hexdigest())'
```

The runtime runs `spec_lint` on new probe plans and before dispatch. Complete
each success criterion, primary acceptance criterion and evidence description.
Remove placeholders, constant assertions, success-forcing shell fallbacks
and flags that accept an empty test selection. A stored plan that fails a
new check remains readable for repair through replan. The lint recognizes
specific patterns. Review other commands and their failure behavior.

For Lean formulas, map each Boolean atom to a covered criterion that uses
it and a declared test on its producer. For example, add
`"lean_bindings": {"valid": {"criterion": "AC-101-01", "target": "test_operation.Check.test_supported"}}`
to `verification`. Bind each producer's Boolean guarantees on that producer.
After formula repair the runtime checks the links again. Lean also checks
a satisfying assignment for each nonempty premise set before an implication
can pass. Review the translation and its missing cases independently. Binding
establishes traceability. It cannot establish semantic adequacy.

Keep guarantees in primary criteria, evidence requirements and deliverables.
Use the supported Lean planning formulas and `lean_acceptance`. During Execute,
send corrections to Plan in `suggested_graph_changes`. Work submissions cannot
rewrite these contracts or write project metadata. An actor holding a task
cannot approve its own specification change. Actor names are local declarations.

Obtain explicit owner approval before using `--allow-intent-change` to revise
primary guarantees, dependencies, source requirement links, pinned sources,
Lean acceptance or assumptions. An approved local change invalidates affected
claims, including consumers of reused evidence and their dependents. Independent
branches retain their verdicts. Never remove a probe to excuse a missing observation.

## Preview, approve and check

After the normal `implemented` update, preview the exact run. A consumer of
`reuse` can request the same producer's execution using the consumer's own
requirement. For a scoped project rule with a probe use `--rule RULE_ID`
in place of `--requirement EVREQ-101-01`.

```sh
python3 ../../scripts/pyramid.py probe --project "$ROOT" --node RESEARCH-101 --requirement EVREQ-101-01 --json
```

Inspect `request` and `current`. Reuse an applicable pass. Before authorizing a
new execution, review the target source, all staged inputs, interpreter and
collector fingerprints, options, workspace and side effects. Run only trusted
code in an appropriate environment. The collector runs Python with `-I -B -S`,
the standard library and a disposable working copy of the listed files. It
supplies only the copy as `HOME` and `TMPDIR` and the system default `PATH`.
Project tests run with the host user's permissions and may contact external
services. The copy does **not** sandbox them.

Approve only the reviewed `approval_sha256`. A stale approval is rejected.

```sh
python3 ../../scripts/pyramid.py probe --project "$ROOT" --node RESEARCH-101 --requirement EVREQ-101-01 --approve "$APPROVAL_SHA256" --json
```

Every attempt supersedes its predecessor, even if interrupted. The host checks
the exit status and each exact ordered case. A pass requires each target once,
without skips, expected failures or extra cases. The runner times out after 60
seconds. A non-passing execution returns CLI status 1. A rejected request returns
status 2. Review `current.reason` and preserve any diagnosis in the normal audit.

| Observation | Action |
| --- | --- |
| Missing, stale, wrong or skipped targets | Record `proof_gap` and retain implemented work. |
| Required assertion failed | Reproduce it and record `implementation_defect` for repair. |
| Collector interrupted or fixture raised an error | Diagnose the cause and record interruption or an external prerequisite. |
| Every target passed | Examine the assertions, limitations and coverage before endorsing them. |

For a passing `audit-result-v1`, include exactly one entry per local
probe-backed requirement. Copy the actual `current.proof_id`. For routed work,
use `reviewer: "check"` and a Check session distinct from Execute. Otherwise
use the submitting audit actor, distinct from the implementer. Actor strings
are declarations and do not authenticate people.

```json
{
  "evidence_bundle": [
    {
      "requirement": "EVREQ-101-01",
      "proof_id": "PROBE-<64 hex digits from the approved execution>",
      "reviewer": "checker",
      "adequacy": "Both cases call the current implementation. One accepts the supported code and the other checks rejection of an unknown code."
    }
  ]
}
```

Check the actual semantic claim. If it concerns **every** unknown code, one
negative example may leave a material gap. Record failures through ordinary
failed `checks`. Do not publish `evidence_bundle` on a failed audit. The runtime
adds `upstream_verdicts` when recording a pass.

## Keep evidence current

The latest raw case report, exit code and request digest live in the host
user's private `$XDG_STATE_HOME/pyramid-task/probes-v1` directory. The default
state home is `~/.local/state`. `PYRAMID_PROBE_DIR` may select another absolute,
owner-only directory outside the project. Keep it private. This adapter requires
POSIX ownership and mode checks. The store holds local receipts outside the
project's ordinary archival and deletion flow. Removing receipts requires new
collection before further acceptance.

### Review a past execution

Use the original producer and requirement or rule with the exact proof ID.

```sh
python3 ../../scripts/pyramid.py probe --project "$ROOT" --node RESEARCH-101 --requirement EVREQ-101-01 --proof-id "$PROOF_ID" --json
```

The read-only response verifies the original request digest, execution ID,
target results and binding in the original checkout. Read `historical` for the
outcome at execution time. The request records input hashes, implementation
events and the interpreter and collector fingerprints. The binding identifies
the original contract or the rule revision and candidate fingerprint.

The private store keeps each completed attempt under `proofs/PROBE-….json`,
including failures. The original raw receipt stays there. If saving it fails,
the current attempt remains interrupted. Keep these files for as long as you
need to review prior decisions. Removing them loses that history. Older runs
that predate this archive have no reconstructed record.

Historical reads never offer execution approval, change the latest result or
substitute for a missing current receipt. Use the ordinary preview to assess
the current candidate. Do not combine `--proof-id` with `--approve`.

### Recheck the candidate

Preview and inspect never launch tests. Revalidate with `inspect --audit-readiness NODE --json`.
Changing a listed file, interpreter, collector, implementation, binding or the
project identity invalidates the affected receipt. A fresh execution needs its
own endorsement. Refresh affected harness observations and dependent verdicts.
Unrelated file edits need no execution. Previously recorded events retain their
historical meaning.

Optionally add `validity` to an intent assumption. An `invalidating` assumption
needs a primary `validation_node` and its own probe requirement. A validation
link can coexist with file pins and a UTC review deadline.

```json
{
  "id": "ASSUMPTION-01",
  "statement": "The interface still uses the reviewed operation codes.",
  "confidence": "medium",
  "validation_node": "RESEARCH-101",
  "validity": {
    "effect": "invalidating",
    "requirement": "EVREQ-101-01",
    "linked_nodes": ["TASK-201"],
    "review_by": "2027-03-01T00:00:00Z"
  }
}
```

Set `validity.files` to a map of project-relative file names and SHA-256 digests
for additional drift triggers. A missing endorsement, exception on the validating
node, changed pin or expired deadline blocks closure for `invalidating` entries.
Use `scoping` for disclosed limits. Neither form supplies missing evidence.

Closure rechecks required evidence and publishes `trust_manifest` in the final
report. It records probe IDs, audit and upstream digests, review-only criteria,
exceptions, assumptions and remaining trust limits. Review-only claims and
exceptions qualify dependent nodes. The completion event anchors the manifest's
`close_verify_digest`. A later source change can make a past conclusion
inapplicable while leaving the original completion history intact.

## Recheck a completion

Use the same installation, checkout and private receipt store. Run this before
closing a probe plan and again before relying on a previous completion.

```sh
python3 ../../scripts/pyramid.py close-verify --project "$ROOT" --json
python3 ../../scripts/pyramid.py close-verify --project "$ROOT" --expect-digest "$DIGEST" --json
```

A successful result includes a `commit_trailer` suitable for Git commit
metadata. Save the digest independently. The command never creates a commit,
launches a probe or rewrites an audit. Exit 1 means at least one check failed.
Exit 2 means the current project or its evidence could not be read reliably.
For a completed plan, the report must agree with the completion event and the
current review before the runtime emits a trailer.

Check submits its requirement, execution ID and independent endorsement.
The host derives `verified_against` from the approved execution and normalized
proofs. It records criterion IDs, ordered targets, the request and raw output
digests, exit code and counts. Retrieve the private report by proof ID.
Never supply fingerprints in a submission. Include actual dependency lockfiles
in the declared inputs if they affect the run. Unlisted files and changes to
the wider machine remain outside this check.

- For `stale`, review the changed inputs, evidence or assumption. Recollect
  affected evidence with a fresh approval. Repeat Check as needed.
- For `blocked`, resolve the listed dependencies first. A dependent claim
  can lose applicability without its own test having failed.
- For `review_scope`, review a changed scoping assumption and disclose the
  limitation. An invalidating assumption still blocks close.
- For `unverified`, finish the outstanding work and independent audit.

Treat a changed digest after completion as a reason to inspect the published
verdict before relying on it. Reopen affected work through the lifecycle
commands. Preserve the original audit and completion history.

The collector rejects plain, undecorated unittest methods containing only
empty statements or literal assertions. Fixture hooks, custom helpers and
mixed assertions still require semantic review. A collector revision changes
the approved request fingerprint, so preview and approve the new run before
using its results.

## Read the Close Trust Manifest

On plans with probes, keep every passing review independent of the contributing
implementers, including reviews without probes. Set `"judgment_only": true` on a
node acceptance criterion when its conclusion depends on judgment. Keep any
supporting tests. The criterion stays at `review_only` even when those tests pass.
A requirement without a machine probe also caps every criterion it covers.

The version 2 manifest links each node to its audit event and records grades for
criteria, nodes and the whole plan. Read each dimension separately. Each node
inherits the weakest grade on each dimension across its requirements, graph
dependencies, reused evidence and reviewed validation links.

| Dimension | Grades from strongest to weakest at closure |
| --- | --- |
| Independence | `independent`, `human_signed` for an owner exception |
| Strength | `formal_plus_exec`, `exec_verified`, `review_only`, `waived` |
| Freshness | `fresh`, `stale`, `refuted_or_expired` |

Formal credit requires a recorded Lean acceptance check for that criterion.
Self-review and missing endorsements block closure. Scoping trigger drift lowers
freshness only for linked nodes and their consumers. An invalidating assumption
requires `probe_reviewed` from a current independent audit without exceptions or
judgment-only obligations on the validation node.

To disclose an owner-accepted limit, use a `scoping` validity contract with
`acceptance_rule` set to an approved mandatory rule ID. Use the exact rule
statement and omit `validation_node` and `requirement`. Every linked node needs
a current owner exception for that rule, recorded in its audit. The manifest
shows `accepted` with the exception IDs. Required execution evidence remains
mandatory. Never supply assumption status or trust grades in worker results.
