# Standalone runtime baseline

Run from a clean checkout with Python 3.10 or later.

```sh
python3 -I -S -B tools/tests/test_standalone.py -v
```

The test builds disposable projects from the shipped example plan using the CLI. It copies the installable runtime into a temporary directory, supplies a private home, removes external commands from the search path, disables site packages and routes local live-view requests directly to loopback. No project data or generated outputs need to be checked in.

## Expected observations

The reference is the 5.3.0 example plan at revision 1. These are checkpoints in one lifecycle.

| Graph version | Operation | Expected result |
| --- | --- | --- |
| 1 | Create | Active, RESEARCH-101 ready |
| 3 | Pause after claim | Active, RESEARCH-101 paused, no ready task |
| 6 | Resume, submit and fail review | RESEARCH-101 needs rework and is ready again. Closure fails. |
| 21 | Repair, verify all four executable nodes, audit the outcome and intent, close | Completed, six verified nodes, one chronicle and a final report |

Compare the same expectations with local usage collection enabled and disabled. Each run checks the entire committed event sequence, the preceding event IDs and file digests, and agreement between the published head, graph and CLI context. Timestamps, digests, event and context IDs, temporary paths and the live port are local to each run.

The live test subscribes to `/events` before taking a task. It checks the new `graph` event against the committed context and fetches the same publication from `/api/graph`. The lifecycle tests read the intent, task, pause handoff and final report Markdown and check their content. The routing test replaces the provider call with a synthetic response, exercises the native receipt path and checks the node activity counter. No model or browser is required. Visual layout and real provider behavior require separate evidence.

The suite is also part of the existing maintainer test discovery command.

## Retain a checkpoint

Use `tools/standalone_fixture.py` from the repository root with a new or empty directory.
The caller owns the directory and removes it when finished. The fixture uses only
the files listed by the runtime pinning code, including `hosts/` and `.claude-plugin/`.

```python
from pathlib import Path
from tools.standalone_fixture import build_fixture

fixture = build_fixture(Path("sample-paused"), "paused")
print(fixture.root)
print(fixture.cli("inspect", "--status"))
```

Choose `active`, `paused`, `failed` or `closed`. Use `usage=True` to record local usage
inside the fixture. The default disables collection. Use a different directory
for each checkpoint. When validating the checkout, run
`PYTHONDONTWRITEBYTECODE=1 python3 tools/validate_repository.py` to avoid local caches.

For installing and maintaining the self-contained standalone skill (`pyramid-task-standalone`) on Codex and Claude Code without the plugin, see [Standalone skill installation](standalone-skill.md) ([简体中文](standalone-skill.zh-CN.md)).
