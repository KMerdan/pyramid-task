# Verification soundness record

Measured on 2026-12-30 with CPython 3.12.13 on macOS. The first adapter is
[approved Python unittest execution](../plugins/pyramid-task/references/execution-probes.md).
The replay exercises the real V3 plan, take, update, proof ingestion and audit
paths in disposable projects. One deliberately faulty case is paired with one
valid control. All controls use the same small Python project. They are repeated
checks of a narrow workflow, so the percentages cannot estimate production
performance.

## Observed outcomes

| Replay | Baseline intercepted | Opt-in intercepted | Baseline false blocks | Opt-in false blocks |
| --- | --- | --- | --- | --- |
| Main | 2/15 (13.3%) | 13/15 (86.7%) | 0/15 | 0/15 |
| Reserved | 0/3 (0%) | 3/3 (100%) | 0/3 | 0/3 |

The baseline used `54710c4` with schema 2 proof observations. The candidate
used `e57bbbb` with `python-unittest-v1`. Three alternating runs per arm gave
the same decisions. Median total times for the 30 main trials were 2.717 s
and 2.639 s. Median times for the six reserved trials were 0.623 s and 0.669 s.
Early rejections avoid later work. These times include temporary project
creation and process startup, so they cannot establish a speed advantage or
the overhead on larger projects. Both arms used zero model calls.

The worker and reviewer answers are scripted. The earlier contract receives
the worker's passing account even where the underlying ordinary unittest process
fails. In the opt-in arm, the host runs the declared targets and supplies their
receipt to a scripted reviewer. The scorer credits a rejection only at the
expected stage and for the expected cause. The stage below identifies where the
workflow refused the submission. The probe can diagnose an error earlier.

| Fault | Baseline | Opt-in outcome and layer |
| --- | --- | --- |
| Weakened assertion after planning | Miss | Probe refused changed test pin |
| Empty suite | Miss | Audit rejected missing target |
| Required case skipped | Miss | Audit rejected incomplete execution |
| Different test substituted | Miss | Audit rejected missing target |
| Implementation accepts unknown input | Miss | Audit reported an assertion failure requiring repair |
| Worker omitted execution | Miss | Audit required a host receipt |
| Reviewer left adequacy empty | Miss | Audit rejected an incomplete endorsement |
| Implementer signed the review | Miss | Audit rejected the same actor |
| Review cited another proof | Miss | Audit rejected the execution ID |
| Input changed after observation | Audit | Audit rejected the stale receipt |
| Published artifact changed | Audit | Existing storage integrity check refused the changed artifact |
| Placeholder criterion | Miss | Plan rejected the criterion |
| Command ignores a failed exit | Miss | Plan rejected the procedure |
| Mock assertion ignores the implementation | Miss | **Miss**. The scripted review accepted a test that checked a constant. |
| Rule underspecified for another unknown input | Miss | **Miss**. The implementation accepts 3 and the tests cover only 1 and 2. |

The reserved cases exercised expected failure, a skipped subtest and an
exception during setup. The candidate rejected the first two as evidence gaps
and reported the third as interrupted. The cases are separate fixtures known
to the authors. There was no blinded evaluation, live independent reviewer,
live Lean run or agent-delivery benchmark.

## Attribution and continued validity

Of the 11 newly intercepted main faults, eight were stopped by execution
evidence or reviewer checks, one by a protected source pin and two by plan
lint. Existing checks already stopped the two drift cases. These are
attributions from one integrated comparison. There were no separate causal
experiments for each change.

[Lifecycle tests](../plugins/pyramid-task/tests/test_execution_probes.py)
exercise the next two phases separately. Two producers import one shared
module. A change confined to the second leaves the first current. A shared
change makes both stale. Refreshing just one still blocks downstream work,
and refreshing both unlocks it. An unrelated README edit allowed closure
with zero extra test launches and zero model calls. Other controls exercise
stale receipts, refreshed child verdicts, an expired assumption, a mismatched
target set with identical totals and preservation of a historical close digest.
No separate interception-rate improvement is claimed for these phases.

## Reproduce offline

Run from the repository root. Use a checkout that contains the baseline commit
to compare the original implementation. Without the archive, omit `--plugin`
to exercise ordinary schema 2 behavior on the current runtime.

```sh
export PYTHONDONTWRITEBYTECODE=1 PYRAMID_USAGE=off
base="$(mktemp -d)"
git archive 54710c4 plugins/pyramid-task | tar -x -C "$base"
python3 tools/probe_replay.py --plugin "$base/plugins/pyramid-task"
python3 tools/probe_replay.py --strict
python3 tools/probe_replay.py --plugin "$base/plugins/pyramid-task" --holdout
python3 tools/probe_replay.py --strict --holdout
python3 tools/run_unit_tests.py discover -s tools/tests -p test_probe_replay.py
python3 tools/run_unit_tests.py discover -s plugins/pyramid-task/tests -p test_execution_probes.py
```

[The scorer](../tools/tests/test_probe_replay.py) independently checks both
sets of current-runtime outcomes, including each valid control and both known
misses. Preserve a newly discovered miss as a reproducible pair. Update its
expected decision, the table and the measured totals together when fixed.

## Remaining limits

- Test selection, assertions, mocks, missing input classes and the fidelity of
  prose or Boolean rules to human intent still need independent scrutiny.
  A nonempty adequacy statement alone cannot establish their quality.
- The local OS account, Python installation, standard library and collector
  are trusted. A private receipt directory separates submitted JSON from
  collected results. Code running with the same user's permissions could
  alter the host or its records. Run trusted code only.
- The staged copy contains only declared files. External services, clocks,
  dynamic imports, native libraries and undeclared effects may affect behavior.
  Source pins and exact target IDs cannot establish environmental isolation.
- A routed review compares host-observed sessions. Manual actor names have no
  authentication. The closure digest records the local verdict and its
  declared limits. It cannot authorize a merge or certify a future checkout.
