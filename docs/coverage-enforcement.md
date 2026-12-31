# Line coverage evidence and audit/closure enforcement

[简体中文](coverage-enforcement.zh-CN.md) · [Architecture](architecture.md) · [Runtime navigation](runtime-navigation.md) · [Coverage contract](../plugins/pyramid-task/references/code-coverage.md)

When a schema-3 plan enables a hard `coverage_gate` (or when a repository declares `.pyramid-coverage.json`), Pyramid Task requires collected, verified line-coverage evidence before passing a joint audit, a final intent audit, or formal closure. Planning records, manual numbers, or older audit verdicts never satisfy the current gate.

For Monitor, [import existing reports with `measure`](../plugins/pyramid-task/references/code-coverage.md#import-existing-reports-for-monitor) after `update`. For example, `measure --project ROOT --run-id ci-483 --junit junit.xml --lcov lcov.info` accepts either report independently. Substitute `--vitest vitest.json` for JUnit when using Vitest. The local summary needs no threshold, starts no tests and leaves the gate unchanged. Its file count refers to the supplied LCOV report.

## Commands, modes, and exit codes

| Command form | Mode | Exit code | Behavior |
| --- | --- | --- | --- |
| `coverage --project ROOT --json` | Read-only | `0` (valid project), `2` (error) | Reads current/historical `pyramid-coverage-status-v1`; never executes the configured runner, never mutates state, and never schedules resource refresh |
| `coverage --project ROOT --collect --actor ACTOR [--expected-version N] [--expected-context ID] --json` | Write (only command that executes the approved `command` `argv`) | `0` (passed / `no_applicable_lines`), `1` (recorded failed evidence), `2` (nothing recorded / guard or input error) | Executes the approved runner in `ROOT`, commits a `coverage.collected` event (replacing earlier evidence even on failure), advances `graph_version`, and triggers the resource refresh boundary |

The same `line_coverage` (`pyramid-coverage-status-v1`) record appears across `coverage`, `inspect --status`, `inspect --summary`, `inspect --audit-readiness <id>`, `lifecycle`, and the final report.

## Exact ratio, empty-set, and `changed`-scope rules

- **Exact integer threshold (no float rounding)**: a measurement passes the minimum percentage `M` (`1..100`) if and only if `covered * 100 >= M * total` with `total >= 1` (for example, `89 / 100` fails `90`, `90 / 100` passes `90`, and `899 / 1000` fails `90`).
- **Project scope (`scope: "project"`)**: requires at least one executable line across the included source files (`project_total >= 1`, `total >= 1`). An empty set of measured executable lines records `reason: "empty"` (`valid: false`) and **blocks** audit and closure.
- **Changed-line scope (`scope: "changed"`)**: requires the Pyramid project at the Git worktree root and a fixed full commit SHA in `base` (resolved per intent; `.pyramid-coverage.json` must omit `base`).
  - The full project report must still contain at least one executable line (`project_total >= 1`); otherwise collection records `empty` and blocks.
  - When `project_total >= 1` and the diff against `base` touches **zero** executable lines inside the included source set, collection records `reason: "no_applicable_lines"` (`covered: 0`, `total: 0`, `valid: true`) **only if** the runner exits `0` and JUnit XML reports at least 1 passing test case (`passed >= 1`, `failed == 0`, `skipped == 0`).
- **Mandatory clean test run and completeness**: both `passed` and `no_applicable_lines` require `command_exit == 0`, JUnit XML with `passed >= 1`, `failed == 0`, `skipped == 0`, and a `coverage-json` or `lcov` report covering every included source file (`incomplete` if any included source file is omitted).

## Current vs. historical separation and `current.reason`

`pyramid-coverage-status-v1` strictly separates **`current`** (live eligibility for the active candidate) from **`historical`** (the verdict of the last applicable audit or closure):

- `current` determines whether an audit pass or closure can succeed right now. Editing any bound project file after collection invalidates `current` (`valid: false`, `reason: "stale"`).
- `historical` records `{writer, verdict, evidence_ref}` (`writer: "pyramid-coverage-v1"` or `null`).
  - A failed audit recorded while coverage is missing or invalid writes `writer: "pyramid-coverage-v1"`, `verdict: "fail"`, `evidence_ref: null`.
  - A subsequent passing `coverage --collect` updates `current` to `passed` while `historical` **remains `fail`** until a new applicable audit produces a fresh verdict.
  - Explicit `verdict: "pass"` always requires a non-null `evidence_ref` (`sha256:<64hex>`).

| `current.reason` | `valid` | Meaning / required action |
| --- | --- | --- |
| `passed` | `true` | Exact threshold met with clean JUnit run and complete report |
| `no_applicable_lines` | `true` | `changed` scope has 0 executable changed lines, while full project is non-empty and JUnit tests passed |
| `missing`, `stale` | `false` | No measurement yet, or project files changed after collection; run `coverage --collect` and re-fetch guards |
| `below_minimum`, `empty` | `false` | Coverage below exact integer threshold, or zero executable lines measured; add tests/source instead of weakening policy |
| `command_failed`, `tests_failed`, `tests_skipped`, `incomplete` | `false` | Runner exited non-zero, tests failed/skipped, or report omitted included source files |
| `policy_mismatch` | `false` | Plan gate does not satisfy `.pyramid-coverage.json`; upgrade/align via guarded `replan` |
| `baseline_unavailable` | `false` | Approved `changed` `base` commit is not reachable in local Git |
| `invalid` | `false` | Unreadable inputs, disallowed symbolic link, or damaged evidence |
| `off`, `unspecified` | `null` | No hard gate applies |

## Input binding, skipped paths, and current limits

- `coverage --collect` binds the approved policy (`policy_sha256`) and project files (`inputs_sha256`). This includes untracked files outside the measured source set. Adding a file such as `.DS_Store` in a directory included in the scan makes the previous evidence `stale`, even if the executable lines are unchanged. Collect again after the final edit. Collection advances `graph_version`, so refresh readiness and mutation guards before audit or closure.
- **Implicitly skipped paths**: dependency/cache directories named `node_modules`, `venv`, `.venv`, `__pycache__`, and `.pytest_cache` are neither measured nor bound (changes inside them do not make evidence `stale`). Root-level `.coverage` and `.coverage.*` files are skipped only when they are not included source files.
- **Current limits**:
  - Other symbolic links or non-regular files inside the project tree stop collection (`invalid`).
  - Other build/report folders (such as `coverage/` or `htmlcov/`) are **not** auto-ignored because they may contain real source; configure the runner to write extra outputs outside the project tree and pass `{report}` and `{junit}` placeholders so the runner does not mutate the project tree and trigger `stale`.
  - Runner stdout/stderr is discarded and execution times out after 30 minutes; run the command directly with temporary paths when diagnosing runner failures.
  - Project format V3 and existing schema-1 / schema-2 plans remain usable; a `5.3.0` writer rejects schema 3 before creating, updating, or restoring a gated plan, and repository `.pyramid-coverage.json` rules are re-checked at every passing audit and closure (failed audits remain recordable).

## Runnable temporary-project example

Run in a POSIX shell with an isolated temporary project (reusing `example-harness-plan.json` upgraded to `schema_version: 3`):

```bash
box="$(mktemp -d)"
pyr=plugins/pyramid-task/scripts/pyramid.py
base_plan=plugins/pyramid-task/assets/example-harness-plan.json
mkdir -p "$box/home" "$box/proj/src" "$box/bin"

printf 'def add(a, b):\n    return a + b\n' > "$box/proj/src/app.py"
cat > "$box/bin/fake_cov.py" <<'EOF'
import json, pathlib, sys
pathlib.Path(sys.argv[1]).write_text(
    json.dumps({"files": {"src/app.py": {"executed_lines": [1, 2], "missing_lines": []}}}),
    encoding="utf-8",
)
pathlib.Path(sys.argv[2]).write_text(
    '<?xml version="1.0" encoding="utf-8"?>'
    '<testsuite name="t" tests="1" failures="0" errors="0" skipped="0">'
    '<testcase classname="t" name="test_add"/></testsuite>',
    encoding="utf-8",
)
EOF

python3 - "$base_plan" "$box/plan.json" "$(command -v python3)" "$box/bin/fake_cov.py" <<'EOF'
import json, pathlib, sys
plan = json.loads(pathlib.Path(sys.argv[1]).read_text(encoding="utf-8"))
plan["schema_version"] = 3
plan["coverage_gate"] = {
    "scope": "project", "minimum": 90,
    "include": ["src/**/*.py"], "exclude": [],
    "format": "coverage-json",
    "command": [sys.argv[3], sys.argv[4], "{report}", "{junit}"],
}
pathlib.Path(sys.argv[2]).write_text(json.dumps(plan, indent=2), encoding="utf-8")
EOF

env -i HOME="$box/home" PATH=/usr/bin:/bin PYRAMID_USAGE=off PYTHONDONTWRITEBYTECODE=1 \
  python3 "$pyr" create --project "$box/proj" --actor planner --plan "$box/plan.json" --json >/dev/null

# Read-only check before collection (exit 0, reason: "missing")
env -i HOME="$box/home" PATH=/usr/bin:/bin PYRAMID_USAGE=off PYTHONDONTWRITEBYTECODE=1 \
  python3 "$pyr" coverage --project "$box/proj" --json

# Collect coverage evidence (exit 0, reason: "passed", advances graph_version)
env -i HOME="$box/home" PATH=/usr/bin:/bin PYRAMID_USAGE=off PYTHONDONTWRITEBYTECODE=1 \
  python3 "$pyr" coverage --project "$box/proj" --collect --actor tester --json
```

## Verification status

- **Documentation CLI smoke checks (isolated temporary directories, `env -i`, `PYRAMID_USAGE=off`, `PYTHONDONTWRITEBYTECODE=1`, Python 3.12.13)**:
  - Verified `create` on a schema-3 gated plan (`minimum: 90`) exits `0`, initial read-only `coverage --json` exits `0` with `reason: "missing"`, passing `coverage --collect --actor tester --json` (`2/2`) exits `0` with `reason: "passed"` and `graph_version: 2`, editing `src/app.py` turns read-only `coverage --json` to `reason: "stale"` (`exit 0`), failing `coverage --collect` (`1/2`) exits `1` with `reason: "below_minimum"` and `graph_version: 3`, and `inspect --status --json` reflects the identical `line_coverage` record (`exit 0`).
- Independent CLI tests covered both report formats, exact threshold comparisons, an empty project, changes with no executable lines, linked reports and edits during collection. A fresh measurement left the earlier audit failure intact. The tests also checked compatibility with 5.3.0 and compared the snapshot with native coverage queries. They used synthetic line reports in temporary projects.
