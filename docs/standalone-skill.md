# Standalone skill installation

[简体中文](standalone-skill.zh-CN.md) · [Standalone runtime baseline](standalone-baseline.md) · [README](../README.md)

Use the standalone skill (`pyramid-task-standalone`) when you want the complete Pyramid Task V3 workflow without installing the Pyramid Task plugin, adding a plugin marketplace, running Monitor, or opening Orca. Existing Codex and Claude Code plugin installations remain supported and share the same Python runtime, schemas, host adapters, references, and example assets.

## Requirements and supported hosts

- **Python**: 3.10 or later (standard library only for the runtime and installer). If `python3` resolves to an older version, substitute a Python 3.10+ executable (for example `python3.12`) in every command below.
- **No external services required**: Creating, claiming, updating, pausing, resuming, auditing, closing, querying, and generating native HTML reports work offline with no plugin cache, marketplace, Monitor, Orca, or usage hook.
- **Model routing limit**: `models run` and other routed model operations still require the host's own CLI and account.

| Host | `--host` | Default skills directory | Installed skill path | Invocation |
| --- | --- | --- | --- | --- |
| Claude Code | `claude` | `$CLAUDE_CONFIG_DIR/skills` (fallback `~/.claude/skills`) | `<skills>/pyramid-task-standalone` | `/pyramid-task-standalone` |
| Codex | `codex` | `~/.agents/skills` | `~/.agents/skills/pyramid-task-standalone` | `$pyramid-task-standalone` |
| Custom directory | *(use `--skills-dir DIR`)* | `DIR` | `DIR/pyramid-task-standalone` | Depends on host skill search path |

> [!NOTE]
> Codex also reads `$CODEX_HOME/skills` (default `~/.codex/skills`). Keep only one `pyramid-task-standalone` copy in either `~/.agents/skills` or `$CODEX_HOME/skills`. If both exist, `pyramid_skill.py` prints a duplicate-copy warning when run with `--host codex`.

## Install

Once arguments are parsed (and on the Python < 3.10 version check), `pyramid_skill.py` prints a single JSON object and exits with `0` on success or `2` on refusal or failure (with an `error` message and affected file lists when applicable). Invalid command-line arguments and `--help` print standard usage text (invalid arguments exit `2`).

### Option A: Install directly from a repository checkout

Run from the Pyramid Task checkout root:

```bash
# Claude Code
python3 compat/pyramid-task-standalone/scripts/pyramid_skill.py install --host claude

# Codex
python3 compat/pyramid-task-standalone/scripts/pyramid_skill.py install --host codex

# Custom skills directory
python3 compat/pyramid-task-standalone/scripts/pyramid_skill.py install --skills-dir /path/to/skills
```

Preview without writing files by adding `--dry-run`:

```bash
python3 compat/pyramid-task-standalone/scripts/pyramid_skill.py install --host codex --dry-run
```

### Option B: Build a self-contained bundle for machines without a checkout

Assemble a portable standalone skill directory outside the source tree, copy it to the target machine, and install from that copy:

```bash
# On a machine with the checkout
python3 compat/pyramid-task-standalone/scripts/pyramid_skill.py build --output /path/to/build-dir

# On the target machine (no repository checkout or plugin cache required)
python3 /path/to/build-dir/pyramid-task-standalone/scripts/pyramid_skill.py install --host codex
```

Do **not** copy `compat/pyramid-task-standalone/` directly into a host skills directory: the source folder does not include `.runtime/` or `install.json`, and `verify` rejects it with an actionable error.

Start a fresh host session after installing so the host discovers `pyramid-task-standalone`.

## Invocation and workflow routing

Once discovered by the host:

- **Claude Code**: invoke `/pyramid-task-standalone`
- **Codex**: invoke `$pyramid-task-standalone`

At the start of a session, verify the installed copy and target project format:

```bash
# Run from the installed skill directory (or pass --host / --skills-dir)
python3 scripts/pyramid_skill.py verify --project /path/to/your/project
```

The standalone router (`SKILL.md`) delegates each request to one bundled workflow under `.runtime/skills/<name>/SKILL.md` (`create`, `new-intent`, `inspect`, `take`, `update`, `pause`, `resume`, `audit`, `lifecycle`, `assess`, `impact`, `replan`, `expand`, `simplify`, `orchestrate`, `history`, `visualize`). All relative references (`../../scripts/pyramid.py`, schemas, host adapters, references, and example assets) resolve inside `.runtime/`, using the exact same runtime inventory defined by `pyramid_runtime_pin.inventory()`.

Example prompts:

```text
Use $pyramid-task-standalone to create a plan for a resumable CSV importer in this repository and show the first ready task.
```

```text
/pyramid-task-standalone Inspect the current project status, open handoffs, and any unverified checks.
```

## Version identification and resource checks

Each installed directory contains an `install.json` manifest (`schema: "pyramid-standalone-skill-v1"`, `skill: "pyramid-task-standalone"`), accompanied by its bundled JSON Schema at `schemas/install.schema.json` (`Draft 2020-12`, all 7 properties required, `additionalProperties: false`). It records:

- `runtime_version`: semantic version of the bundled runtime (for example `5.3.0`)
- `project_format`: supported `.pyramid/project.json` format version (integer `3`; the installer strictly rejects floating-point numbers such as `3.0` even though JSON Schema treats `3.0` as an integer)
- `content_sha256`: SHA-256 digest of the bundled `.runtime/` file inventory (same algorithm as `pyramid_runtime_pin`)
- `source`: originating checkout commit and `uncommitted_changes` flag when built from Git, or `null` for an exported tree
- `files`: per-file SHA-256 digests across the skill entry files (including `schemas/install.schema.json`) and `.runtime/`

Extra or unknown fields in `install.json` cause the directory to be treated as unmanaged and rejected (exit `2`) without modifying its contents.

Run `verify` to inspect the active installation, its `cli` entry path (`.runtime/scripts/pyramid.py`), `python` interpreter, and kept `previous` version:

```bash
python3 compat/pyramid-task-standalone/scripts/pyramid_skill.py verify --host claude --project /path/to/your/project
```

Common refusal cases (exit code `2`):

| Condition | Behavior | Recovery |
| --- | --- | --- |
| Python < 3.10 | Exits `2` with interpreter requirement error | Re-run with Python 3.10+ (e.g. `python3.12`) |
| Copied source directory without `.runtime/` | `verify` rejects it as source without runtime | Run `install` from a checkout or `build` output |
| Missing or modified installed files (with intact `install.json`) | `verify` lists `missing` / `modified` files | Re-run `install` (add `--force` to discard local edits, including edits inside a managed `.previous/`). **Exception**: if `install.json` itself is missing, corrupt, or has missing/mistyped required fields, the directory is treated as unmanaged and `install` cannot repair it—move the directory away and install fresh |
| Incompatible project format (e.g. missing V3 manifest) | `verify --project` and the runtime CLI reject it | Use the runtime version that owns that project; never fabricate `.pyramid/project.json` |
| Unmanaged target directory, unmanaged `.previous` (non-empty directory, regular file, or symlink without valid `install.json`), or non-empty leftover (`.staging`, `.old`, `.removing`) whose ownership cannot be confirmed | Destructive operations (`install` upgrade/downgrade/replace/repair, `rollback`, and `uninstall`, including `--force` and `--dry-run`) preserve contents/symlink targets and exit `2` for all three unmanaged `.previous` shapes. For an idempotent same-version repeat `install` (plain, `--force`, `--dry-run`, or both): only a real directory is the reserved `.previous` slot, so an unmanaged non-empty `.previous` directory returns `0` (`unchanged`) untouched, whereas a `.previous` regular file or symlink is an extra entry in the current install and exits `2` untouched. Empty leftover directories are cleaned up on real write runs | Move the unrelated path away or pass another `--skills-dir` |

## Coexistence with the Pyramid Task plugin

The standalone skill (`pyramid-task-standalone`) and the plugin (`pyramid-task:*`) can be installed side by side:

1. **Standalone maintenance first**: Requests to install, repair, upgrade, verify, roll back, or remove the standalone copy are handled by `pyramid-task-standalone` even when the plugin is installed, without requiring `verify` to pass first.
2. **Explicit standalone selection**: For workflow requests, asking for the standalone copy or naming `pyramid-task-standalone` uses the standalone copy.
3. **Default plugin precedence**: For all other workflow requests when `pyramid-task:*` plugin skills are available in the session, the plugin wins by default and `pyramid-task-standalone` defers to it.
4. **Single runtime per task**: Do not mix the plugin and standalone runtimes within one task. Before switching an existing project between them, compare `runtime_version` (via `verify` and the plugin manifest) and inform the user.
5. **Legacy compatibility**: `compat/pyramid-task-planner/SKILL.md` routes legacy `$pyramid-task-planner` requests to the installed plugin first, or to `pyramid-task-standalone` when the plugin is absent.

## Repeat install, upgrade, recovery, rollback, and uninstall

`install`, `rollback`, and `uninstall` accept `--host claude|codex` or `--skills-dir DIR` and support `--dry-run`, `--force`, and optional `--json`. (`verify` takes an optional `--host` or `--skills-dir`, optional `--project`, and optional `--json`; all subcommands already output JSON after argument parsing.)

### Repeat install and upgrade

```bash
# Preview changes without modifying disk
python3 compat/pyramid-task-standalone/scripts/pyramid_skill.py install --host codex --dry-run

# Apply upgrade, downgrade, or repair
python3 compat/pyramid-task-standalone/scripts/pyramid_skill.py install --host codex
```

- **Idempotent repeat**: Installing the exact same intact bundle reports `action: "unchanged"` and writes nothing. Only a real directory is treated as the reserved `.previous/` slot: if `.previous` is an unmanaged non-empty directory while all installed files match, repeat `install` (plain, `--force`, `--dry-run`, or both) returns `0` (`unchanged`) without modifying it; if `.previous` is a regular file or symlink, it is treated as an extra entry in the current install and repeat `install` exits `2` leaving it untouched.
- **Upgrade / replace**: Installing a different version reports `action: "upgraded"`, `"downgraded"`, or `"replaced"` and moves the last intact version into `.previous/`.
- **Repair**: Installing the same bundle over a copy with missing files reports `action: "repaired"`. If files were locally modified or extra files were added inside the skill directory, the installer refuses unless `--force` is passed.
- **Interrupted run recovery**: Staging and swap directories use hidden names (`.pyramid-task-standalone.staging`, `.pyramid-task-standalone.old`, `.pyramid-task-standalone.removing`), and `SKILL.md` is written last in `.staging` so hosts do not discover a half-written new install. Recovery runs **only when executing an actual write command** (`install`, `rollback`, or `uninstall` without `--dry-run`); `--dry-run` previews without cleaning up or writing anything, and therefore does not reflect pending recovery (for example, if only a recoverable `.old` copy remains, `uninstall --dry-run` reports `not-installed`, whereas an actual `uninstall` recovers it first and then removes it). Recovery cleans up empty leftover directories and leftovers verified as installer-owned (valid `install.json` with no unmanaged extra files); if a target directory, `.previous`, or a non-empty leftover directory cannot be confirmed as installer-owned (including a damaged `install.json`, an interrupted write of `.staging/install.json`, or an interrupted `--force` run whose leftover still holds local edits), the installer preserves its contents untouched and exits `2` asking you to move it away first—even `--force` never removes an unmanaged path. **Known limit**: if a swap or uninstall is interrupted before a non-dry-run recovery command runs, Claude Code scans dot-prefixed entries directly under `skills/` and may temporarily list a leftover `.pyramid-task-standalone.old` or `.pyramid-task-standalone.removing` (both retain `SKILL.md` from the previous copy) until the next real `install`, `rollback`, or `uninstall` cleans it up.

### Rollback

```bash
# Preview rollback
python3 compat/pyramid-task-standalone/scripts/pyramid_skill.py rollback --host codex --dry-run

# Restore the previously kept intact version
python3 compat/pyramid-task-standalone/scripts/pyramid_skill.py rollback --host codex
```

- `rollback` restores `.previous/` as the active installation. When the active copy being replaced is intact, it is moved into `.previous/` so running `rollback` again swaps back; if the active copy is damaged, it is discarded instead of being kept in `.previous/`.
- If no intact previous version is kept, `rollback` exits `2`; install the desired version from its own checkout or built bundle instead.
- After rolling back, run `verify --project <project-root>` for each project. An older runtime rejects newer plan schemas it does not support; do not hand-downgrade project data to satisfy an older runtime.

### Uninstall

```bash
# Preview removal
python3 compat/pyramid-task-standalone/scripts/pyramid_skill.py uninstall --host codex --dry-run

# Remove the installed skill and its kept .previous copy
python3 compat/pyramid-task-standalone/scripts/pyramid_skill.py uninstall --host codex
```

- If `pyramid-task-standalone` is not installed at that location, `uninstall` exits `0` with `action: "not-installed"`.
- If the installed skill directory contains modified or extra files, `uninstall` refuses unless `--force` is passed.
- **What is always preserved**: project `.pyramid/` directories, handoffs, proofs, chronicles, saved private checkpoints, usage databases (`~/.local/state/pyramid-task`), other skills, installed plugins, and host settings are never modified or deleted.

## Verification status and boundaries

Keep executed checks, isolated host discovery probes, and unverified or user-owned acceptance distinct:

- **Executed in isolated temporary directories (`env -i` with private `HOME`, `CODEX_HOME`, `CLAUDE_CONFIG_DIR`, `PYRAMID_USAGE=off`, `PYTHONDONTWRITEBYTECODE=1`, macOS arm64, Python 3.12.13)**:
  - CLI lifecycle and refusal coverage: `build --output` outside the source tree, `install --host codex|claude` and `--skills-dir`, idempotent repeat `install`, `--dry-run` no-write verification, `verify --project`, intact version swap and two-way `rollback` (using a synthetic `5.3.1` bundle), damaged-copy `rollback` discarding the damaged copy, missing/modified/extra file detection, `--force` local-change handling, `uninstall` and repeat `not-installed`, and Python 3.9.6 refusal (`exit 2` with JSON).
  - Manifest, schema, and recovery safety: `schemas/install.schema.json` (Draft 2020-12) and the installer both validate real builds from exported non-Git trees (`source: null`) and Git checkouts (`source.commit` + `uncommitted_changes: false`) and reject missing/mistyped/unknown fields and trailing-newline values while preserving the directory. The `project_format: 3.0` difference is explicitly bounded (`3` is accepted by both; `3.0` passes JSON Schema but the CLI exits `2` without modifying files; booleans, `0`, non-integers, and strings are rejected by both). Separately, unmanaged non-empty `.staging`/`.old`/`.removing` leftovers and managed leftovers with extraneous files are rejected untouched while empty leftovers and valid interrupted runs recover cleanly (and `--dry-run` preserves pending leftovers). Independently of leftover tests, all three unmanaged `.previous` shapes (non-empty directory, regular file, symlink) stay untouched across 18 destructive upgrade/rollback/uninstall combinations (including `--force` and `--dry-run`), and 12 same-version repeat-install combinations match the three `.previous` shapes (`0`/`unchanged` for directory, `2` untouched for file or symlink).
  - Existing V3 and plugin parity: a V3 project created and paused with the `5.3.0` plugin runtime continued through `verify --project`, resume, failed audit rework, and closure using the schema-bundled standalone runtime with matching lifecycle and head invariants; full lifecycle runs matched the plugin runtime and `models pin` runtime digest.
  - Isolated host discovery probes: Codex `0.180.0` (`codex debug prompt-input`, exit `0`) and Claude Code `2.1.358` (`-p --output-format stream-json --verbose` against a local loopback HTTP stub returning HTTP 400 so no live model call occurs) each discovered the single `pyramid-task-standalone` entry from the schema-bundled build, coexisted with the 17 `pyramid-task:<name>` plugin workflows installed from a temporary local marketplace, and retained all 17 plugin workflows after uninstalling the standalone copy.
  - Local independent full validation and test suites (final schema-bundled tree, macOS arm64, Python 3.12.13, `jsonschema` 4.26.0):
    - `git diff --check`: exit `0`.
    - `python3 tools/validate_repository.py`: exit `0` (17 plugin skills, 71 plugin schemas, standalone router, metadata, and bundled `install.schema.json`).
    - `make check`: exit `0` — plugin suite **427 passed, 0 failed, 5 skipped** (4 optional local Lean 4 tests and 1 disposable Docker network test); maintainer tools suite **66 passed, 0 failed, 0 skipped** (including `test_standalone_skill.py` **12 passed, 0 failed, 0 skipped** and `test_skill_guidance.py` **18 passed, 0 failed, 0 skipped**). (Earlier pre-schema candidate checks recorded 427/0/5 plugin and 63/0/0 maintainer results separately.)
- **Not verified here / reserved for user acceptance**: remote CI has not been run or verified; standalone installation flows were not separately executed in Linux containers or on Windows; live model execution following the routed workflows in real Codex or Claude Code sessions with real accounts, installation into the user's real home or Orca configuration, and end-to-end Monitor/Orca integration remain outside automated standalone verification.
