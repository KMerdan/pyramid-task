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

The live test checks the HTML response and a subsequent graph update over HTTP. The routing test replaces the provider call with a synthetic response, exercises the native receipt path and checks the node activity counter. No model or browser is required. Visual layout and real provider behavior require separate evidence.

The suite is also part of the existing maintainer test discovery command.
