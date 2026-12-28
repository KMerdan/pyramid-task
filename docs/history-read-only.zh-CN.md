# 只读历史查询与缺失工作树保护

[English](history-read-only.md) · [系统架构](architecture.md) · [运行时导航](runtime-navigation.md)

只读 `history` 查询在读取跨目标编年史时绝不创建目标根目录、`.pyramid/` 目录或 `.pyramid/lock` 文件。这避免了对已移走或缺失的 Git 工作树旧路径执行查询后留下锁目录，进而导致后续 `git worktree move C A` 将工作树误迁入 `A/C` 而非原路径 `A`。

模型切换未完成时，只读历史查询会停止，保留项目原状。请使用同一版本的运行时执行 `validate --project ROOT` 恢复后重试。

## 只读查询与显式写入边界

| 命令形式 | 模式 | 目标项目路径副作用 |
| --- | --- | --- |
| `history --project ROOT`（含 `--intent`、`--path`、`--commit`、`--replay` 及过滤参数） | 严格只读 | 无。绝不创建 `ROOT`、`ROOT/.pyramid` 或 `ROOT/.pyramid/lock` |
| `history --project ROOT --doctor` | 严格只读 | 无。报告真实账本健康度与待修复事务，绝不创建路径或自动修复 |
| `history --project ROOT --repair` | 显式写入 | 在既有项目上完成可恢复的挂起历史事务 |
| `history --project ROOT --bind ...` | 显式写入 | 向既有编年史追加 Git 代码绑定 |

本变更不新增 CLI 标志、顶层命令或 JSON Schema。默认开启的独立用量统计仍可能在所配置的用户状态目录写入 `usage.sqlite3`（其位置可由 `PYRAMID_USAGE_DIR` 或 `XDG_STATE_HOME` 重定向）；设置 `PYRAMID_USAGE=off` 可禁用用量统计。

## 可运行命令示例

将 `/path/to/project` 替换为本地项目根目录：

```bash
# 只读查询有效 V3 项目的历史记录
python3 plugins/pyramid-task/scripts/pyramid.py history \
  --project /path/to/project --json

# 只读检查历史账本健康度（不创建锁文件）
python3 plugins/pyramid-task/scripts/pyramid.py history \
  --project /path/to/project --doctor --json

# 按目标 ID 只读筛选编年史（尚无匹配编年史时退出 0 且 count 为 0）
python3 plugins/pyramid-task/scripts/pyramid.py history \
  --project /path/to/project --intent PLAN-001 --json

# 只读查看已有已完成或已归档编年史的回放上下文（请从 history --json 中选取已有编年史 ID）
python3 plugins/pyramid-task/scripts/pyramid.py history \
  --project /path/to/project --replay PLAN-001 --json
```

## 缺失、无权访问与移动中路径的诊断行为

| 场景 | 退出码 | 行为与契约 |
| --- | --- | --- |
| 根目录不存在（例如工作树已移走的旧路径 `A`） | `2` | 输出 `{"ok": false, "error": "..."}`，提示核实 `--project` 并在当前根目录重试；`A` 保持不存在 |
| 目录存在但缺少 `.pyramid/` 项目元数据 | `2` | 同上 JSON 错误封装；目录内容完全不变（零新增文件或子目录） |
| 根目录或 `.pyramid/history` 无权访问（如 `chmod 000`） | `2` | 同上 JSON 错误封装，提示核实 `--project` 与权限；绝不将拒绝访问误报为历史缺失或账本损坏 |
| 读锁等待期间目录被移动或替换 | `2` | 同上 JSON 错误封装；不在旧路径创建任何文件 |
| 有效 V3 项目（含无 `.pyramid/lock` 副本或尚无匹配编年史）：常规查询、筛选（`--intent`、`--path`、`--commit`）与 `--doctor` | `0` | 保持原有查询输出（`pyramid-history-query-v1`，无匹配编年史时 `count: 0`，即使新建计划已记录 `intent-start`）；存在锁文件时继续与并发写入方同步 |
| 有效 V3 项目执行 `--replay PLAN-ID` | `0` 或 `2` | 当该已完成或已归档编年史存在时退出 `0`（`schema: "pyramid-replay-context-v1"`）；尚无匹配编年史时退出 `2`（`{"ok": false, "error": "Unknown intent chronicle: ..."}`）且不创建任何文件。因此退出 `2` 并不一定表示路径缺失或无权访问 |

只读 `history` 查询报错**绝不代表**项目历史或工作已经丢失；运行时也不会在查询期间自动发现、重定位或自动修复账本。

## 验证与复跑步骤

- **文档命令临时目录核对（隔离环境 `env -i`，`PYRAMID_USAGE=off`，`PYTHONDONTWRITEBYTECODE=1`，Python 3.12.13）**：
  - 实测 `history --project <missing> --json` 退出码 `2` 并返回标准 JSON 错误封装，`<missing>` 保持不存在。
  - 实测 `history --project <empty-dir> --doctor --json` 退出码 `2` 并返回标准 JSON 错误封装，`<empty-dir>` 保持为空（0 条目）。
  - 实测在新建的 `greenfield` V3 临时项目（`example-plan.json`）上，`history --intent PLAN-001 --json` 退出 `0`（`count: 0`），`history --replay PLAN-001 --json` 退出 `2`（`Unknown intent chronicle: PLAN-001`）；存在归档编年史后，`history --replay PLAN-001 --json` 退出 `0`（`schema: "pyramid-replay-context-v1"`）。
- **可复跑测试命令**：运行 `PYRAMID_USAGE=off PYTHONDONTWRITEBYTECODE=1 python3 -m unittest plugins/pyramid-task/tests/test_history_read_only.py` 可复现 Git 链接工作树迁移回迁（`A -> C -> A`）、目录与文件哈希不变性、真实权限拒绝及并发写入/归档同步；运行 `PYRAMID_USAGE=off PYTHONDONTWRITEBYTECODE=1 python3 tools/validate_repository.py` 与 `make check` 可执行完整仓库验证（本文档本身仅记录上述冒烟核对）。
