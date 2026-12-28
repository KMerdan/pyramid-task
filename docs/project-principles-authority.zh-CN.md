# 项目规则授权、修订与撤销契约

[English](project-principles-authority.md) · [身份判定契约](identity-contract.zh-CN.md) · [系统架构](architecture.md) · [运行时导航](runtime-navigation.md)

Pyramid Task 将**提案（`rule_proposals`）**、**已提交规则记录（`state.rules`）**与**负责人批准**三者严格分离，防止模型输出、计划决策或未经指定的项目文件静默创造、削弱或删除强制项目规则。`authority`（效力）与 `scope`（范围）是两个独立字段：经批准的规则可在 `intent`、`component` 或 `project` 范围生效。

## 三个独立概念

| 概念 | 存放位置 | 谁能写入 |
| --- | --- | --- |
| 提案（`rule_proposals`） | 候选计划的可选顶层字段 | 规划模型或协调器。提案只是请求，本身不产生任何权限 |
| 记录（`state.rules`） | `state.json` 中的可选只增不改修订序列（无规则时不存在该字段） | 仅运行时。读取规则一律使用 `inspect --rules [--full]`（`pyramid-rule-view-v1`），不要直接读取 `state.rules` |
| 批准 | 绑定预览 `rules_sha256` 的命令行批准参数 | 协调器在获得负责人明确同意后传入 |

本契约不提升计划格式版本，也不新增规范文件、事件类型或历史账本记录类型。

## 来源到效力判定表

| 来源 | 不经负责人能否写出这段文字 | 未批准时 | 负责人批准 `rules_sha256` 后 |
| --- | --- | --- | --- |
| `intent`：已接受意图中的约束、非目标或陈述原文（`location` 仅限 `statement`、`constraints`、`non_goals`） | 规划模型起草，协调器提交；后续修改须 `--allow-intent-change` | **仅当 `statement` 与引用原文逐字一致且不带 `counterexamples` 时**为 `established`（仅限本意图）；改写陈述或自加例外均为 `observed` | 至多为请求的 `authority` 与 `scope` |
| `document`：未指定为依据的项目文件（含 ADR） | 能。执行任务也可改写并提交 | `observed` | 同上 |
| `document`：负责人已指定的政策文件，且内容 SHA-256 摘要与指定时一致 | 不能。改动一个字节即失效 | **只认文中以规则 ID 逐字写明、且在指定时的效力与范围双上限内的内容**：陈述与例外（`counterexamples`）完全一致为 `established`，义务也一致为 `mandatory`（若政策文件本身仅批准为 `established`，则至多为 `established`）；其余（未点名原文、截断片段、别处未按规范标注却提到该 ID 的段落、例外不符、超出指定组件或路径范围）均为 `observed` | 同上 |
| `owner`：转述的负责人原话 | 能。模型可能误引 | `observed`，附待确认问题 | 同上 |
| `observation`：代码惯例、测试、发现、执行或审计结果、模型建议、计划决策、基线决策、早先意图约束、多次重复建议 | 能 | `observed` | 同上 |
| `--actor`、`decision.maker` 或提案中的任何批准字样 | 能 | 无作用 | 无作用 |

### 政策文件的指定与读法

提交一条 `"policy": true`、`source.kind: "document"` 且 `authority` 为 `established` 或 `mandatory` 的提案并经负责人批准后，运行时会固定该文件当时的 SHA-256 摘要。将 `"policy": true` 与 `authority: "observed"` 组合提交会在预览和应用阶段均直接被拒绝（退出码 `2`，错误含 `policy needs established or mandatory`）。文件发生任何字节变化即失效，须重新指定。

| 政策文件写法 | 含义 |
| --- | --- |
| `规则 ID: 陈述` | 规则本身。同一 ID 必须**恰好出现一次** |
| `规则 ID 标签: 义务` | 验证义务。标签（不分大小写）仅限：`evidence`、`obligation`、`verification`、`verification obligation`、`证据`、`义务`、`验证`、`验证义务`。有多段时按顺序以空格连成一条 |
| `规则 ID 标签: 例外` | 例外 / 反例。标签（不分大小写）仅限：`exception`、`exceptions`、`counterexample`、`counterexamples`、`例外`、`反例`。提案的 `counterexamples` 必须与文中例外**完全相同**，不能多也不能少 |

政策文件解析与双上限规则：

- **只认完整的段落或列表项**：标题、围栏或缩进代码块、HTML 注释和引用块里的文字均不算陈述。
- **列表项下缩进内容**：列表项下面缩进的内容属于该项的一部分（例如嵌套的“预览时除外”会让该项与未列例外的提案不一致，从而得不到授权）；以同一规则 ID 开头的嵌套项单独计算。
- **所有提到该规则 ID 的段落与列表项**：段落或列表项只要提到该规则 ID（包括引用块和表格），就必须是上面三种写法之一；否则运行时看不出它改变了什么，就不自动授权该规则（降为 `observed`），例如 `RULE-X status: rejected`、`Exception to RULE-X: …`、`RULE-Y: Replaces RULE-X` 或 `> RULE-X was never agreed`。标题、代码块和 HTML 注释里提到则不影响。
- **效力与范围双上限及多次指定**：指定时的**效力和范围**都是上限。只批准为 `established` 的政策文件，其中的规则至多为 `established`（不会升为 `mandatory`）。请求更高 `scope.level` 时收窄到本意图（前提是组件与路径仍不越界）；请求的组件或路径超出指定范围时为 `observed`。同一文件被多次指定时，先取范围能覆盖请求的，再取效力高的。
- **撤销指定**：撤销一条 `"policy": true` 指定规则不会撤销已按它记录的规则，那些规则须逐条处理。

#### 正反例（政策文件与 `intent` 引文）

```markdown
- RULE-RUNNER-CLOSED: Never bypass the batch check.
- RULE-RUNNER-CLOSED evidence: Run the batch job with the editor closed.
- RULE-RUNNER-CLOSED exception: Local dry-run preview
```

- **政策文件正例**：提案逐字匹配 `statement`、义务（可用 `evidence` / `证据` / `验证义务` 等允许标签）、`counterexamples: ["Local dry-run preview"]`，且范围在 `mandatory` 指定路径内时，无需额外批准即为 `mandatory`（若该政策文件仅指定为 `established`，则上限为 `established`）。
- **政策文件反例**：截取半句（如从 `"Never bypass ..."` 截出 `"bypass ..."`）、引用代码围栏里的示例、漏填或自加 `counterexamples`、请求超出指定路径的范围，或在另一段落/引用块/表格里以非规范写法提到该 ID（如 `RULE-X status: rejected`、`Exception to RULE-X: …`、`RULE-Y: Replaces RULE-X`），均得不到授权（保持 `observed`）。提交 `"policy": true` 且 `authority: "observed"` 会直接被拒绝（退出码 `2`）。
- **`intent` 引文正例**：将已接受 `intent.constraints` 原文原样照抄进 `source.quote` 与 `statement` 且不填 `counterexamples`，未批准时即为 `established`（`scope.level: "intent"`）。
- **`intent` 引文反例**：改写 `statement` 或自行添加 `counterexamples`，未批准时降为 `observed`。

- **未批准时的范围收窄**：未经批准（且未命中有效政策文件具名条目）时，范围一律收窄到 `intent`。达到 `mandatory` 必须使批准同时覆盖 `statement` 与 `obligation`。
- **仅限本意图的约束**：批准同时覆盖陈述与义务时为 `authority: "mandatory"` + `scope.level: "intent"`，否则为 `authority: "established"` + `scope.level: "intent"`。

## 提案字段与严格校验

`rule_proposals` 中每条提案都是封闭 JSON 对象（单次提交最多 50 条）：

- `id`：匹配 `RULE-...` 的大写稳定标识，同一提交内不得重复
- `action`：`"record"`（新建）、`"revise"`（修订）或 `"retire"`（撤销）
- `base_revision`：提案依据的现行修订号，新建时为 `0`
- `statement`、`reason`：非空字符串（`"retire"` 仅需 `id`、`action`、`base_revision`、`source`、`decision`、`reason`，可选 `replaced_by`）
- `source`：`{kind, location, quote}`，其中 `kind` 为 `owner` / `intent` / `document` / `observation`。`document` 的 `location` 必须是项目内相对路径，不得指向 `.pyramid/`、`docs/tasks/` 或 `.git/` 下的生成物；`intent` 的 `location` 只能是 `statement`、`constraints` 或 `non_goals`。来源若写明适用于以后，直接将该句收入 `source.quote` 供负责人预览核对。
- `decision`：`{maker, basis}`，仅记录提案者转述，绝不构成批准
- `scope`：`{level, components, paths}`，`level` 为 `intent` / `component` / `project`（`component` 至少提供一个 `components` 或 `paths`；`scope` 不含 `grant` 字段）
- `authority`：`"observed"` / `"established"` / `"mandatory"`（`mandatory` 必填 `obligation`，说明何种证据可证明遵守）
- 可选字段：`counterexamples`、`conflicts_with`、`policy`、`replaced_by`

提案含任何未知字段（如 `approved_by`、`authorization`、`status`、`exception` 或 `scope.grant`）时，预览与应用阶段均直接拒绝整份计划（退出码 `2`）。

## 命令接口与可运行流程

`create` 与 `reset` 不接受规则批准参数，因此从不提升效力。若首份计划需要直接生效强制规则，请使用 `new-intent --preview` 后接绑定双哈希的 `new-intent --apply`。批准新意图（`--approved-new-intent-sha256`）**不等于**批准规则；未传 `--approved-rules-sha256` 时，规则按 `without_approval` 规则处理。

将下列 `/path/to/...`、`OWNER`、`REF`、`INTENT_HASH`、`INITIAL_RULES_HASH`、`REPLAN_RULES_HASH` 替换为具体本地值。使用 `replan` 修订或撤销规则时，务必提供**包含本次修订提案的新计划文件**与**本次 `replan --preview` 返回的新 `rules_sha256`**（不要沿用首次建计划的文件或旧预览哈希）：

```bash
# 1. 预览含初始 rule_proposals 的计划（有无现行计划均可用）
python3 plugins/pyramid-task/scripts/pyramid.py new-intent \
  --project /path/to/project --plan /path/to/initial-plan.json \
  --actor coordinator --reason "Adopt project rule" --preview --json

# 2. 凭负责人明确批准并绑定两份预览哈希后应用
python3 plugins/pyramid-task/scripts/pyramid.py new-intent \
  --project /path/to/project --plan /path/to/initial-plan.json \
  --actor coordinator --reason "Adopt project rule" --apply \
  --approved-by OWNER --approval-reference REF \
  --approved-new-intent-sha256 INTENT_HASH \
  --approved-rules-sha256 INITIAL_RULES_HASH --json

# 3. 使用修订后的提案文件预览 replan（有效修订退出码 0，输出本次新 rules_sha256）
python3 plugins/pyramid-task/scripts/pyramid.py replan \
  --project /path/to/project --plan /path/to/replan-revision.json \
  --actor coordinator --reason "Revise rule" --preview --json

# 4. 凭负责人批准并绑定本次 replan 预览的 REPLAN_RULES_HASH 应用修订
python3 plugins/pyramid-task/scripts/pyramid.py replan \
  --project /path/to/project --plan /path/to/replan-revision.json \
  --actor coordinator --reason "Revise rule" --apply \
  --approved-by OWNER --approval-reference REF \
  --approved-rules-sha256 REPLAN_RULES_HASH --json

# 5. 只读查询已提交规则（默认当前修订，--full 附带历史修订列表）
python3 plugins/pyramid-task/scripts/pyramid.py inspect \
  --project /path/to/project --rules --json
python3 plugins/pyramid-task/scripts/pyramid.py inspect \
  --project /path/to/project --rules --full --json
```

### 预览 `rules` 对象与 `without_approval` 三种取值

`replan --preview` 仅在合并后的计划包含非空 `rule_proposals` 时返回 `rules` 对象（含 `changes`、`unchanged`、`approval_required`、`rules_sha256`，不含 `carried`）。`new-intent --preview` 在候选计划包含非空 `rule_proposals` 或项目已有需沿用的跨意图规则时返回 `rules` 对象（含 `changes`、`unchanged`、`carried`、`approval_required`、`rules_sha256`，其中 `carried` 允许为空数组 `[]`）。`rules.changes[]` 中每项含 `id`、`action`、`from_revision`、`to_revision`、`current`、`record`（含 `source.verified`）、`needs_approval` 与 `without_approval`。

`rules.changes[].without_approval` 仅有**三种**公开 JSON 形态：

| `without_approval` 取值 | 不带 `--approved-rules-sha256` 直接应用时的行为 |
| --- | --- |
| `null` | 整次提交被拒绝（`rules.approval_required: true`）。有效 `--preview` 仍退出 `0` 并返回 `rules_sha256` 供负责人审阅；未批准直接 `--apply` 退出 `2` 且不修改文件 |
| `{"unchanged": "<原因码>"}` | 保持当前修订不变（例如 `same-proposal`、`same-source` 或 `earlier-source`）；附带匹配批准时记录新修订 |
| `{"authority": ..., "scope": ..., "unresolved": [...]}` | 按降级后的 `authority` 与 `scope` 记录，并附上待确认问题 |

无任何待批准变更的直接幂等提案单列于 `rules.unchanged[]`（含 `id`、`revision`、`reason`），请勿与 `changes[].without_approval: {"unchanged": ...}` 混同。没有任何项 `needs_approval: true` 时，`rules_sha256` 为 `null`。

**一次批准的覆盖范围**：传入 `--approved-rules-sha256` 会一并批准预览中**所有** `needs_approval: true` 的条目——包括 `without_approval` 为 `{"unchanged": "..."}` 的条目，即使顶层 `rules.approval_required` 为 `false`。请务必把每一条 `needs_approval: true` 的 `current` 与 `record` 都给负责人核对；负责人不同意的条目，应先从计划里去掉再重新预览。

## 变更顺序、冲突保留、替换与撤销规则

运行时按固定顺序检查每条提案：

1. **幂等重复（`same-proposal`）**：与任一已存修订的提案完全相同时保持不变（先于过期检查且不重读来源，旧提案留在计划中重复提交不会产生多余修订；若最新修订仍有未获批准的 `requested` 升级请求，预览会将其列入 `changes[]` 且 `without_approval` 为 `{"unchanged": "same-proposal"}`，附带匹配批准即可提升为新修订）。
2. **同来源或历史来源（`same-source`、`earlier-source`）**：同一 ID 引用现行活跃修订的同一来源位置（`same-source`，即使文件别处改动也算同来源）或更早修订的来源位置（`earlier-source`）且未经批准时，保持当前修订不变（重读旧文件不会回滚或复活规则；`base_revision` 过期时直接归入不变；字段有变动时预览返回 `needs_approval: true` 与 `without_approval: {"unchanged": "same-source" | "earlier-source"}`，除非命中已指定政策文件的具名段落重述）。
3. **跨 ID 重复（`duplicate-of:RULE-...`）**：新建规则（无现行修订）时，若其他活跃规则已引用同一 `(kind, location, quote, policy)` 来源位置，则不新建重复规则。
4. **基线修订过期（`base_revision` 不符）**：预览与应用均拒绝（退出码 `2`）。
5. **现行为 `observed` / 已撤销**：现行为 `observed` 时无需负责人批准即可修订或撤销；对已撤销规则再次提出撤销归入 `rules.unchanged[]`（`already-retired`）。
6. **现行为 `established` 或 `mandatory`**：任何修订、撤销、缩小范围或降低效力均须负责人批准；唯一例外是该规则原本由政策文件授权，同一文件的新摘要已获指定，文中按具名段落给出新陈述、义务与例外，且效力与范围均不变。

其他约束：

- **省略不等于删除**：后续计划不再写某条提案，绝不删除或撤销既有规则。
- **替换方式**：可通过批准后的 `revise`（旧来源保留在旧修订），或新建规则并把旧规则 `retire` 且填写 `replaced_by`。
- **冲突保留（`conflicts_with`）**：两条规则与两处来源均完整保留；效力高者优先（`controlling`），效力相同时列为未决（`controlling: null` 并附 `question`），声明冲突绝不削弱任何已有规则。撤销会照抄原规则的 `conflicts_with` 而不重新校验（冲突对象可能早已撤销或未随迁）。
- **无豁免入口**：规则例外与豁免不在本契约范围内。

## 两类拒绝边界与非致命降级

所有拒绝均退出码 `2`、输出 `{"ok": false, "error": "..."}`，且项目文件逐字节不变；需明确区分以下两类触发阶段：

### 1. 在 `--preview` 与 `--apply` 均立即拒绝（退出码 `2`）

| 拒绝情形 | 错误文本包含 |
| --- | --- |
| 提案格式错误、未知字段、同一提交内重复 ID，或 `"policy": true` 且 `authority: "observed"` | `rule_proposals[`（`policy needs established or mandatory`） |
| 依据的 `base_revision` 已过期（且未命中幂等规则） | `is based on revision` |
| `conflicts_with` 或 `replaced_by` 指向不存在或已撤销的规则 | `names unknown rule` / `names retired rule` |

### 2. 有效 `--preview` 退出 `0`（返回 `approval_required: true`、`without_approval: null` 与本次 `rules_sha256`），仅在 `--apply` 时拒绝（退出码 `2`）

| `--apply` 阶段拒绝情形 | 错误文本包含 |
| --- | --- |
| 未经批准修改、缩小、降级或撤销 `established` / `mandatory` | `needs the owner's approval`（同时写出现行来源与提案来源） |
| 批准参数不齐 | `requires --approved-by, --approval-reference and --approved-rules-sha256` |
| 批准哈希与当前预览不符（含沿用旧哈希），或没有待批准的变更 | `Approved rules hash does not match` |
| 批准人与 `--actor` 相同 | `cannot approve` |
| 批准引用指向 `.pyramid/`、`docs/tasks/` 或计划节点 | `approval reference` |
| 待写入的规则记录无法通过落盘前自检（如 `--actor` 为空） | `Rules cannot be recorded` |
| `reset`、`new-intent`、`restore` 读取规则后、归档前另一进程修改了规则 | `Project rules changed during this command` |
| `restore` 时项目现行链与归档链对同一 ID 出现历史分叉 | `has one history in this project and another in the archive` |

**不拒绝、仅降级并记录问题的情形**：来源文件或原文找不到（`source-unverified`）、效力未获批准（`authority-not-approved`）、范围未获批准（`scope-not-approved`）。这样规划模型写错引文时只降级为 `observed` 并留下待确认问题，不会作废整份计划。

## 生命周期边界、旧 V3 兼容与运行时界限

| 命令 | 读取规则 | 写入规则 |
| --- | --- | --- |
| `create`、`replan` | 是 | 有提案时 |
| `new-intent`、`reset` | 是 | 有提案时，并带入曾超出单个意图的规则完整修订链 |
| `restore` | 是（以当前项目已核实规则为准） | 合并现行与归档修订链（不产生新修订、不重读来源文件） |
| `inspect --rules [--full]` | 是 | 否（负责人授权记录中的引用字段名为 `approval_reference`） |
| `take`、`update`、`audit`、`close`、`reopen`、`archive`、`assess`、`impact`、`expand`、`amend`、`compile`、`storage` | 否（原样保留） | 否 |

- **跨 `reset`、`new-intent`、`restore` 的规则保留边界**：
  - `reset` 与 `new-intent` 在同一项目内原样带入凡是曾经超出单个意图的规则完整修订链；仅限本意图的规则留在该意图的归档里，不跨意图生效。
  - `restore` 以当前项目已核实的规则为准，完整保留撤销、替代和已授权缩小范围的修订链，防止因仅筛选部分修订而从旧归档中复活已撤销规则，同时保持原归档与历史编年史不受破坏。
  - 若无法安全保留规则（例如项目与归档出现分叉历史），命令明确报错且不执行部分写入；无规则的旧 V3 项目保持原行为。
- 任务结果或审计结果中的同名字段不会被读取。路由出的规划模型默认看不到现行规则；需要修订时，由协调器将 `inspect --rules` 的相关条目显式写入规划请求。将规则带入任务数据包以及在审计、关闭阶段强制检查属于后续独立阶段。
- **没有规则的旧 V3 项目**：不出现 `rules` 字段、警告、事件载荷变化或 `new_intent_sha256` 漂移；命令输出与规范文件与 `571ac70` 保持一致。`5.3.0` 可读写带规则项目且不改规则记录，但不核对 `rule_proposals`（后续由 `inspect --rules` 记入 `unrecorded`），且其自身执行 `new-intent`、`reset`、`restore` 时不会带入规则。
- **运行时界限**：运行时核对原文位置、文件摘要是否一致以及批准是否绑定同一份预览，但无法认证说话人身份，也无法裁决自然语言语义。特别是政策文件中**未写出规则 ID 的限定语**（例如另起一段写“以上规则暂不执行”），运行时无法识别，须由负责人在指定文件前人工把关；执行命令者须为 `--approval-reference` 的真实性负责。

## 当前验证状态

- **文档命令临时目录核对（隔离环境 `env -i`，`PYRAMID_USAGE=off`，`PYTHONDONTWRITEBYTECODE=1`，Python 3.12.13）**：
  - 实测 `new-intent --preview`/`--apply`、`replan --preview`/`--apply`（含 `replan` 不带 `carried` 与 `new-intent` 返回 `carried`）、`inspect --rules`/`--full`、未批准 `replan --apply` 退出 `2`（`needs the owner's approval`）且 `.pyramid/state.json` 不变、`same-source` 返回 `without_approval: {"unchanged": "same-source"}` 以及过期 `base_revision` 在 `--preview` 退出 `2`。
  - 实测政策文件与 `intent` 引文判定：`"policy": true` 且 `authority: "observed"` 退出 `2`（`policy needs established or mandatory`）；`established` 政策指定将匹配义务的规则封顶在 `established`（即使标题中提到该 ID 也不受影响）；`mandatory` 指定下逐字匹配具名政策条目（`证据` 标签 + 精确 `exception` + 路径在指定范围内）未批准即为 `mandatory`（`needs_approval: false`）；截断片段、围栏代码块、未知标签（`status: rejected`）、引用块中非规范提及（`> Note: RULE-MENTION was never agreed.`）、漏填例外与超范围路径均保持 `observed`；逐字照抄 `intent` 约束且无 `counterexamples` 为 `established`，改写或自加例外则降为 `observed`。
- **尚待完成的独立验证**：完整来源到效力矩阵、政策文件修改后失效、`earlier-source` 与冲突保留、`reset`/`new-intent`/`restore` 规则保留、无规则旧 V3 双版本字节对照及全量 `make check` 仍待独立验证完成后更新。
