# Project and worktree identity contract

[简体中文](identity-contract.zh-CN.md) · [Architecture](architecture.md) · [Runtime navigation](runtime-navigation.md)

This contract defines one read-only local identity model shared by **project principles** (policy enforcement) and the **per-user worktree/project inventory**. Both consumers can ship independently against the same observation, decision, and staleness checks without adding a new top-level command, persistent store, daemon, or canonical event type.

The project directory remains authoritative for policy revisions and task ownership. Per-user inventory records are locators and past observations only.

## CLI entry points

All identity checks are read-only options on `inspect`.

### Runnable examples

Replace `/path/to/...` and `GUARD_TOKEN` with your local paths and previously captured `guard` value:

```bash
# Observe the current project and checkout identity
python3 plugins/pyramid-task/scripts/pyramid.py inspect \
  --project /path/to/project --identity

# Compare a saved prior observation against target project (optionally repeat --candidate)
python3 plugins/pyramid-task/scripts/pyramid.py inspect \
  --project /path/to/project --identity \
  --prior /path/to/prior-observation.json \
  --candidate /path/to/other-checkout

# Confirm that the project still matches a previously obtained identity guard
python3 plugins/pyramid-task/scripts/pyramid.py inspect \
  --project /path/to/project --identity \
  --expected-identity GUARD_TOKEN
```

### Syntax and exit codes

| Syntax | Output schema | Exit code |
| --- | --- | --- |
| `inspect --project ROOT --identity` | `pyramid-identity-observation-v1` | `0` (missing, unreadable, or damaged roots are reported in `status`, never by creating files or locks) |
| `inspect --project ROOT --identity --prior FILE [--candidate ROOT]...` | `pyramid-identity-decision-v1` | `0` for all three `relation` outcomes (`continuous`, `separate`, `uncertain`) |
| `inspect --project ROOT --identity --expected-identity GUARD` | `pyramid-identity-observation-v1` | `0` if unchanged and verified; `2` if changed or unverifiable |

Other exit code `2` refusals:
- `--prior`, `--candidate`, or `--expected-identity` is passed without `--identity`;
- `--prior` file is missing, corrupt, altered, or does not represent a verified live project observation;
- `--candidate` is supplied without `--prior`;
- `--prior` and `--expected-identity` are combined;
- more than 32 `--candidate` paths are supplied.

`--prior` accepts a previously saved observation JSON verbatim. Comparison automatically re-reads the previous path recorded inside `--prior` (it does not need to be repeated in `--candidate`). Reads are bounded to explicitly given locations (`--project`, `--candidate`, the prior recorded path) and their Git administrative directories; to locate `.git` and distinguish offline volumes, ancestor directories are only queried for their device number and `.git` presence—ancestor directories are never listed and sibling projects are never opened (`git rev-parse` itself still reads Git's global configuration).

## Five identity layers

| Layer | Identifying signals | Notes |
| --- | --- | --- |
| `repository` | `device:inode` of Git common dir (`--git-common-dir`) | `null` outside Git |
| `checkout` | `device:inode` of worktree top-level and Git admin dir, plus bidirectional Git worktree registration | `kind`: `main`, `linked`, `separate` (`.git` is a file or link), or `directory` (non-Git). `null` if Git exists but cannot be read |
| `project` | `device:inode` of root and `.pyramid`, plus filesystem anchors and history origin | `identities.project` holds `id`, `metadata`, and `anchors` (`{file: "lock"\|"ledger", native, changed_ns}` where `changed_ns` is string `st_ctime_ns`) |
| `intent` | `project`, `plan_id`, and genesis event (`id` + `sha256`) | `identities.intent` holds `id`, `plan_id`, and `genesis` (`{id, sha256}` or `null`). Matching `plan_id` with a different first event is a different intent |
| `task` | `intent.id` and `node_id` (with `claim` compared separately) | `identities.tasks` lists `{id, node_id, claim}` for nodes currently active, paused, or claimed by an owner. `id` is derived from `intent.id` and `node_id` (changing owner does not change `task.id`); `claim` is a separately compared lease/claim digest |

An observation's `id` is a label for that observation only. Identical `id` values never replace a continuity decision, and `id` changes if the filesystem device number changes.

## Observation and decision fields

### Observation (`pyramid-identity-observation-v1`)

- **Envelope**: `schema`, `authority` (fixed `"reference_only"`), `guard` (`null` whenever `status != "verified"` or `role == "snapshot"`), and `digest` (unkeyed SHA-256 covering every other field of the observation, including `observed_at`, to catch corruption or casual edits when the digest is not recomputed; it cannot defend against deliberate forgery and must not be used as an identity or revision identifier—use `guard` to check whether the project changed).
- **Per-user local observation**: `observed_at`, `path`, `root` (`device:inode` or `null`), `role` (`live` or `snapshot`; snapshots are recognized only under `.pyramid/archives/<id>` and `.pyramid/local-v1/staging/<job>/<x>` and always include `"snapshot"` in `reasons`).
- **Status**: `verified`, `no-project` (including a `.pyramid` directory that contains only a `lock` file), `unverified`, `absent`, `unreachable` (any unreadable root or `.pyramid` entry reports `unreachable` + `unreadable`, never `absent` or `no-project`).
- **Observation reasons** (`history-missing` appears in observations only, not in decisions): `root-missing`, `unreadable`, `project-missing`, `metadata-redirected`, `project-invalid`, `storage-pending`, `changed-while-reading`, `history-missing`, `git-unreadable`, `worktree-unregistered`, `snapshot`.
- **Identities**: `repository`, `checkout`, `project`, `intent`, `tasks` (when `status != "verified"`, `project` and `intent` are `null` and `tasks` is `[]`).
- **Project revision (`revision`)**: `context_id`, `plan_revision`, `graph_version`, `lifecycle`, `event` (`{id, sha256, type, at}` or `null`), `head_sha256`, and `ledger` (`{origin, chain_sha256, entries}` or `null`). Non-null only when `status == "verified"`. `head_sha256` uses the same algorithm as local resource-claim registration.

Both `identity-observation.schema.json` and `identity-decision.schema.json` enforce strict end-of-string anchors (`(?![\s\S])`) on fixed-format fields (hashes, `device:inode`, `changed_ns`, event IDs, and `context_id`) so trailing newlines are rejected identically by schema and runtime. Free-text fields such as paths, timestamps, `plan_id`, and `node_id` remain non-empty strings in schema; unintended edits are caught by `digest`.

Project policy may bind **only** `identities.project` and `revision`. Per-user fields such as `observed_at`, `path`, and `digest` are local observations, never policy revisions.

### Decision (`pyramid-identity-decision-v1`)

- **Envelope & endpoints**: `schema`, `authority` (`"reference_only"`), `decided_at`, `prior` (`{path, observed_at, guard}`), and `target` (`{path, status, guard}`).
- **`relation` & `reasons`**: `continuous`, `separate`, or `uncertain` — the weakest relation across `repository`, `checkout`, and `project` (ordered `continuous` > `uncertain` > `separate`). When `relation == "continuous"`, top-level `reasons` is `[]` and `successor` is a non-null path. `intent` and `tasks` do not change the overall project relation and are reported separately.
- **`levels`**: per-layer `{relation, reasons}` for `repository`, `checkout`, `project`, and `intent` (`repository` and `checkout` may be `null` when not comparable).
- **`tasks`**: array of `{node_id, relation, claim}` for each task from the prior observation (`claim` is `unchanged`, `changed`, `absent`, or `null` when not continuous).
- **`last_known`**: `{path, status}` (or `null`) reporting the current status of the prior path (`verified`, `replaced`, `uncertain`, `absent`, `unreachable`).
- **`successor`**: the single location verified as continuous, or `null`.
- **`review`**: candidate paths requiring human review (omits paths that no longer exist).
- **`candidates`**: other inspected locations as `{path, relation, reasons}` only — never another project's plan contents.
- **`invalidated`**: when continuous, lists stale facets to re-read (`location`, `device`, `repository`, `intent`, `claims`, `revision`, never `"all"`); when not continuous, fixed to `["all"]`.
- **Decision-specific reasons**: `repository-changed`, `repository-missing`, `checkout-changed`, `root-changed`, `metadata-changed`, `anchor-changed`, `anchor-missing`, `device-changed`, `history-unrelated`, `history-forked`, `history-behind`, `history-unconfirmed`, `intent-changed`, `original-verified`, `successor-ambiguous`.

## Core decision rules

1. **`continuous`** requires native filesystem identity and Git bidirectional registration (when applicable) to match the prior observation, **at least one** anchor (`lock` or first `ledger` file) to remain unchanged, AND project history to include the prior observation's last event and history chain. Requiring at least one matching anchor avoids false negatives when cold restore replaces `history` or `chmod` touches `lock`.
2. **`separate`** requires positive evidence: unrelated history origin (`history-unrelated`), forked history (`history-forked`), registered as a different worktree in the same repository (`checkout-changed`), no project at target (`project-missing`), archive/staging snapshot (`snapshot`), or the original instance is verified elsewhere (`original-verified`).
3. **Everything else is `uncertain`** and surfaced in `review` (unless the path is absent with no existing candidate to review).
4. **Single live instance rule**: one project instance can live in only one place. Once one location is verified as the original instance, every other copy is `separate` with `original-verified`.
5. **Identifiers alone never prove continuity**: identical `plan_id`, `context_id`, handoff content, or Git branch name do not establish continuity.
6. **Inode reuse defense**: matching `inode` is necessary but not sufficient; when no anchor matches its prior `changed_ns`, comparison yields `uncertain` (`anchor-changed`), catching ext4/Linux inode reuse.
7. **Device renumbering**: a changed device number is accepted only when path and `inode` are unchanged and at least one anchor matches, marking `device` in `invalidated`.
8. **Offline volume vs. missing root**: when a prior path is missing and its nearest existing ancestor resides on a different device, `last_known.status` is `unreachable` rather than `absent`. Unreadable paths or offline volumes never establish loss.

## Identity decision table

The table below maps the required move, copy, restore, redirect, and isolation scenarios (27 CLI scenarios and 7 pure-rule boundary cases). `levels` are ordered `repository / checkout / project / intent`.

### Move, reuse, and Git worktree scenarios

| Case ID | Scenario | Overall `relation` | `levels` (`repo/checkout/project/intent`) | Required `reasons` / key outputs |
| --- | --- | --- | --- | --- |
| `linked-move` | Linked worktree `A` (with paused `RESEARCH-101`) moved via `git worktree move A C`; inspect `C` | `continuous` | `continuous / continuous / continuous / continuous` | `tasks.RESEARCH-101: continuous`, `last_known: absent`, `successor: C`, `invalidated: ["location"]`, `review: []` |
| `old-path-reused` | After `linked-move`, create a new linked worktree at `A` with the same plan; inspect `A` with `--candidate C` | `separate` | `continuous / separate / separate / separate` | `history-unrelated`, `tasks.RESEARCH-101: separate`, `last_known: replaced`, `successor: C`; `A` inherits nothing from `prior`, `C` keeps prior identities and revision |
| `old-path-empty-checkout` | After `linked-move`, create a new linked worktree at `A` without creating a project; inspect `A` | `separate` | `continuous / separate / separate / separate` | `project-missing`, `last_known: absent`, `successor: null` |
| `aba-b-present` | Non-Git: create `A` at `P`, save `prior`, `mv P Q`, create `B` at `P` with same plan; inspect `P` | `separate` | `null / separate / separate / separate` | `history-unrelated`, `successor: null` |
| `aba-a-returns` | After `aba-b-present`, save `priorB`, move `B` away, `mv Q P`; inspect `P` against `prior` | `continuous` | *(all applicable continuous)* | `invalidated: []`, `last_known: verified` (comparing `P` against `priorB` yields `separate`) |
| `raw-move` | Move linked worktree with plain `mv` (without `git worktree move`) | `uncertain` | `continuous / uncertain / continuous / continuous` | `worktree-unregistered` (becomes `continuous` after `git worktree repair`) |
| `main-moved` | Move main repo while linked worktree stays put and its `.git` pointer breaks | `uncertain` | `uncertain / uncertain / continuous / continuous` | `git-unreadable`, `last_known: uncertain` |
| `second-worktree-tracked-metadata` | `.pyramid` committed in main repo `A`; `git worktree add C` on same commit; inspect `C` | `separate` | `continuous / separate / separate / separate` | `checkout-changed`, `original-verified`, `last_known: verified`, `successor: A` |
| `git-init-in-place` | Non-Git project saves `prior`, then runs `git init` in place | `continuous` | `null / null / continuous / continuous` | `invalidated: ["repository"]` |

### Clone, byte-for-byte copy, divergence, and restore scenarios

| Case ID | Scenario | Overall `relation` | `levels` (`repo/checkout/project/intent`) | Required `reasons` / key outputs |
| --- | --- | --- | --- | --- |
| `clone-tracked` | `.pyramid` committed in main repo; independent `git clone` on same commit while main still exists | `separate` | `separate / separate / separate / separate` | `original-verified`, `last_known: verified`, `successor: main` |
| `clone-original-gone` | Same as `clone-tracked`, then main repo is deleted; inspect `clone` | `uncertain` | `uncertain / uncertain / uncertain / uncertain` | `last_known: absent`, `successor: null`, `review: ["clone"]` |
| `byte-copy` | Non-Git: byte-for-byte copy `n` → `m` with identical task state and handoff while `n` exists | `separate` | *(separate)* | `original-verified`, `last_known: verified`, `successor: n` |
| `byte-copy-original-gone` | Same as `byte-copy`, then `n` is deleted; inspect `m` | `uncertain` | *(uncertain)* | `last_known: absent`, `successor: null`, `review: ["m"]` |
| `divergent-copies` | Copy diverges (each side claims a different task); `prior` from `n` after fork, then `n` is deleted; inspect `m` | `separate` | *(separate)* | `history-forked`, `successor: null` (divergent copies stay visible and separate) |
| `linked-copy` | `cp -R` linked worktree `A` to `E` so both `.git` files point to the same admin dir | `separate` | `continuous / separate / separate / separate` | `worktree-unregistered`, `original-verified` |
| `runtime-restore` | Create `PLAN-001` (`p1`), `reset` to `PLAN-002` (`p2`), then Pyramid `restore` archived `PLAN-001` | `continuous` | vs `p2`: `null / continuous / continuous / separate`; vs `p1`: `null / continuous / continuous / continuous` | vs `p2`: `invalidated: ["intent", "revision"]` (project continues, intent switches) |
| `backup-restore` | Copy directory as backup, delete original, restore backup to original or new path | `uncertain` | *(uncertain)* | `successor: null` (reason may be `anchor-changed` on ext4 inode reuse or `root-changed`/`metadata-changed` on APFS; both must be `uncertain`) |
| `rollback-in-place` | Save old `.pyramid` contents, advance a task and save `prior`, then write old contents back over the same inode | `uncertain` | *(uncertain)* | `history-behind` |
| `snapshot` | Inspect an archive directory `.pyramid/archives/<id>` as root | `separate` | *(separate)* | `snapshot`, `observation.role: "snapshot"` |

### Redirected metadata, V3 compatibility, access errors, and guard scenarios

| Case ID | Scenario | Outcome | Key fields / behavior |
| --- | --- | --- | --- |
| `redirected-metadata` | Move `P/.pyramid` elsewhere and replace with a symlink back to it | `uncertain` | `reasons: ["metadata-redirected"]`; observation has `status: "unverified"`, `revision: null`, `identities.project: null` |
| `redirected-alias` | `X/.pyramid` symlinks to untouched `P/.pyramid`; inspect `X` | `separate` | `reasons: ["metadata-redirected", "original-verified"]`, `successor: P` |
| `legacy-no-ledger` | Existing V3 project without `.pyramid/history` | `continuous` | Observation has `status: "verified"`, `reasons: ["history-missing"]`, `revision.ledger: null` (continuity checked via events) |
| `missing-root` | Target path does not exist | Observation `absent` (`root-missing`); with `--prior`: `uncertain`, `last_known: absent`, `successor: null`, `review: []` | Strictly read-only: creates no directories or lock files |
| `denied-root` | Parent directory lacks execute/traverse permission | `uncertain` | `last_known: unreachable`, observation `status: "unreachable"`, `reasons: ["unreadable"]`, `review: [target]` |
| `uncommitted-event` | Event file written without publishing `head.json` | Observation `unverified` | `reasons: ["project-invalid"]`, `revision: null` |
| `stale-guard` | Capture `guard`, claim a task, then call `--expected-identity GUARD` | Exit `2` | Editing ordinary source files leaves `guard` valid (exit `0`) |
| `inventory-lost` | Delete or corrupt the `--prior` file | Comparison exits `2` | Uncompared `inspect --project ROOT --identity` output is field-for-field identical (except `observed_at` and `digest`) |

### Pure-rule boundary cases (`pyramid_identity.decide`)

Pure entry signature: `decide(prior, target, others=(), last_known=None, *, decided_at)`, where each place is an `(observation, evidence)` pair (`evidence` is comparison-only and never serialized into observations: `{"device": <nearest reachable dir device or null>, "chains": [...], "events": [{"plan_id", "graph_version", "id", "sha256"}]}`). Helper pure APIs: `seal(facts)` (rebuilds an observation with `id`, `guard`, `digest`), `check(value)`, and `check_prior(value)`. Read-only I/O entry points in `pyramid_identity_io`: `observe(place, prior=None)`, `compare(prior, target, candidates=())`, and `confirm(target, guard)`.

| Case ID | Input condition | Expected outcome |
| --- | --- | --- |
| `inode-reused-by-other-project` | Identical `device:inode`, different `ledger.origin` | `separate` (`history-unrelated`) |
| `inode-reused-by-copy` | Identical `device:inode` and continuing lineage, with both anchors (`lock` and first `ledger`) having different `changed_ns` / `ctime_ns` | `uncertain` (`anchor-changed`) |
| `device-renumbered-in-place` | Same path, `inode`, and anchors; only `device` changed | `continuous` (`invalidated` includes `device`) |
| `device-changed-elsewhere` | Both path and `device` changed; `inode` and anchors identical | `uncertain` |
| `volume-offline` | Prior path missing and nearest existing ancestor is on another `device` | `last_known: "unreachable"` (not `absent`) |
| `mountpoint-empty` | Same path has no project and root `device` differs from `prior` | `uncertain` (`device-changed`), `last_known: "unreachable"` |
| `two-verified` | Two distinct locations both satisfy continuity | Both `uncertain` (`successor-ambiguous`), `successor: null` |

## Trusted project boundary and staleness detection

- **Trusted boundary**: only real directory entries inside `ROOT/.pyramid` published by `head.json` and passing existing V3 integrity validation are trusted. If `.pyramid` or canonical entries under it are symlinks, the runtime refuses to follow them and reports `metadata-redirected`.
- **Committed visibility**: readers observe only lifecycle changes published through `head.json`. Uncommitted/partial event writes are never treated as valid state (`project-invalid` or `changed-while-reading`).
- **Unfinished model change**: while `.pyramid/model-runs/reselection.pending.json` exists, even damaged, the project is `unverified` with `project-invalid`, or `changed-while-reading` when the last read attempt still sees a change. This also holds after the new head is published. The query never recovers the change, takes the project lock or waits for its holder, for the target, a candidate or the prior's path. Run `validate` to finish or undo the change, then observe again. `storage recover` does not handle it.
- **Staleness detection**: `guard` binds path, repository, checkout, project identity, first history record anchor (`ledger`), and committed `revision` — deliberately excluding the `lock` anchor because taking the project lock may create `lock`. Snapshots and unverified observations have `guard: null`. Editing source files does not invalidate `guard`; any committed event, history entry, move, or worktree registration change invalidates it.
- **Preview-to-apply check**: callers capture `guard` at preview time and re-confirm it under the project lock via `pyramid_identity_io.confirm(project, guard)` before mutating state.
- **Zero authority escalation**: an identity decision never transfers task ownership, grants a waiver, selects a controlling policy, or mutates registrations. Existing local resource-claim registrations continue entering `protected` after a move under their existing rules.

## Two consumer boundaries

| Dimension | Principles (`#41`, `#44`) | Inventory (`#50`, `#61`–`#63`) |
| --- | --- | --- |
| Inputs | Current observation and `guard` | Saved prior observation and current/candidate locations |
| Permitted | Bind `identities.project.id` and `revision`; confirm `guard` under lock before writing | Update locator on verified `continuous`; surface `uncertain` candidates for review |
| Prohibited | Reading the per-user inventory or prior observations | Transferring task ownership, granting waivers, or selecting controlling policy from a cached match |
| Inventory removed or corrupt | Zero effect on policy enforcement | Re-observe; comparison against a corrupt `--prior` file exits `2` |

A managed worker checkout has no `.pyramid` directory of its own: its observation status is `no-project`, and it carries no independent policy. It is governed by the coordinator project that registered it, and callers must pass that coordinator project root explicitly rather than inferring it from the checkout.

## V3 compatibility and non-Git roots

- No field or digest algorithm in `head.json`, `state.json`, `project.json`, events, history chronicles, resource-claim registries, or cold-storage transaction records is changed.
- Existing V3 projects that predate `.pyramid/history` remain `status: "verified"` with `reasons: ["history-missing"]` and `revision.ledger: null`, establishing continuity through committed events.
- Non-Git project roots are fully supported with `identities.repository: null` and `identities.checkout.kind: "directory"`.

## Known limits and verification status

- **Whole-volume clone at identical path**: a block-level disk clone or snapshot that preserves both `inode` and `ctime_ns` mounted at the exact same path is indistinguishable from the original.
- **Anchor metadata mutations**: running `chmod`, `chown`, or creating a hard link on `.pyramid/lock` updates its `ctime_ns`; if the first history record file also changes `ctime_ns`, comparison falls back to `uncertain`.
- **Same-account tampering**: this contract prevents accidental misidentification and cross-project leakage; it does not defend against deliberate forgery by a user with write access to the project directory.
- **Offloaded/removed archive gap**: if a prior observation was captured after an intent was archived and before the next intent started, and that archive was later removed from the machine, no local record can prove continuity and comparison yields `uncertain` (`history-unconfirmed`).
- **Deleted root after device renumbering**: if a volume's device number changes and a previously observed root was also deleted, `last_known.status` reports `unreachable` rather than `absent` because device renumbering cannot be distinguished from an offline volume.
- **Separate checkpoint key scope**: private working checkpoints currently key on path, `plan_id`, and creation time, so placing a byte-for-byte copy at the exact same path collides with that directory; addressing that key belongs to checkpoint continuity work outside this contract.
- **Current verification status**:
  - **Local independent full verification (macOS arm64, Python 3.12.13, Git 2.56.1, `jsonschema` 4.26.0, `PYRAMID_USAGE=off`, `PYTHONDONTWRITEBYTECODE=1`)**:
    - `git diff --check`: exit `0`.
    - `python3 tools/validate_repository.py`: exit `0` (17 skills, 73 schemas).
    - `make check`: exit `0` — plugin suite **460 passed, 0 failed, 5 skipped** (4 optional local Lean 4 tests and 1 disposable Docker network test); maintainer tools suite **48 passed, 0 failed, 0 skipped**.
    - Targeted suites included in the full run: `test_identity.py` **33 passed, 0 failed, 0 skipped** (30 real CLI test methods + 3 schema/fixture-coverage/pure-rule methods covering all 27 CLI scenarios and 7 pure-rule subtests in `plugins/pyramid-task/tests/fixtures/identity/cases.json`, including real `v3.0.0` writer compatibility, linked-worktree move vs. old-path replacement isolation, read-only byte/metadata preservation, corrupt/missing `--prior` isolation, and lock-held `confirm`; the local checkout had the `v3.0.0` tag so the cross-version writer test ran and passed, while shallow checkouts lacking `v3.0.0` skip that test); `test_parallel.py` **19 passed, 0 failed, 0 skipped** (includes verifying `pyramid_identity.py` stays free of `pyramid_core` dependencies).
  - **Linux container supplemental verification (developer self-checks, arm64 disposable containers only, Python 3.12.16, `jsonschema` 4.26.0, overlay on btrfs and tmpfs; not equivalent to remote CI)**:
    - The 30 Git-dependent CLI scenarios previously skipped in the Git-less container: **30 passed, 0 failed, 0 skipped** on Git 2.55.0; **29 passed, 0 failed, 1 skipped** on Git 2.39.5 (`x-relative-worktree` skipped because Git 2.39.5 lacks `git worktree add --relative-paths`).
    - All 59 CLI scenarios: **59 passed, 0 failed, 0 skipped** (788 checks) on Git 2.55.0; **58 passed, 0 failed, 1 skipped** (780 checks) on Git 2.39.5 (identical outcomes on both overlay and tmpfs).
    - Repository suites: `test_identity.py` **33 passed, 0 failed, 0 skipped** on both Git versions and on both overlay and tmpfs (in a shallow clone without tags, run only with Git 2.55.0 on overlay, **32 passed, 0 failed, 1 skipped**, skipping the `v3.0.0` writer test as expected). Targeted checks run once per Git version, on overlay only: `test_parallel.py` **19 passed, 0 failed, 0 skipped**; `test_git_worktree_host.py` **8 passed, 0 failed, 0 skipped**; 45 pure-rule checks passed; `tools/validate_repository.py` exited `0` (17 skills, 73 schemas).
    - Additional full-suite runs in the Linux containers: on tmpfs (Git 2.39.5), plugin suite **459 passed, 0 failed, 6 skipped** and tools suite **48 passed, 0 failed, 0 skipped** (exit `0`; skips: 4 Lean 4, 1 Docker, 1 `ast-grep`); on overlay/btrfs (Git 2.55.0), plugin suite **458 passed, 1 failed, 6 skipped** and tools suite **48 passed, 0 failed, 0 skipped** (exit `1`). The single failure (`test_task_scratch.py::test_handoff`) is a pre-existing 5.3.0 btrfs directory-descriptor listing issue unrelated to this identity contract (reproduced identically on stock 5.3.0 on btrfs and passing on tmpfs; `pyramid_identity_io.py` reopens directories by path and is unaffected).
  - **Cross-Python local developer self-checks (macOS arm64; separate from the local Python 3.12.13 independent counts)**: across each of Python 3.10.19, 3.13.11, and 3.14.2, `test_identity.py` passed **33 passed, 0 failed, 0 skipped** and `test_parallel.py` passed **19 passed, 0 failed, 0 skipped**; across each of Python 3.10.19, 3.12.13, 3.13.11, and 3.14.2, 59 real CLI scenarios (794 checks, 0 failed, 0 skipped) and 45 pure-rule checks passed; separately, 26 rule-mutation checks and 23,205 JSON-corruption fuzz trials passed.
  - **Unverified environments / scope**: remote CI has not been run or verified (and default tagless CI checkouts skip the `v3.0.0` writer test); Linux x86-64 and Linux Python 3.10 / 3.13; live ext4 inode reuse (covered by pure-rule fixtures only); real cross-volume moves, offline disks, and device renumbering (pure-rule fixtures only); third-party backup tools, NFS, Windows, live model auto-selection of the `inspect` skill for identity prompts, and end-to-end `#44` / `#50` consumers (not yet implemented; only `observe`, `compare`, and `confirm` boundaries are exercised).
