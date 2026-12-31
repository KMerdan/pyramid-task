# 一致只读观测快照与有限事件读取

[English](observation-snapshot.md) · [系统架构](architecture.md) · [运行时导航](runtime-navigation.md)

`inspect --snapshot` 为独立只读消费方（如外部监控器）提供单一、版本化、白名单过滤的一致 JSON 观测快照（`pyramid-snapshot-v1`）。代理日常工作仍应继续使用更窄的 `inspect` 查询（`--status`、`--continuation`、`--parallel-ready`、`--audit-readiness`）；既有分项 CLI 查询全部保留。

快照读取绝不写入项目数据、不持有持久租约、不启动 worker、不执行覆盖率命令，也不授予任何批准。

若规则发布、模型变更或存储切换尚未完成，快照返回 `retry`。恢复由其他命令处理，即使项目没有锁文件，快照也不会创建锁。若项目元数据或事件文件通过符号链接重定向，快照在载入项目前返回 `unsupported`。

## CLI 语法与可运行示例

### 可运行命令示例

将 `/path/to/project` 与 `CURSOR_TOKEN` 替换为本地项目根目录与上一次返回的游标：

```bash
# 初次读取一致快照（游标位于事件链末尾，events 为 []）
python3 plugins/pyramid-task/scripts/pyramid.py inspect \
  --project /path/to/project --snapshot --json

# 从上次游标按序增量读取后续事件（每次 1..50 条，默认 20 条）
python3 plugins/pyramid-task/scripts/pyramid.py inspect \
  --project /path/to/project --snapshot \
  --after CURSOR_TOKEN --event-limit 20 --json

# 指定并行前沿代理上限的快照读取
python3 plugins/pyramid-task/scripts/pyramid.py inspect \
  --project /path/to/project --snapshot --max-agents 4 --json
```

### 语法与边界上限

- `inspect --project ROOT --snapshot [--after CURSOR [--event-limit N]] [--max-agents N] --json`
- `--event-limit`：整数 `1`–`50`（默认 `20`），必须配合 `--after` 使用；单独传入 `--event-limit` 会返回 `state: "unsupported"`、`reason: "options"`（退出码 `2`）。
- **列表、分页与负载上限（非 O(1) 校验开销）**：各类摘要列表（`ready`、`working`、`paused`、`blocked`、`gates`、`groups`、`serial`、`continuation.nodes`、`evidence.proofs`）最多返回 **16** 项，超出数量（或源不可用时的 `null`）记录在 `omitted`。`events` 最多返回 **50** 条，由 `has_more` 指示是否还有未读事件（`omitted` 与 `has_more` 语义分离，互不替代）。完整 UTF-8 响应上限为 **65,536 字节**；超限时返回 `state: "unsupported"`、`reason: "size"`（退出码 `2`），不返回部分事件或可续读游标。需要说明：虽然输出字节和事件页均有上限，底层仍须按原生 V3 契约校验规范文件与完整事件链，因此读取成本随历史长度增长，而非恒定常量开销。

## `state`、退出码与消费方回退规则

| `state` | 退出码 | `reason` | 消费方处理方式 |
| --- | --- | --- | --- |
| `ok` | `0` | *（无）* | 整份消费；全部字段均来自同一个经校验的 `context` |
| `partial` | `0` | *（无）* | 使用已返回字段并检查 `omitted` 与 `capabilities`。被省略或不支持的字段表示**未知**，绝不可当作空、`off` 或已通过 |
| `retry` | `2` | `changed` \| `unavailable` | 丢弃本次结果。`changed` 表示读取期间源发生变化，可有限重试；`unavailable` 也可能是根目录缺失或不可读，再次重试前应核实可达性 |
| `stale` | `2` | `cursor` | 游标不再匹配当前项目、计划修订或事件链（如重规划、重置、恢复、跨项目或游标被改）。核对绑定后去掉 `--after` 重新全量读取 |
| `unsupported` | `2` | `options` \| `contract` \| `size` | 修正参数（`options`）、处理格式/大小限制（`contract` / `size`），或**仅在核对同一项目绑定后**回退到受支持的既有单点只读查询 |

失败响应（退出码 `2`）只包含元数据（`schema`、`state`、`observed_at`、`capabilities`、`reason`），不含任何项目数据。上述结构化失败信号指进入快照协议后的响应；CLI 语法错误仍沿用原有 `argparse` 行为。消费方绝不得拼接不同上下文的字段，也不得把旧快照标示为当前状态。

适用于已有 V3 项目；若 `plan_id` 含空格等自由文本或超过 128 字符、节点标识超过 128 字符或平台缺少 `fcntl`，快照会返回 `state: "unsupported"`、`reason: "contract"`（退出码 `2`）。当 `capabilities.events` 为 `false` 时 `cursor` 为 `null`；任何被遗漏或不可用的字段均不代表空值。

### 能力协商与 Monitor `#11` 回退契约

`capabilities` 以布尔值声明 `{snapshot, events, proofs, line_coverage, activity}` 的协议支持情况：

- **覆盖率投影（`evidence.line_coverage`）**：将原生 `status.line_coverage` 按白名单映射到快照的 `evidence.line_coverage`，分开保留 `applicability`、`scope`、`minimum`、`repository_blocked`、`current` 与 `historical`。已提交的缺测量失败审计（`writer: "pyramid-coverage-v1"`、`verdict: "fail"`、`evidence_ref: null`）会被正常接收，而缺少有效引用的显式 `pass` 会被拒绝。在未接入覆盖率验证器的独立基线中（`capabilities.line_coverage: false`），已批准硬门槛或仓库策略不符仍保持可见（`applicability: "required"`、不符时 `repository_blocked: true`、`current.valid: null`、`current.reason: "unsupported"`、`historical` 为空）。消费方**绝不得**把不支持的硬门槛降级为隐式 `"off"`，也不得凭版本号或缺失字段推断 `"passed"`。
- `activity` 汇总当前计划的模型活动。`capabilities.activity` 为 `false` 时，`activity.status` 为 `unsupported`，整份快照仍可能返回 `state: "ok"`。请将尝试次数显示为未知并跳过明细查询。已支持此功能但无法读取活动库时，`activity.status` 为 `unavailable`。这两种情况下 `attempt_count` 均为 `null`。
- **回退边界**：当 `--snapshot` 不可用或返回 `unsupported` 时，消费方仅允许针对**同一已核实绑定**回退到 `5.3.0` 的既有只读查询（`inspect --status`、`--continuation`、`--parallel-ready`），并维持对硬门槛与未核实状态的保守展示。

## 一致性字段、`revisions` 与白名单脱敏

- **同上下文数据**：包含 `context`（`id`、`plan_id`、`plan_revision`、`graph_version`）、`status`、`readiness`（`closure_ready`、`closure_blockers`、`focus`）、`frontier`、`continuation`（`authority: "reference_only"`）、`evidence`（`line_coverage` 与读取时实时评估 `freshness` 的 `proofs`）、`activity`、`cursor`（`v1.<64hex>` 或 `null`，在服务端按项目绑定与链内 SHA-256 校验）、`has_more` 与 `events`（对象数组，每条元素含 `{type, node, graph_version, plan_revision, context_id, sha256, previous_sha256}`）。
- 即使 `context.graph_version` 和 `cursor` 不变，`revisions.evidence` 与 `revisions.continuation` 仍可反映证据和检查点摘要的变化。
- 游标绑定解析后的路径，以及根目录、元数据目录和已有锁文件的本地身份。即便同一路径替换成内容完全相同的副本，原游标也会失效。此前缺少该绑定的游标同样返回 `stale`。请确认项目身份，再去掉 `--after` 重新读取。
- 私有检查点只核验前 16 行。检查点损坏或无法核实时，正式交接标记仍可见，对应的 `checkpoint_id` 置为 `null`，快照返回 `partial` 和 `omitted.continuation: null`。仅核验这个项目本地及旧版的存储位置，不跨工作树搜索草稿。
- 分页支持 `plan.models-reselected`、`rule.exception-granted` 和 `rule.exception-revoked`，只返回既有的事件摘要字段。模型选择、批准引用和理由不对外展示。
- `revisions.activity` 覆盖汇总字段 `status`、`attempt_count`、`result_count`、`unlinked_count`、`truncated` 以及可选的 [`worker_usage` 实测用量](model-activity-provenance.zh-CN.md)。某次尝试从 `started` 变为 `failed` 或 `published` 时，这些字段可能全部不变。仅当 `capabilities.activity` 为 `true` 且 `models --help` 列出 `activity` 时，才对同一项目运行 `models activity --project ROOT --json` 查询明细。若尝试仍为 `started`，即使摘要没变也要定期重读，并限制重试次数。仍没有结果时，显示为结果未知。
- 项目已有锁文件时，快照读取期间会持有共享锁。状态写入和保存检查点可能需要等待读取结束，大项目尤其明显。每个项目同一时间只发起一次轮询，等本次读取完成再开始下一次。避免挂起持锁的读取进程。
- **严格白名单**：省略原始提示词、交接正文、操作者姓名、密钥、变更 `guard` 及可执行命令参数；所有证据引用均脱敏为 `sha256:<64hex>` 或 `null`。

## 当前验证状态

- **文档命令临时目录核对（隔离环境 `env -i`，`PYRAMID_USAGE=off`，`PYTHONDONTWRITEBYTECODE=1`，Python 3.12.13）**：
  - 实测首次 `inspect --project <project> --snapshot --json` 退出码 `0`，输出 `schema: "pyramid-snapshot-v1"`、`state: "ok"`、`capabilities: {snapshot: true, events: true, proofs: false, line_coverage: false, activity: false}`、`v1.<64hex>` 游标、`events: []`、`has_more: false`。
  - 实测执行 `take` 后带 `--after <cursor> --event-limit 10` 退出码 `0`，按序返回对象数组且 `events[0].type == "task.taken"`、`has_more: false`。
- 独立 CLI 测试对照了快照和各项单独查询，检查了 16 行与 65,536 字节上限、分页、过期游标，以及计划、检查点和源码的并发变化。组合测试还覆盖了覆盖率与模型活动摘要。未运行 Monitor，也未测量多个读者同时轮询时的锁竞争。
