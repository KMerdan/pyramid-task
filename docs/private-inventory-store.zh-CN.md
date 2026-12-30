# 私有增量清单存储与降级恢复

[English](private-inventory-store.md) · [身份判定契约](identity-contract.md) · [系统架构](architecture.md) · [运行时导航](runtime-navigation.md) · [性能实测](inventory-performance.md)

每次成功完成外层规范项目提交后，Pyramid Task 会为该已核实的活动项目刷新一份个人私有的增量摘要分片。项目 `.pyramid/` 目录始终是生命周期状态、策略与任务归属的唯一权威来源；私有清单仅提供 `reference_only` 的 `last_known` 摘要，即使索引目录不可用也绝不阻断规范命令提交。

在任意目录运行 `intents --attention --json`，先核对 `coverage` 和每行的 `freshness`。`intents show SELECTOR --json` 查看单个意图的任务，`intents discover --root DIR --json` 在指定范围查找已有工作。[清单使用指南](../plugins/pyramid-task/references/intent-inventory.md) 说明如何选择目录、显式刷新、核实迁移、撤销忽略、移除本地摘要和恢复工作。

Git 提醒使用按仓库、组件和已核实位置划分的空标记文件。重新关联后，旧标记无法把提醒发到原组件。`dismissed-SELECTOR` 私有文件仅影响提醒和筛选。两类记录都不能授权项目操作或工作树删除。

## 存储路径与隐私约束

- **默认路径**：`${XDG_STATE_HOME:-$HOME/.local/state}/pyramid-task/inventory-v1`
- **环境变量覆盖**：`PYRAMID_INVENTORY_DIR=/absolute/path/to/private-dir`
- **路径与权限规则**：
  - 清单目录必须是**绝对路径**、**非符号链接**、位于项目根目录之外，由当前操作系统用户拥有，且权限严格为 `0700`（目录尚不存在时由运行时按 `0700` 自动创建）。
  - 每个项目实例按其根目录与 `.pyramid` 的原生 `(device, inode)` 哈希写入单独的 `0600`、自有、非符号链接原子 JSON 分片（`<sha256>.json`）。
  - **明确排除内容**：绝不写入检查点正文、测试证据内容、密钥或可执行指令。包含常见凭证标记的标签会替换为 `[redacted]`；仍请勿在标题、负责人、路径或 ID 中放入机密信息。

## 记录契约（`inventory-record.schema.json`）

| 字段 | 取值与语义 |
| --- | --- |
| `schema` | `"pyramid-inventory-record-v1"` |
| `authority` | `"reference_only"`（绝不能授权任务接管、豁免或撤回有效关闭） |
| `freshness` | `"last_known"` |
| `observation` | 嵌入的已核实 `live` 态 `pyramid-identity-observation-v1`（已登记工作树，且 `guard` 与 `revision.event` 非空） |
| `title` | 当前目标标题 |
| `last_activity`、`validated_at` | UTC ISO-8601 时间戳 |
| `archive_id`、`restored_from` | 可选归档/恢复来源编号（字符串或 `null`） |
| `history` | 已验证的历史账本引用数组（`{record_id, record_type, plan_id, sha256}`） |
| `unfinished` | 仅包含当前计划中尚未验证通过的 `primary` 可执行节点：`{id, execution, verification, owner, lease_expires_at, active_handoff_id, paused_by, pause_mode, last_handoff_id, last_paused_by}` |
| `workspace_origin` | 核实迁移后可选的原工作区路径摘要，仅用于解释检查点可用性 |
| `digest` | 覆盖记录内容的 SHA-256 完整性摘要 |

## 提交边界与角色分离

- **仅外层成功提交刷新**：在 `create`、`take`、`update`（含 `update --status release`）、`audit`、`pause`、`resume`、`replan`、`close`、`reopen`、`archive`、`reset`、`new-intent`、`restore`，以及生成外层事件的 `assess`、`impact`、`amend`、`expand --apply` 外层成功提交后触发一次，嵌套操作合并。只读查询、`checkpoint`、`history`、资源操作、预览（`--preview`）、被拒绝的变更与无操作的 `stale-handoff` 绝不刷新或发布未提交状态。
- **前台无扫描、无模型调用**：刷新仅在既有 V3 项目锁内重读当前指定项目并做原子写入，绝不递归发现其他目录，也绝不调用模型。可解析的旧目录只记录通过身份与项目校验的信息。
- **角色严格分离**：资源持有人仍以 `resources`（`.pyramid/resource-claims.json`）为准，与当前任务负责人（`owner`）及暂停操作者（`paused_by` / `last_paused_by`）严格区分。
- **恢复与历史不变量**：归档恢复保留较新的历史账本记录，历史任务永不进入当前 `ready` 集合或 `unfinished` 列表。

## 降级表现、恢复机制与不可重建边界

- **拒绝发布与私有损坏分片当次重建的区别**：
  - **拒绝发布（保留原有分片不变）**：当清单目录权限公开或非 `0700`、只读、不可写、被不安全文件/符号链接占据、存在不兼容的未知未来版本，或项目源无法核实连续性与有效性时，项目规范命令仍按原 `stdout` 和退出码 `0` 正常完成，**原有分片保持不变**（尚无分片时不新建），仅在 `stderr` 输出一条不含路径的降级提示：
    ```text
    Pyramid: inventory coverage degraded. The project commit succeeded.
    ```
  - **私有且权限安全的损坏分片（当次重建）**：当清单目录本身私有（`0700`）且安全，仅既有自有非符号链接 `0600` 分片文件内容损坏（例如截断为 `{`）时，下一次成功外层提交仍退出 `0`、在 `stderr` 输出上述降级提示，并从已核实的可达项目源**当次重建并原子替换**该分片。遗漏的刷新或损坏的私有分片也可通过`intents discover --root DIR --apply` 显式核对修复。
- **区分旧项目接续与旧版反向写入**：
  - **支持的旧项目接续与兼容混写**：由旧版 V3（如无历史账本的 `v3.0.0`）创建后交由当前运行时接续推进的项目可正常通过校验并刷新。`v5.3.0` 本身不会刷新私有清单；在 `v5.3.0` 写入后项目仍保持有效的前提下，后续由当前版本执行的提交会正常刷新分片。
  - **旧版反向写回（既有降级不兼容）**：若当前运行时写入后再用 `v3.0.0` 执行反向写回（例如 `update --status release`），旧写者不会更新新版 head/context/事件链，当前 `validate` 会报错且 `inspect --identity` 返回 `unverified` / `project-invalid`。此时清单刷新拒绝发布：已有分片逐字节保持原状（`last_known`、`reference_only`），尚无分片时不新建目录或分片。
- **无 `fcntl` 环境的限制**：在缺少 Python `fcntl` 文件锁的环境（如 Windows）上无法发布私有摘要分片；每次规范项目提交仍按原 `stdout` 与退出码 `0` 正常成功，仅在 `stderr` 输出降级告警（`Pyramid: inventory coverage degraded. The project commit succeeded.`），不写入分片。该行为目前仅通过模拟缺失 `fcntl` 验证，尚未在真实 Windows 环境下实测。
- **旧写入者关闭后删根的 `last_known` 限制**：若旧版客户端（或索引不可用时的写入）关闭了曾被暂停的任务，随后项目目录又在外部被删除，旧分片仅能把该暂停记录标注为 `freshness: "last_known"`；私有索引值绝不能授权接管或撤回有效关闭。
- **不可重建范围**：当项目源目录与私有清单分片**同时**缺失或不可逆损坏时，本地无法重建最后已知路径及未完成任务摘要。

## 临时项目可运行示例

在 POSIX shell 中使用隔离的 `HOME`、`XDG_STATE_HOME` 与 `PYRAMID_INVENTORY_DIR`（让运行时自动以 `0700` 创建清单目录，或提前 `chmod 700`）：

```bash
box="$(mktemp -d)"
pyr=plugins/pyramid-task/scripts/pyramid.py
plan=plugins/pyramid-task/assets/example-plan.json
handoff=plugins/pyramid-task/assets/example-handoff-draft.json
mkdir -p "$box/home" "$box/state" "$box/project"

env -i HOME="$box/home" XDG_STATE_HOME="$box/state" \
  PYRAMID_INVENTORY_DIR="$box/inventory" \
  PATH=/usr/bin:/bin PYRAMID_USAGE=off PYTHONDONTWRITEBYTECODE=1 \
  python3 "$pyr" create --project "$box/project" --actor planner --plan "$plan" --json >/dev/null

env -i HOME="$box/home" XDG_STATE_HOME="$box/state" \
  PYRAMID_INVENTORY_DIR="$box/inventory" \
  PATH=/usr/bin:/bin PYRAMID_USAGE=off PYTHONDONTWRITEBYTECODE=1 \
  python3 "$pyr" take --project "$box/project" --node RESEARCH-101 --actor worker --json >/dev/null

env -i HOME="$box/home" XDG_STATE_HOME="$box/state" \
  PYRAMID_INVENTORY_DIR="$box/inventory" \
  PATH=/usr/bin:/bin PYRAMID_USAGE=off PYTHONDONTWRITEBYTECODE=1 \
  python3 "$pyr" pause --project "$box/project" --node RESEARCH-101 --actor worker \
  --reason "handoff check" --handoff "$handoff" --json >/dev/null

ls -la "$box/inventory"
```

## 验证与复跑步骤

- **文档命令临时目录核对（隔离环境 `env -i`，`PYRAMID_USAGE=off`，`PYTHONDONTWRITEBYTECODE=1`，显式使用 Python 3.12.13 解释器；注意示例中 `env -i PATH=/usr/bin:/bin python3` 会选用系统 `/usr/bin/python3`，如 macOS 上的 3.9.6，除非显式传入目标解释器路径）**：
  - 实测当 `PYRAMID_INVENTORY_DIR` 预建为 `0755` 时，`create`/`take`/`pause` 仍退出 `0`、不发布分片，仅在 `stderr` 输出 `Pyramid: inventory coverage degraded. The project commit succeeded.`。
  - 实测由运行时按 `0700` 创建 `PYRAMID_INVENTORY_DIR` 后，生成 `pyramid-inventory-record-v1` 分片（`authority: "reference_only"`、`freshness: "last_known"`），准确记录 4 项未完成任务及 `RESEARCH-101` 暂停态（`owner: "worker"`、`paused_by: "worker"`）。
  - 实测 `replan --dry-run` 退出 `2`（`unrecognized arguments: --dry-run`）；向既有 `0600` 分片写入 `{` 后执行 `take --node RESEARCH-101`，退出 `0`、`stderr` 输出降级提示，且分片当次重建为有效 `pyramid-inventory-record-v1`（`graph_version: 2`）。
- **可复跑测试命令**：运行 `PYRAMID_USAGE=off PYTHONDONTWRITEBYTECODE=1 python3 tools/run_unit_tests.py plugins/pyramid-task/tests/test_inventory.py` 与 `python3 -m unittest tools/tests/test_inventory_isolation.py` 可复跑双写并发竞争、延迟旧刷新拒绝、中断发布恢复、损坏/只读/未知版本存储矩阵与旧写入者互操作；运行 `python3 tools/validate_repository.py` 与 `make check` 可执行完整仓库验证（本文档本身仅记录上述冒烟核对）。
