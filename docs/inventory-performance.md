# Local inventory performance and restart checks

The [inventory commands](../plugins/pyramid-task/references/intent-inventory.md)
serve two different workloads. A routine task update should publish its own
summary with bounded work. A user asking to locate work can request an
inventory-wide lookup or a filesystem scan. This benchmark measures what an
agent or terminal user waits for in each case.

## Runs and scope

The isolated inventory revision was `fa696153d9456deb92ebe458ebc59f353fbc6cc5`.
The comparison used the pinned 5.3.0 revision
`db2844c0a7e81641e82f0efbdf3fabf11af52ac6`. Both ran locally on macOS with
Python 3.12.13. The measured CLI ran in a fresh subprocess for every sample,
including interpreter startup, file checks, instrumentation and JSON output.
No editor, monitor, live provider or running agent was required.

The follow-up classification change in `d792020` keeps a named backup or fixture from
hiding the sole live copy when rebuilding a missing index. The scale fixture
has an indexed observation for every project. It does not exercise that
cold-rebuild branch. The [CLI regression](../plugins/pyramid-task/tests/test_intents.py) covers this distinction
and the ambiguous case with two ordinary copies.

Run the following from a checkout containing the pinned baseline commit and
both measurement tools. The optional `--skip-baseline` flag on the scale
tool supports a candidate-only smoke test in a shallow checkout.

```sh
python3 -B tools/benchmark_inventory.py --samples 3 --sizes 100 1000 10000 --output scale.json
python3 -B tools/benchmark_inventory_restarts.py --samples 3 --output restarts.json
python3 -B tools/run_unit_tests.py discover -s tools/tests -p test_benchmark_inventory.py
```

The [scale samples](../benchmarks/inventory/scale.json) and
[restart samples](../benchmarks/inventory/restarts.json) contain counts,
timings and revision identifiers only. The tools isolate the inventory,
checkpoint store, state directory and home. They remove temporary projects
on exit. Each table row summarizes three measured calls. The nearest-rank
p95 is the slowest of three observations. Treat these as small local samples
under concurrent development load. They cannot establish production latency
percentiles or a fixed speedup.

## Scale

At each size, the candidate has one writable V3 greenfield project and the
remaining synthetic projects have distinct root, metadata and lock identities.
They share immutable file contents through hard links. The fixture generator
uses the runtime serializers to seal the local summaries. Each discovery
validates all the actual V3 projects. This stresses repeated IDs and indexed
lookups. It does not measure large disjoint codebases, exhausted storage or
remote volumes.

Each writer takes `RESEARCH-101` on its own project before each timed
`update --status release`. The two writers alternate order on the same
machine with the same local inventory. 5.3.0 has no global intent command.
The candidate runs `intents --attention` at its default limit and
`intents discover --root DIR --scan-limit 100000` in the authorized tree.
The tables give median distinct paths read, median JSON bytes and latency
in milliseconds.

| Intents | Operation | Median ms | p95 ms | Paths | Bytes |
| ---: | --- | ---: | ---: | ---: | ---: |
| 100 | 5.3.0 update | 137.6 | 141.0 | 37 | 2,262 |
| 100 | Candidate update | 164.3 | 183.3 | 44 | 2,262 |
| 100 | Attention | 493.3 | 531.6 | 1,405 | 87,742 |
| 100 | Discovery | 441.8 | 479.8 | 1,513 | 17,951 |
| 1,000 | 5.3.0 update | 132.9 | 133.5 | 37 | 2,262 |
| 1,000 | Candidate update | 160.0 | 162.6 | 44 | 2,262 |
| 1,000 | Attention | 1,042.7 | 1,045.0 | 4,329 | 88,518 |
| 1,000 | Discovery | 3,295.5 | 3,373.9 | 15,013 | 17,956 |
| 10,000 | 5.3.0 update | 252.3 | 260.1 | 37 | 2,262 |
| 10,000 | Candidate update | 286.3 | 288.6 | 44 | 2,262 |
| 10,000 | Attention | 4,740.3 | 6,388.9 | 13,329 | 88,561 |
| 10,000 | Discovery | 63,776.4 | 65,067.9 | 150,013 | 17,961 |

All 36 measured scale calls completed. Every candidate foreground update
read one inventory shard and never enumerated the inventory. The alternating
claim and release add events, which accounts for the small variation in
paths within each set of three. The 5.3.0 update read no private summaries.
The extra validation and publication carry a measurable cost.

Attention reported all indexed rows, returning a page of 20. It revisited
100, 256 and 256 live sources respectively and reported 0, 744 and 9,744
unchecked sources. Discovery validated the full selected scope at all three
sizes. The bounded attention check still reads each local summary. Explicit
discovery can take considerably longer.

## Restart and independent creation

The restart fixture uses a real linked Git worktree with one paused task,
a different component in that worktree and 100 unrelated projects. Each
simulation resolves the installed command path through a host manifest and
skill directory. It invokes `lifecycle` and `new-intent --preview` against the
main checkout. The Codex and Claude Code front ends are simulated. The Python
CLI, Git registration, handoff and inventory reads are real. The three modes
rotate order. The missing-index control uses the candidate with an absent
inventory directory.

| Skill path | Command | Index and version | Median ms | p95 ms | Paths | Bytes |
| --- | --- | --- | ---: | ---: | ---: | ---: |
| Codex | Lifecycle | 5.3.0 | 228.3 | 240.6 | 0 | 76 |
| Codex | Lifecycle | Candidate | 260.4 | 268.8 | 2 | 258 |
| Codex | Lifecycle | Missing index | 242.3 | 250.7 | 0 | 76 |
| Codex | Preview | 5.3.0 | 216.6 | 217.2 | 0 | 660 |
| Codex | Preview | Candidate | 260.9 | 273.8 | 2 | 824 |
| Codex | Preview | Missing index | 248.3 | 255.8 | 0 | 660 |
| Claude Code | Lifecycle | 5.3.0 | 215.0 | 218.7 | 0 | 76 |
| Claude Code | Lifecycle | Candidate | 265.1 | 280.0 | 2 | 258 |
| Claude Code | Lifecycle | Missing index | 255.2 | 259.3 | 0 | 76 |
| Claude Code | Preview | 5.3.0 | 213.9 | 220.4 | 0 | 660 |
| Claude Code | Preview | Candidate | 272.3 | 322.6 | 2 | 824 |
| Claude Code | Preview | Missing index | 244.0 | 255.0 | 0 | 660 |

All 36 restart calls completed. Every candidate call with the index available
read one marker directory and one summary. The warning contained only these
last-known counts and guidance.

> Last known in other checkouts of this project: 1 unfinished intent(s), 1 paused task(s). Check intents --attention locally. Independent work may continue.

Each baseline and missing-index control returned no warning. The local
lifecycle remained empty in the main checkout and all previews still offered
independent creation. Neither the user-visible hint nor its absence grants
a project action.

## Measurement boundaries

A Python audit hook counts unique paths inside the disposable tree opened
for reading or enumerated as directories. This excludes metadata-only
`stat` calls, the plugin files, Python standard library and Git's internal
file accesses. The CLI's separate `coverage.paths` counts source visits or
walk entries. It has different units from the paths column above.

There were zero model dispatches in the 72 measured calls. The CLI runs
without a model policy, and the hook rejects unexpected processes or socket
connections. Git and local interpreter platform checks have separate
counters. This measurement does not assess the quality of model responses,
agent behavior in an interactive client, browser performance or network I/O.
