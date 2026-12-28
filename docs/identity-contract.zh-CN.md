# 项目与工作树身份判定契约

[English](identity-contract.md) · [系统架构](architecture.md) · [运行时导航](runtime-navigation.md)

本契约定义一套统一的本地只读身份模型，供**项目规则强制**（`#41`、`#44`）与**个人未完成工作清单**（`#50`、`#61`–`#63`）两类消费者共用，支持两条特性独立交付。契约不新增顶层 CLI 命令、不引入常驻服务或共享可变存储，也不新增规范事件类型。

项目目录本身始终是策略版本与任务归属的唯一权威来源；个人清单只充当定位器与历史观测记录。

## CLI 入口与退出码

所有身份观测与判定均作为 `inspect` 的只读选项提供。

### 可运行命令示例

将 `/path/to/...` 与 `GUARD_TOKEN` 替换为本地实际路径及先前获取的 `guard` 值：

```bash
# 观测当前项目与工作树身份
python3 plugins/pyramid-task/scripts/pyramid.py inspect \
  --project /path/to/project --identity

# 将已保存的旧观测与目标位置比对（可按需重复传 --candidate）
python3 plugins/pyramid-task/scripts/pyramid.py inspect \
  --project /path/to/project --identity \
  --prior /path/to/prior-observation.json \
  --candidate /path/to/other-checkout

# 校验项目是否仍与先前取得的身份 guard 一致
python3 plugins/pyramid-task/scripts/pyramid.py inspect \
  --project /path/to/project --identity \
  --expected-identity GUARD_TOKEN
```

### 语法与退出码

| 语法形式 | 输出 Schema | 退出码 |
| --- | --- | --- |
| `inspect --project ROOT --identity` | `pyramid-identity-observation-v1` | `0`（根缺失、无权读取或项目损坏均记录在 `status`，绝不创建目录或锁文件） |
| `inspect --project ROOT --identity --prior FILE [--candidate ROOT]...` | `pyramid-identity-decision-v1` | `0`（`continuous`、`separate`、`uncertain` 三种 `relation` 均退出 `0`） |
| `inspect --project ROOT --identity --expected-identity GUARD` | `pyramid-identity-observation-v1` | 一致且已核实时退出 `0`；已变化或无法确认时退出 `2` |

其他退出码 `2` 的拒绝条件：
- 传入 `--prior`、`--candidate` 或 `--expected-identity` 但未同时传入 `--identity`；
- `--prior` 文件缺失、损坏、被改过，或不是已核实的活动项目观测；
- 仅传入 `--candidate` 而未传入 `--prior`；
- 同时传入 `--prior` 与 `--expected-identity`；
- `--candidate` 数量超过 32 个。

`--prior` 直接接收之前保存的观测 JSON 原文。比对会自动重新读取 `--prior` 内记录的旧路径，无需再重复写进 `--candidate`。读取范围限定在明确给出的三类位置（`--project`、`--candidate`、旧路径）及其 Git 管理目录内；为定位 `.git` 与判断卷是否在线，还会查询上级目录的设备号以及其中是否存在 `.git`，但不列出上级目录内容，也不打开相邻项目（调用 `git rev-parse` 时 Git 自身仍会读取其全局配置）。

## 五层身份模型

| 层级 | 识别依据 | 说明 |
| --- | --- | --- |
| `repository` | Git common dir（`--git-common-dir`）的 `device:inode` | 无 Git 时为 `null` |
| `checkout` | 工作树顶层与 Git 管理目录的 `device:inode`，加 Git 双向工作树登记 | `kind` 取值：`main`、`linked`、`separate`（`.git` 是文件或链接）、`directory`（无 Git）。若存在 Git 但无法读取则为 `null` |
| `project` | 根目录与 `.pyramid` 的 `device:inode`，加文件系统锚点与历史起点 | `identities.project` 包含 `id`、`metadata` 与 `anchors`（每项为 `{file: "lock"\|"ledger", native, changed_ns}`，其中 `changed_ns` 为字符串形式的 `st_ctime_ns`） |
| `intent` | `project`、`plan_id` 以及首个事件 `genesis`（`id` 与 `sha256`） | `identities.intent` 包含 `id`、`plan_id` 与 `genesis`（`{id, sha256}` 或 `null`）。即使 `plan_id` 相同，只要首个事件不同就属于不同目标 |
| `task` | `intent.id` 与 `node_id`（`claim` 单独比较） | `identities.tasks` 为 `{id, node_id, claim}` 数组，只列当前进行中、已暂停或有负责人的节点。`task.id` 由 `intent.id` 与 `node_id` 派生（换人不会改变 `task.id`），`claim` 是单独比较的占用摘要 |

观测中的 `id` 只是本次观测的标签：相同 `id` 不能代替判定，设备号变化时 `id` 也会变化。

## 观测字段与判定字段

### 观测结构（`pyramid-identity-observation-v1`）

- **封装与权威**：`schema`、`authority`（固定为 `"reference_only"`）、`guard`（当 `status != "verified"` 或 `role == "snapshot"` 时为 `null`）以及 `digest`（覆盖包括 `observed_at` 在内的其余观测字段的无密钥 SHA-256 摘要，用于发现文件损坏或未重算摘要时的顺手改动；防不了有意伪造，也不用作身份或修订标识，判断项目是否变化仍使用 `guard`）。
- **个人本机观测**：`observed_at`、`path`、`root`（根的 `device:inode` 或 `null`）、`role`（`live` 或 `snapshot`；仅识别 `.pyramid/archives/<id>` 与 `.pyramid/local-v1/staging/<job>/<x>` 两类快照位置，且 `snapshot` 时 `reasons` 必含 `"snapshot"`）。
- **状态 `status`**：`verified`、`no-project`（含 `.pyramid` 下仅有一个 `lock` 文件的目录）、`unverified`、`absent`、`unreachable`（根或 `.pyramid` 中任一处不可读时均报 `unreachable` + `unreadable`，不报不存在）。
- **观测原因 `reasons`**（`history-missing` 只出现在观测里，不出现在判定里）：`root-missing`、`unreadable`、`project-missing`、`metadata-redirected`、`project-invalid`、`storage-pending`、`changed-while-reading`、`history-missing`、`git-unreadable`、`worktree-unregistered`、`snapshot`。
- **五层身份 `identities`**：`repository`、`checkout`、`project`、`intent`、`tasks`（当 `status != "verified"` 时，`project`、`intent` 为 `null`，`tasks` 为 `[]`）。
- **项目修订 `revision`**：`context_id`、`plan_revision`、`graph_version`、`lifecycle`、`event`（`{id, sha256, type, at}` 或 `null`）、`head_sha256`、`ledger`（`{origin, chain_sha256, entries}` 或 `null`）。仅当 `status == "verified"` 时非空；`head_sha256` 与本地资源登记表采用同一摘要算法。

`identity-observation.schema.json` 与 `identity-decision.schema.json` 仅对固定格式字段（摘要、`device:inode`、`changed_ns`、事件编号、`context_id`）使用严格字符串末尾锚点（`(?![\s\S])`）以与运行时一致地拒绝末尾换行；路径、时间戳、`plan_id`、`node_id` 等文本字段在 Schema 中仍只要求非空，未重算摘要的改动由 `digest` 校验发现。

项目规则只能绑定 `identities.project` 与 `revision`；`observed_at`、`path` 与 `digest` 等字段属于每名用户本机的观测数据，不是项目规则版本。

### 判定结构（`pyramid-identity-decision-v1`）

- **封装与端点**：`schema`、`authority`（`"reference_only"`）、`decided_at`、`prior`（`{path, observed_at, guard}`）与 `target`（`{path, status, guard}`）。
- **`relation` 与 `reasons`**：`continuous`、`separate` 或 `uncertain`，取 `repository`、`checkout`、`project` 三层中最弱的一层（强弱顺序：`continuous` > `uncertain` > `separate`）。当 `relation == "continuous"` 时，顶层 `reasons` 为 `[]` 且 `successor` 为非空路径。`intent` 与 `tasks` 不影响项目整体连续性，单独汇报。
- **`levels`**：`repository`、`checkout`、`project`、`intent` 四层各自的 `{relation, reasons}`（`repository` 与 `checkout` 在不可比较时为 `null`）。
- **`tasks`**：`{node_id, relation, claim}` 数组，对应旧观测中的每个任务（`claim` 为 `unchanged`、`changed`、`absent`，不连续时为 `null`）。
- **`last_known`**：`{path, status}`（或 `null`），记录旧路径现状（`verified`、`replaced`、`uncertain`、`absent`、`unreachable`）。
- **`successor`**：唯一核实为连续的位置；无唯一继任者时为 `null`。
- **`review`**：需要人工核对的候选路径列表（不含已经不存在的位置）。
- **`candidates`**：其余已检查位置，每项仅包含 `{path, relation, reasons}`，绝不泄露对方项目的计划内容。
- **`invalidated`**：连续时列出需要重读的维度（`location`、`device`、`repository`、`intent`、`claims`、`revision`，不含 `"all"`）；不连续时固定为 `["all"]`。
- **判定特有原因码**：`repository-changed`、`repository-missing`、`checkout-changed`、`root-changed`、`metadata-changed`、`anchor-changed`、`anchor-missing`、`device-changed`、`history-unrelated`、`history-forked`、`history-behind`、`history-unconfirmed`、`intent-changed`、`original-verified`、`successor-ambiguous`。

## 核心判定规则

1. **`continuous`** 要求本次读取的原生文件系统身份与 Git 双向登记（适用时）与旧观测一致，**至少一个**锚点（`lock` 或首条 `ledger` 文件）未变化，且项目历史包含旧观测的最后一个事件与历史链。仅要求至少一个锚点一致，可避免冷存储恢复换掉 `history` 或 `lock` 被 `chmod` 时产生误报。
2. **`separate`** 必须具备正面证据：历史起点无关（`history-unrelated`）、历史分叉（`history-forked`）、同仓内登记为另一工作树（`checkout-changed`）、目标处没有项目（`project-missing`）、目标是归档/暂存快照（`snapshot`），或原项目实例已在别处核实（`original-verified`）。
3. **其余情况一律判为 `uncertain`**，并把现存待复核候选列入 `review`。
4. **单活实例原则**：同一项目实例只能存在于一处。一旦某处核实为原项目，其余副本均判为 `separate` 且附带 `original-verified`。
5. **仅标识符相同不算连续**：相同的 `plan_id`、`context_id`、交接内容或 Git 分支名均不构成连续性依据。
6. **防 inode 复用**：`inode` 相同只是必要条件；当没有任何一个锚点的 `changed_ns` 还能对上时判为 `uncertain`（`anchor-changed`），用于识别 ext4/Linux 下的 inode 复用。
7. **设备号重编**：仅在路径与 `inode` 不变、且至少一个锚点未变时接受设备号变化，并在 `invalidated` 中标出 `device`。
8. **卷离线与路径缺失区分**：旧路径缺失且其最近存在的上级目录位于另一设备上时，`last_known.status` 报 `unreachable` 而非 `absent`。权限不足或卷离线绝不等于项目已丢失。

## 身份判定表

下表汇总 27 个 CLI 场景与 7 个纯规则边界用例的期望判定。`levels` 按 `repository / checkout / project / intent` 顺序排列。

### 移动、路径复用与 Git 工作树场景

| 用例编号 | 场景说明 | 总体 `relation` | 分层 `levels`（`repo/checkout/project/intent`） | 关键 `reasons` 与输出 |
| --- | --- | --- | --- | --- |
| `linked-move` | 链接工作树 `A` 建项目并暂停 `RESEARCH-101`，存 `prior`，执行 `git worktree move A C`，检查 `C` | `continuous` | `continuous / continuous / continuous / continuous` | `tasks.RESEARCH-101: continuous`，`last_known: absent`，`successor: C`，`invalidated: ["location"]`，`review: []` |
| `old-path-reused` | 接 `linked-move`，在原路径 `A` 新建链接工作树并用同一份计划建新项目，检查 `A`（带 `--candidate C`） | `separate` | `continuous / separate / separate / separate` | `history-unrelated`，`tasks.RESEARCH-101: separate`，`last_known: replaced`，`successor: C`；`A` 不继承原策略，`C` 保持全部原身份与修订 |
| `old-path-empty-checkout` | 接 `linked-move`，在 `A` 新建链接工作树但不建项目，检查 `A` | `separate` | `continuous / separate / separate / separate` | `project-missing`，`last_known: absent`，`successor: null` |
| `aba-b-present` | 无 Git：`P` 建项目 `A` 存 `prior`，`mv P Q`，在 `P` 用同计划建 `B`，检查 `P` | `separate` | `null / separate / separate / separate` | `history-unrelated`，`successor: null` |
| `aba-a-returns` | 接上例：存 `priorB`，移走 `B`，`mv Q P`，用 `prior` 检查 `P` | `continuous` | *（适用层均 continuous）* | `invalidated: []`，`last_known: verified`（同一目标用 `priorB` 比对得到 `separate`） |
| `raw-move` | 不经 Git 直接用 `mv` 移动链接工作树 | `uncertain` | `continuous / uncertain / continuous / continuous` | `worktree-unregistered`（执行 `git worktree repair` 后恢复 `continuous`） |
| `main-moved` | 移动主仓而链接工作树留在原处，`.git` 指针失效 | `uncertain` | `uncertain / uncertain / continuous / continuous` | `git-unreadable`，`last_known: uncertain` |
| `second-worktree-tracked-metadata` | `.pyramid` 已提交至主仓 `A`，在同一提交上执行 `git worktree add C`，检查 `C` | `separate` | `continuous / separate / separate / separate` | `checkout-changed`、`original-verified`，`last_known: verified`，`successor: A` |
| `git-init-in-place` | 无 Git 项目存 `prior` 后在原根执行 `git init` | `continuous` | `null / null / continuous / continuous` | `invalidated: ["repository"]` |

### 独立克隆、逐字节副本、分叉与恢复场景

| 用例编号 | 场景说明 | 总体 `relation` | 分层 `levels`（`repo/checkout/project/intent`） | 关键 `reasons` 与输出 |
| --- | --- | --- | --- | --- |
| `clone-tracked` | `.pyramid` 已提交至主仓，同一提交独立 `git clone` 且主仓仍在 | `separate` | `separate / separate / separate / separate` | `original-verified`，`last_known: verified`，`successor: main` |
| `clone-original-gone` | 接 `clone-tracked`，删除主仓后检查 `clone` | `uncertain` | `uncertain / uncertain / uncertain / uncertain` | `last_known: absent`，`successor: null`，`review: ["clone"]` |
| `byte-copy` | 无 Git：将 `n` 逐字节复制为 `m`（任务状态与交接完全一致），`n` 仍在 | `separate` | *（separate）* | `original-verified`，`last_known: verified`，`successor: n` |
| `byte-copy-original-gone` | 接 `byte-copy`，删除 `n` 后检查 `m` | `uncertain` | *（uncertain）* | `last_known: absent`，`successor: null`，`review: ["m"]` |
| `divergent-copies` | 复制后两边各自领取不同任务，`prior` 取 `n` 分叉后的观测，删除 `n` 后检查 `m` | `separate` | *（separate）* | `history-forked`，`successor: null`（分叉副本保持可见且彼此隔离） |
| `linked-copy` | `cp -R` 链接工作树 `A` 至 `E`，两者 `.git` 指向同一管理目录 | `separate` | `continuous / separate / separate / separate` | `worktree-unregistered`、`original-verified` |
| `runtime-restore` | 建 `PLAN-001` 存 `p1`，`reset` 至 `PLAN-002` 存 `p2`，再用 Pyramid `restore` 恢复归档 | `continuous` | 对 `p2`：`null / continuous / continuous / separate`；对 `p1`：`null / continuous / continuous / continuous` | 对 `p2`：`invalidated: ["intent", "revision"]`（项目实例连续、活动目标切换） |
| `backup-restore` | 复制整目录作备份，删除原根后将备份还原到原路径或新路径 | `uncertain` | *（uncertain）* | `successor: null`（ext4 复用 inode 时原因可为 `anchor-changed`，APFS 上为 `root-changed`/`metadata-changed`；两种均须判 `uncertain`） |
| `rollback-in-place` | 备份旧 `.pyramid` 内容，推进任务存 `prior` 后在原 inode 上写回旧内容 | `uncertain` | *（uncertain）* | `history-behind` |
| `snapshot` | 将归档目录 `.pyramid/archives/<id>` 当作项目根检查 | `separate` | *（separate）* | `snapshot`，`observation.role: "snapshot"` |

### 元数据重定向、V3 兼容、访问异常与 Guard 场景

| 用例编号 | 场景说明 | 判定/结果 | 关键字段与行为 |
| --- | --- | --- | --- |
| `redirected-metadata` | 把 `P/.pyramid` 移到别处并在 `P` 建符号链接指回 | `uncertain` | `reasons: ["metadata-redirected"]`；观测 `status: "unverified"`、`revision: null`、`identities.project: null` |
| `redirected-alias` | `X/.pyramid` 符号链接指向未动的 `P/.pyramid`，检查 `X` | `separate` | `reasons: ["metadata-redirected", "original-verified"]`，`successor: P` |
| `legacy-no-ledger` | 缺少 `.pyramid/history` 的既有 V3 项目 | `continuous` | 观测 `status: "verified"`、`reasons: ["history-missing"]`、`revision.ledger: null`（按已提交事件核对接续） |
| `missing-root` | 目标根目录不存在 | 观测 `absent`（`root-missing`）；带 `--prior` 为 `uncertain`，`last_known: absent`，`successor: null`，`review: []` | 严格只读：不创建任何目录或锁文件 |
| `denied-root` | 上级目录缺少执行/遍历权限 | `uncertain` | `last_known: unreachable`，观测 `status: "unreachable"`、`reasons: ["unreadable"]`，`review: [target]` |
| `uncommitted-event` | 写入事件文件但未发布 `head.json` | 观测 `unverified` | `reasons: ["project-invalid"]`，`revision: null` |
| `stale-guard` | 获取 `guard` 后领取任务，再带 `--expected-identity GUARD` | 退出码 `2` | 仅修改普通源码文件时 `guard` 不变（退出码 `0`） |
| `inventory-lost` | 删除或损坏 `--prior` 文件 | 比对命令退出码 `2` | 不带 `--prior` 的观测输出除 `observed_at` 与 `digest` 外逐字段不变 |

### 纯规则边界用例（`pyramid_identity.decide`）

纯规则入口签名为 `decide(prior, target, others=(), last_known=None, *, decided_at)`，其中每个位置是一对 `(observation, evidence)`（`evidence` 仅用于比较、不写入观测：`{"device": 最近可达目录的设备号或 null, "chains": [历史链各步摘要], "events": [{"plan_id", "graph_version", "id", "sha256"}]}`）。其余纯函数入口包括 `seal(facts)`（重建观测并计算 `id`/`guard`/`digest`）、`check(value)` 与 `check_prior(value)`；只读 I/O 入口位于 `pyramid_identity_io`，包括 `observe(place, prior=None)`、`compare(prior, target, candidates=())` 与 `confirm(target, guard)`。

| 用例编号 | 输入条件 | 期望结果 |
| --- | --- | --- |
| `inode-reused-by-other-project` | 所有 `device:inode` 相同，但 `ledger.origin` 不同 | `separate`（`history-unrelated`） |
| `inode-reused-by-copy` | 所有 `device:inode` 相同且谱系延续，但两个锚点（`lock` 与首条 `ledger`）的 `changed_ns` / `ctime_ns` 都不同 | `uncertain`（`anchor-changed`） |
| `device-renumbered-in-place` | 同路径、`inode` 与锚点全同，仅 `device` 变化 | `continuous`（`invalidated` 含 `device`） |
| `device-changed-elsewhere` | 路径与 `device` 均变化，`inode` 与锚点相同 | `uncertain` |
| `volume-offline` | 旧路径缺失，且最近存在的上级目录位于另一 `device` | `last_known: "unreachable"`（不报 `absent`） |
| `mountpoint-empty` | 同路径处无项目，且根目录所在 `device` 与 `prior` 不同 | `uncertain`（`device-changed`），`last_known: "unreachable"` |
| `two-verified` | 两个不同位置同时满足连续条件 | 两者均为 `uncertain`（`successor-ambiguous`），`successor: null` |

## 可信项目边界与失效检测

- **可信范围**：仅信任 `ROOT/.pyramid` 真实目录中由 `head.json` 发布并通过既有 V3 完整性校验的记录。若 `.pyramid` 或其中的正式条目为符号链接，运行时拒绝跟随并报告 `metadata-redirected`。
- **已提交可见性**：读者只能看到经 `head.json` 发布的生命周期变更；写到一半的事件不算有效状态，报告 `project-invalid` 或 `changed-while-reading`。
- **未完成的模型切换**：只要 `.pyramid/model-runs/reselection.pending.json` 存在（包括已损坏），项目就是 `unverified`，原因为 `project-invalid`，最后一次读取仍有变化时为 `changed-while-reading`。新的 head 已发布时也一样。无论它是目标、候选还是旧观测记录的路径，查询都不恢复切换、不取项目锁，也不等待持锁者。先运行 `validate` 完成或撤销切换，再重新观测。`storage recover` 不处理这种情况。
- **失效检测**：`guard` 绑定路径、仓库、工作树、项目身份、首条历史记录锚点（`ledger`）与已提交的 `revision`，**不包含 `lock` 锚点**（因为拿项目锁时可能会新建 `lock`）。快照与未核实观测的 `guard` 为 `null`。只修改源码文件不会使其失效；任何已提交事件、历史记录、目录移动或工作树登记变化都会使其失效。
- **预览到写入核对**：调用方在预览时获取 `guard`，实际写入前必须在项目锁内通过 `pyramid_identity_io.confirm(project, guard)` 再次确认。
- **零越权变更**：身份判定绝不转移任务归属、绝不授予豁免、绝不从缓存匹配中选择控制策略，也不变更本地资源登记表（移动后 `#16` 登记表仍按原规则进入 `protected`）。

## 两个消费者边界

| 维度 | 项目规则（`#41`、`#44`） | 个人清单（`#50`、`#61`–`#63`） |
| --- | --- | --- |
| 输入 | 当前观测与 `guard` | 保存的旧观测与当前/候选位置 |
| 允许行为 | 绑定 `identities.project.id` 与 `revision`，写前锁内核对 `guard` | 在核实 `continuous` 时更新定位，将 `uncertain` 候选呈现给用户复核 |
| 禁止行为 | 读取个人清单或旧观测 | 根据缓存匹配转移任务归属、授予豁免或选择控制策略 |
| 清单缺失或损坏时 | 对规则强制零影响 | 重新观测即可；比对损坏的 `--prior` 文件时退出码 `2` |

受管工作树没有自己的 `.pyramid` 目录，其观测状态为 `no-project`，也没有独立项目规则。它受登记它的协调项目管控，协调项目根目录必须由调用方显式指定，不能从工作树反向推断。

## V3 兼容与非 Git 根目录

- 不改动 `head.json`、`state.json`、`project.json`、事件、历史编年史、`#16` 资源登记表或 `#46` 存储切换记录的任何字段与摘要算法。
- 缺少 `.pyramid/history` 的既有 V3 项目仍观测为 `status: "verified"`，附带 `reasons: ["history-missing"]` 与 `revision.ledger: null`，按已提交事件核对接续。
- 非 Git 根目录完整支持，其中 `identities.repository` 为 `null`，`identities.checkout.kind` 为 `"directory"`。

## 已知限制与当前验证状态

- **同路径整卷克隆**：保留原 `inode` 与 `ctime_ns` 的块级磁盘副本或快照挂载到完全相同路径时，无法与原件区分。
- **锚点元数据变动**：对 `.pyramid/lock` 执行 `chmod`、`chown` 或创建硬链接会改变 `ctime_ns`；若首条历史记录文件的 `ctime_ns` 同时变化，判定会退回 `uncertain`。
- **同账户伪造边界**：本契约防范误认与跨项目策略泄露，不防范同一操作系统账户下具备写权限者的刻意篡改。
- **归档移出后的接续缺口**：旧观测若取自目标归档之后、下一个目标开始之前，而该归档随后被移出本机，则无本地记录可证明接续，判为 `uncertain`（`history-unconfirmed`）。
- **设备号重编后的已删路径**：设备号重编后，原位置已删除的项目会报 `last_known.status: "unreachable"` 而非 `"absent"`，因为无法区分设备重编与卷离线。
- **检查点私有目录键现状（本契约范围外）**：现有私有工作检查点目录键仅包含路径、`plan_id` 与创建时间，在同路径放入逐字节副本时会命中同一目录，该问题留待检查点连续性专项（`#63`）处理。
- **当前验证状态**：
  - **本机独立全量验证（macOS arm64，Python 3.12.13，Git 2.56.1，`jsonschema` 4.26.0，`PYRAMID_USAGE=off`，`PYTHONDONTWRITEBYTECODE=1`）**：
    - `git diff --check`：退出码 `0`。
    - `python3 tools/validate_repository.py`：退出码 `0`（17 个技能、73 份 schema）。
    - `make check`：退出码 `0` — 插件套件 **460 通过、0 失败、5 跳过**（4 项可选本地 Lean 4、1 项一次性 Docker 网络测试）；维护者工具套件 **48 通过、0 失败、0 跳过**。
    - 纳入全量的定向套件：`test_identity.py` **33 通过、0 失败、0 跳过**（含 30 个真实 CLI 方法与 3 个 Schema/夹具覆盖/纯规则方法，覆盖共享夹具 `plugins/pyramid-task/tests/fixtures/identity/cases.json` 全部 27 个 CLI 场景与 7 个纯规则子测试，以及真实 `v3.0.0` 旧写入者续办、linked worktree 移动与旧路径替代项目规则隔离、只读字节与元数据保护、损坏/缺失 `--prior` 隔离及持锁 `confirm`；本机检出存在 `v3.0.0` 标签故该项实际执行并通过，缺少 `v3.0.0` 标签的浅检出会跳过该项）；`test_parallel.py` **19 通过、0 失败、0 跳过**（含 `pyramid_identity.py` 不依赖 `pyramid_core` 的纯模块边界检查）。
  - **Linux 容器补测（开发自测，仅 arm64 一次性容器，Python 3.12.16，`jsonschema` 4.26.0，overlay［底层 btrfs］与 tmpfs；不等于远端 CI）**：
    - 此前在无 Git 容器中跳过的 30 个 Git 案例：Git 2.55.0 为 **30 通过、0 失败、0 跳过**；Git 2.39.5 为 **29 通过、0 失败、1 跳过**（跳过 `x-relative-worktree`，该版本不支持 `git worktree add --relative-paths`）。
    - 全部 59 个案例：Git 2.55.0 为 **59 通过、0 失败、0 跳过**（788 项检查）；Git 2.39.5 为 **58 通过、0 失败、1 跳过**（780 项检查），overlay 与 tmpfs 结果一致。
    - 仓库套件：`test_identity.py` 在两版 Git、overlay 与 tmpfs 上均为 **33 通过、0 失败、0 跳过**（浅克隆无标签只用 Git 2.55.0 在 overlay 上实测，**32 通过、0 失败、1 跳过**，按预期跳过需 `v3.0.0` 标签的旧写入者用例）。以下定向检查两版 Git 各跑一遍，只在 overlay 上：`test_parallel.py` **19 通过、0 失败、0 跳过**；`test_git_worktree_host.py` **8 通过、0 失败、0 跳过**；45 项纯规则检查通过；`tools/validate_repository.py` 退出码 `0`（17 个技能、73 份 schema）。
    - 容器内补充全量单测：tmpfs（Git 2.39.5）插件套件 **459 通过、0 失败、6 跳过**、工具套件 **48 通过、0 失败、0 跳过**（退出码 `0`；跳过 4 项 Lean 4、1 项 Docker、1 项 `ast-grep`）；overlay/btrfs（Git 2.55.0）插件套件 **458 通过、1 失败、6 跳过**、工具套件 **48 通过、0 失败、0 跳过**（退出码 `1`）。唯一失败项 `test_task_scratch.py::test_handoff` 属 5.3.0 既有的 btrfs 目录句柄列举行为问题，与本身份契约无关（在 5.3.0 发布版同环境下同样复现、tmpfs 上通过，`pyramid_identity_io.py` 每次按路径重开目录不受影响）。
  - **跨 Python 版本本机开发自测（macOS arm64，未并入上述 Python 3.12.13 独立计数）**：在 Python 3.10.19、3.13.11、3.14.2 三个版本上分别运行通过 `test_identity.py`（**33 通过、0 失败、0 跳过**）与 `test_parallel.py`（**19 通过、0 失败、0 跳过**）；在 Python 3.10.19、3.12.13、3.13.11、3.14.2 四个版本上分别通过 59 个真实 CLI 案例（794 项检查，0 失败、0 跳过）与 45 项纯规则检查；另单列通过 26 项规则变异检查与 23,205 次 JSON 破坏模糊测试。
  - **未验证环境与范围**：**远端 CI 尚未运行或核实**（且默认不含 `v3.0.0` 标签的浅检出会跳过跨版本旧写入者用例）；Linux x86-64 与 Linux 下的 Python 3.10 / 3.13；实机 ext4 inode 复用（仅由纯规则夹具覆盖）；真实跨卷移动、离线磁盘与设备号重编（仅由纯规则夹具覆盖）；第三方备份工具恢复、NFS、Windows、模型对 `inspect` 身份查询的自动选择，以及 `#44`/`#50` 消费方本体（尚未实现，仅验证了其依赖的 `observe`、`compare`、`confirm` 边界）。
