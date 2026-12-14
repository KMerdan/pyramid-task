# Evidence-Based Pathfinder Workflow

Use this workflow for creation and replanning. The goal is not to maximize task count; it is to establish a defensible route from the observed current state through demonstrable increments to a testable intended state. Read `demonstrable-increments.md` before shaping a software or product-delivery path.

## 1. Normalize the intent

Record:

- actor or beneficiary;
- current state;
- desired final state;
- observable success evidence;
- invariants and constraints;
- non-goals;
- facts, assumptions, and unresolved questions.

Classify ambiguity as blocking, assumption-worthy, or locally decidable. Ask about blocking ambiguity. Record other assumptions with confidence and a validation node when the assumption is load-bearing.

## 2. Gather evidence

Inspect the repository, tests, schemas, architecture, existing plans, operational history, incidents, and relevant authoritative sources. In an existing system, build or validate the asset baseline and dependency relations before selecting the change path. Give each evidence item a stable ID, claim, source, confidence, freshness note, and supported nodes. Record contradictions instead of averaging them away.

Stop research when every critical edge is supported, explicitly assumed with an early validation node, or identified as blocking. More sources are not a substitute for resolving a load-bearing contradiction.

## 3. Construct the pathfinder

Backward-chain from the final intent by asking what must be true immediately before it. Repeat until reaching implementable or researchable conditions.

Forward-chain from the repository's current state by asking what can be built and meaningfully tested now. Reject backward paths that cannot connect to the forward chain.

Before decomposing activities, identify the current demonstrable baseline and the smallest honest ladder of actor-visible, testable states to the intent. For software, make each rung buildable or launchable with a meaningful scenario. Preserve one rung when no smaller honest increment exists; do not manufacture demos or treat setup as user value.

Use outcome nodes for required states. Use executable nodes for actions that establish or test those states. Use joint audit nodes to test whether sibling branches compose.

For brownfield paths, map proposed tasks to direct and transitive assets. Use past failures and criticality to determine required inspection, recovery, compatibility, and monitoring nodes. An impact edge without a credible inspection path remains a planning gap.

## 4. Compare paths

Compare material alternatives on:

- evidence strength;
- constraint fit;
- risk and failure containment;
- reversibility;
- dependency burden;
- testability;
- migration and compatibility cost.

Mark one path primary. Keep alternatives when they are plausible fallbacks. Mark a rejected path with the decision and evidence that rejected it.

## 5. Convert to a pyramid

Set level as distance from the intent: the intent is level 0 and implementation detail increases downward. Set wave as the earliest safe execution sequence; do not confuse wave with level or with a demonstrable increment.

Represent every increment as an outcome with its own `validated-by` audit gate. Prefer a cumulative chain in which each verified increment outcome contributes to the next and the final increment contributes to the intent. Make each later gate depend on the previous verified increment outcome for acceptance order and re-establish inherited observable behavior against the current candidate. Add a separate final intent gate only for additional direct branches or distinct release-level composition evidence.

Convert shared prerequisites to foundation tasks, uncertain edges to research tasks, contracts to contract tasks, branch composition to integration and audit tasks, and final success evidence to the intent audit.

Make parallelism a consequence of honest contracts, not an extra plan annotation. Put genuinely independent siblings in the same wave, give them narrow non-overlapping write and generated-output scopes, and route their composition through a shared audit gate. Keep shared setup in an earlier task. Preserve a hard dependency whenever one branch truly consumes another branch's result. The runtime derives safe groups from current state; the planner never stores a parallel batch.

## 6. Refine and audit the plan

Run the evidence-based review in `plan-refinement.md` on the complete candidate. Fact-check load-bearing claims, trace requirements in both directions, test each node and dependency for independent justification, and record applied and rejected findings in a `pyramid-plan-review-v1` artifact. Preserve a justified no-change result. Do not optimize task count.

Before creation or replan, check:

- every primary node traces to the intent;
- every intent criterion has an implementation and evidence path;
- the current demonstrable baseline and ordered increment ladder are explicit;
- every increment has actor-visible acceptance, reproducible evidence, and an independent gate;
- later increment gates re-establish prior accepted behavior;
- every executable node is bounded and independently reviewable;
- same-wave siblings intended for parallel work have disjoint declared outputs and no hidden ordering dependency;
- broad executable nodes are left intact unless evidence justifies an approved expansion;
- every multi-branch composition has an audit gate;
- every brownfield impact has an evidenced inspection and control path proportional to risk;
- every critical assumption has an early validation task;
- dependencies are typed and minimal;
- no hard dependency or hierarchy cycle exists;
- alternative and rejected paths cannot enter the ready frontier.
- the review preserves intent, success evidence, safety, and applicable assurance.

## 7. Repair failures

Apply [check diagnosis](corrective-planning.md) before selecting a repair. Preserve implementations with pending proof gaps and invalidate dependent proof. Route executable product failures to `needs-rework`. Preserve still-valid implementation and evidence. Repair locally when the mechanism remains valid; replan when a load-bearing assumption, contract, or selected path is invalid. Never lower the original success criterion merely to make the graph complete.
