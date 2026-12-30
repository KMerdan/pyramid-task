# Cross-intent rule qualification

Run `python3 tools/qualify_49.py --runtime PATH_TO_54710c4 --baseline` and
`python3 tools/qualify_49.py` from the same candidate checkout. Use an extracted
worktree of the earlier revision. Both commands run real V3 CLI processes,
the editor and runner in disposable directories, with no monitor. Codex and
Claude Code adapters use the offline protocol fixtures from the original
[runner baseline](../tools/baseline_42.py). No model service is contacted.

## Runner acceptance

The comparison on macOS arm64 with Python 3.12.13 used the pre-feature main
revision `54710c4` and the integrated local candidate `4834a9d`. It compares
the same approved project decision, implementation and test workloads. Only
the candidate accepts an explicit executable binding in the original decision.
These are controlled fixtures. The results do not estimate a general model's
ability to identify design decisions or write useful probes.

| Paired workload | Earlier main | Candidate |
| --- | --- | --- |
| Editor open, editor closed, initially documentation-only work that also edits the runner, superseding revisions | 4/4 violations missed | 0/4 missed |
| Repaired runner and unrelated documentation | 0/2 false blocks | 0/2 false blocks |
| Existing explicit responsibility matrix | Fault refused and repair closed | Fault refused and repair closed |

In each faulty case the ordinary command returned 0. In the late edit it
checked documentation alone. The independent four-cell matrix found the
editor executing with a disabled runner. The candidate's pinned probe exited
1, and TASK-B failed audit for an implementation defect. The repaired runner
exited 0 under the matrix and closed. Proof IDs in the output identify fresh
runs within each isolated project. Repeating the experiment creates new IDs.

## Inheritance and cost

The delivery arm records an established project decision. It measures the
cost of passing it to the next intent separately from running executable
checks. Each host saw Plan, Execute and automatic Check once, one ordinary
new-intent approval and zero rule confirmations for the successor in every
arm. When Check is pending, the harness uses `models pending-checks` to resume it. The Check stub captures the request and exits without a verdict. Neither
arm executes model-generated code. The mandatory arm separately authorizes
each local test execution. Approval to execute code is distinct from approval
of a rule. No rule text is repeated in the successor plan.

The baseline omitted the structured decision in 12/12 relevant requests.
The candidate carried the current ID, revision, source, scope, counterexample
and obligation in 12/12 and added no rules to the six no-policy requests.
The sum of UTF-8 JSON context bytes for the three roles was 6,924 without
rules, 8,688 at one revision and 8,691 at twenty on either host. Earlier
main used 6,924 in each case. The default per-request budget is 48 KiB.
The runtime bounds compact inspection results to 64 rows per section with
explicit omitted counts. Loading and validating the ledger still scales with
the project history.

| Host and revisions | Baseline lookup median / p95 ms | Candidate lookup median / p95 ms | Baseline / candidate successor s |
| --- | --- | --- | --- |
| Codex 0 | 227 / 232 | 252 / 264 | 3.54 / 3.64 |
| Codex 1 | 214 / 221 | 245 / 268 | 3.14 / 3.33 |
| Codex 20 | 248 / 283 | 261 / 269 | 4.09 / 3.81 |
| Claude Code 0 | 235 / 243 | 264 / 270 | 3.28 / 3.61 |
| Claude Code 1 | 255 / 469 | 249 / 268 | 3.25 / 3.29 |
| Claude Code 20 | 213 / 221 | 203 / 217 | 2.68 / 2.75 |

Lookup times include Python startup for nine separate `inspect --rules`
calls per cell. The nearest-rank p95 is the maximum. Each elapsed time is
one run from successor planning through delivery to Check. Concurrent local
tests add noise. Compare request sizes and counts directly. Timing differences
at this sample size do not establish a speedup.

## Review and limits

| Gate | Independent evidence |
| --- | --- |
| AC1 | Paired delivery counts above, direct Check and Advise in `test_rule_dispatch.py` |
| AC2 | `test_principle_authority.py` covers conflicting sources, owner decisions, de-duplication and untrusted suggestions |
| AC3 | Late scope expansion above, existing claims during replan and exact requirement matches in `test_rule_continuity.py` |
| AC4 | Actual executor identity, rejected fallback and repaired proof in `test_rule_evidence.py` |
| AC5 | Changed sources and interrupted publication in `test_rule_continuity.py`. A return to the same wording still needs fresh evidence |
| AC6 | Owner opt-in, revision, root, expiry, revocation and restore tests in `test_rule_exceptions.py`. A controlled clock advances at close in `test_rule_evidence.py` |
| AC7 | V3 no-rule control, missing enrollment records, managed worker isolation, withheld rules, bounded context and offline operation |

The owner and reviewer attestations in these tests are synthetic. A human
still judges whether the chosen probe tests the intended rule, which
counterexamples matter and whether an exception is justified. The execution
adapter requires trusted Python code and a private POSIX receipt directory.
See the [soundness record](soundness-record.md) for its residual risks.
