# 模型活动、尝试来源与可选估算边界

[English](model-activity-provenance.md) · [系统架构](architecture.md) · [运行时导航](runtime-navigation.md)

Pyramid Task 在本地运行时中保留原有的模型路由、回执、CLI 用量统计以及保护隐私的尝试来源记录，无需外部采集服务。运行时严格区分**请求（request）**、**重试/修复（context_retry / repair）**与**已采纳发布的结果（results）**，绝不把历史产出或 CLI 调用次数混淆为实测消耗或重试成本。

## CLI 命令与只读汇总入口

```bash
# 查询当前项目活动计划的模型尝试与已采纳结果
python3 plugins/pyramid-task/scripts/pyramid.py models activity \
  --project /path/to/project --json

# 查询未绑定请求（策略评估 assess 与未产出有效候选的规划请求，plan_ref 为 null）
python3 plugins/pyramid-task/scripts/pyramid.py models activity \
  --project /path/to/project --unbound --json
```

- `models activity` 严格**只读**，无需 `--host` 参数，不获取项目锁、不执行 Git 命令，且已从 `inspect --usage` 计数中排除以防自计数。
- 外部只读消费者（例如观测快照）可直接复用无锁、无写入的 `pyramid_activity.activity_summary(paths, plan, state)`，返回限定于当前工作树和计划的同形 `pyramid-model-activity-v1` 摘要。

## 记录契约（`model-activity.schema.json` 与 `model-run.schema.json`）

| 字段 | 取值与语义 |
| --- | --- |
| `schema` | `"pyramid-model-activity-v1"` |
| `status` | `"available"`（尝试库可读、结果均已关联且无异常）、`"empty"`（无尝试与结果）、`"partial"`（尝试库可读但存在未关联的历史回执、损坏/越界行、来源冲突或超出扫描上限），或 `"unavailable"`（尝试库不可打开或被外部切为 SQLite WAL，`attempt_count` 为 `null` 且 `attempts` 为 `[]`） |
| `plan_ref` | 当前活动计划的 64 位小写十六进制引用；`--unbound` 模式下为 `null` |
| `attempt_count`、`result_count`、`unlinked_count` | 仅覆盖已读取记录的去重计数（`status == "unavailable"` 时 `attempt_count` 保持 `null`，绝不用 `0` 或 `result_count` 补齐） |
| `truncated` | 尝试数或结果数超过 50 条（两个数组各上限 50 项，尝试按最近优先排序）或超过每类 4,096 条扫描上限时为 `true`（超过扫描上限同时将 `status` 设为 `"partial"`） |
| `worker_usage` | 可选，来源为 `codex_app_server`，汇总读取范围内有实测数据的工作轮次。缺失时用量未知。 |
| `attempts[]` | `{operation, role, attempt_id, parent_attempt_id, started_at, kind, status, result_ref, provenance: "worker", text_estimate}`；其中 `kind` 为 `"request"` / `"context_retry"` / `"repair"`，`status` 为 `"started"` / `"failed"` / `"returned"` / `"published"`，仅 `published` 时 `result_ref` 非空。`--unbound` 同时包含真正调用 worker 的 `models select` 策略评估（`operation: "assess"`、`role: "plan"`、`plan_ref: null`；显式 `--lean` 跳过评估、空/非法输入、`confirm` 与 `preflight` 均零新增） |
| `results[]` | 已提交事件采纳的回执：`{operation, role, attempt_id, result_ref, provenance}`；`provenance` 为 `"linked"`（含 `attempt_id`）或 `"unlinked"`（`attempt_id: null`）；`assess` 永不进入活动计划结果或快照计数 |

每次 Codex 临时工作线程只运行一轮。只采用该轮成功结束前，线程和轮次 ID 均相符的最后一条 `thread/tokenUsage/updated` 累计值 `tokenUsage.total`。末条数据缺失或无效时跳过该轮。每次有实测的尝试只计一次，包含重试和模型已完成但输出未通过校验的轮次。本机活动库按需新增 `codex_usage` 表，仅存尝试 ID 和五个计数。无需迁移旧库、改写回执或读取历史会话。

当前计划的快照复用同一份 `activity.worker_usage` 汇总。`turns` 统计最近最多 4,096 条尝试中的实测轮次，明细的 50 条显示上限不影响汇总。`total_tokens` 等于 `input_tokens` 与 `output_tokens` 之和，后两者已分别包含 `cached_input_tokens` 和 `reasoning_output_tokens`。Hook 可能记录同一批请求，两组计数应分开使用。这里不含日常聊天，无法据此确定账单。

在 `model-run.schema.json` 中，仅在成功记录实际请求后附带可选 `attempt` 字段（`{"schema": "pyramid-attempt-ref-v1", "attempt_id": "<64hex>"}`）。与 `5.3.0` 的兼容边界：
- 对未重选、无门槛的初始规划回执，`5.3.0` 运行时可读取含 `attempt` 的增量回执并通过校验与检查；
- `5.3.0` 旧版严格 `model-run.schema.json`（`additionalProperties: false`）会拒绝含 `attempt` 的增量回执；
- 在 `PYRAMID_USAGE=off` 或写入不可用时，回执保持原字段、不附带 `attempt`。

## 环境变量开关、隐私边界与失败降级

- **关闭新增尝试采集（`PYRAMID_USAGE=off`）**：禁止写入新的尝试记录，但不影响模型路由、任务执行、错误处理、既有 `inspect --usage` 以及只读 `models activity` 查询。
- `PYRAMID_USAGE_DIR` 指定本机私有目录，`model-activity.sqlite3`（`PRAGMA user_version = 1`）与 `usage.sqlite3` 存放在一起。写入失败时，模型路由、任务执行和错误处理保持不变。查询结果取决于能读到的记录。
  - 目录可读但只读、库文件尚未创建时，已采纳的回执可能无法关联到尝试。此时返回 `partial` 和 `attempt_count: 0`。零只表示没有读到尝试记录，无法据此断定从未发出请求。
  - 无法读取活动库或库被外部切换为 WAL 模式时，返回 `unavailable` 和 `attempt_count: null`。读取过程不会创建 SQLite 伴随文件。
- 一次尝试可能在本地启动宿主前就失败。仅凭 `failed` 无法判断服务商是否收到请求或产生费用。
- **可选文本估算（`PYRAMID_TEXT_ESTIMATES=on`）**：默认关闭（`text_estimate: null`）。开启后按实际请求和返回文本的 UTF-8 字节数分别向上除以 4，记录 `{"method": "utf8_bytes_div_4", "input": <int>, "output": <int|null>}`。**估算仅为启发式参考——既不用于计费，也不是实测 token 用量，更不会从采纳输出或 CLI 次数倒推输入或重试消耗。**
- **严格来源与隐私保护**：
  - 缺少 `attempt` 标识的历史回执始终保持 `provenance: "unlinked"` 与 `attempt_id: null`，绝不凭相同输出摘要、宿主 session 或手工重跑去猜测关联。
  - `models select` 策略评估（`operation: "assess"`）与未产出有效候选的规划请求保持在 `--unbound`（`plan_ref: null`），绝不借之后创建的计划事后归并。
  - 原始提示词、模型回答正文、密钥与账号信息绝不持久化到 `model-activity.sqlite3`，也不出现在 `models activity` 导出中。

## 临时项目可运行示例

```bash
box="$(mktemp -d)"
pyr=plugins/pyramid-task/scripts/pyramid.py
plan=plugins/pyramid-task/assets/example-plan.json
mkdir -p "$box/home" "$box/usage" "$box/project"

env -i HOME="$box/home" PYRAMID_USAGE_DIR="$box/usage" \
  PATH=/usr/bin:/bin PYRAMID_USAGE=off PYTHONDONTWRITEBYTECODE=1 \
  python3 "$pyr" create --project "$box/project" --actor planner --plan "$plan" --json >/dev/null

# 查询活动计划的模型活动（无路由调用时为 empty）
env -i HOME="$box/home" PYRAMID_USAGE_DIR="$box/usage" \
  PATH=/usr/bin:/bin PYRAMID_USAGE=off PYTHONDONTWRITEBYTECODE=1 \
  python3 "$pyr" models activity --project "$box/project" --json

# 查询未绑定计划的规划请求
env -i HOME="$box/home" PYRAMID_USAGE_DIR="$box/usage" \
  PATH=/usr/bin:/bin PYRAMID_USAGE=off PYTHONDONTWRITEBYTECODE=1 \
  python3 "$pyr" models activity --project "$box/project" --unbound --json
```

## 当前验证状态

- **文档命令临时目录核对（隔离环境 `env -i`，`PYRAMID_USAGE=off`，`PYTHONDONTWRITEBYTECODE=1`，Python 3.12.13）**：
  - 实测 `models activity --project <project> --json` 与 `--unbound --json` 均退出 `0`，输出符合 `pyramid-model-activity-v1`（`status: "empty"`、`attempt_count: 0`、`result_count: 0`、`unlinked_count: 0`、`truncated: false`；活动计划含 64 位 `plan_ref`，`--unbound` 为 `plan_ref: null`）。
- 独立 CLI 测试使用模拟宿主，覆盖失败尝试、修复、上下文重试、相同输出、回执重放、隐私标记和快照汇总。开启采集、关闭采集及无法写入时，路由与任务结果一致。缺少尝试标识的旧回执保持未关联。
