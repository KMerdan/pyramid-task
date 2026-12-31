# 行覆盖率证据收集与审计、关闭强制校验

[English](coverage-enforcement.md) · [系统架构](architecture.md) · [运行时导航](runtime-navigation.md) · [覆盖率契约](../plugins/pyramid-task/references/code-coverage.md)

当 schema-3 计划启用硬性 `coverage_gate`（或仓库根目录存在 `.pyramid-coverage.json` 规则）时，Pyramid Task 在联合审计、最终目标审计与正式关闭前强制要求已收集且经验证的行覆盖率证据。规划记录、手工填报数字或历史审计结论均不能替代当前候选的实测覆盖率。

要在 Monitor 里查看已有报告，可在 `update` 成功后[用 `measure` 导入](../plugins/pyramid-task/references/code-coverage.md#import-existing-reports-for-monitor)。例如 `measure --project ROOT --run-id ci-483 --junit junit.xml --lcov lcov.info`，两份报告可以单独提供。Vitest 用户可把 `--junit junit.xml` 换成 `--vitest vitest.json`。本机汇总无需设定门槛，不会触发测试，也不影响审计或关闭条件。覆盖率的文件数仅统计 LCOV 报告列出的文件。

## 命令形式、模式与退出码

| 命令形式 | 模式 | 退出码 | 行为 |
| --- | --- | --- | --- |
| `coverage --project ROOT --json` | 严格只读 | `0`（有效项目）、`2`（错误） | 读取当前与历史 `pyramid-coverage-status-v1`；绝不执行已配置命令、不修改状态、不触发资源刷新 |
| `coverage --project ROOT --collect --actor ACTOR [--expected-version N] [--expected-context ID] --json` | 显式写入（唯一执行已批准 `command` `argv` 的命令） | `0`（通过或 `no_applicable_lines`）、`1`（已记录未通过结果）、`2`（未记录 / 守卫或输入错误） | 在 `ROOT` 执行已批准命令，提交 `coverage.collected` 事件（即使失败也替换旧证据），推进 `graph_version` 并接入既有资源刷新边界 |

`coverage`、`inspect --status`、`inspect --summary`、`inspect --audit-readiness <id>`、`lifecycle` 以及最终报告均携带同一份 `line_coverage`（`pyramid-coverage-status-v1`）记录。

## 精确比例、空集合与 `changed` 范围规则

- **精确整数比例（不做浮点四舍五入）**：当且仅当 `covered * 100 >= M * total` 且 `total >= 1` 时满足门槛 `M`（`1..100`）；例如 `89 / 100` 与 `899 / 1000` 均不满足 `90`，`90 / 100` 满足 `90`。
- **全项目范围（`scope: "project"`）**：纳入统计的源码至少须有 1 行可执行代码（`project_total >= 1`、`total >= 1`）。可执行行集合为空时记录 `reason: "empty"`（`valid: false`）并**阻断**审计与关闭。
- **变更行范围（`scope: "changed"`）**：要求 Pyramid 项目位于 Git 工作树根目录，且计划中固定 `base` 为完整本地提交哈希（每个目标单独解析；仓库级 `.pyramid-coverage.json` 必须省略 `base`）。
  - 完整项目报告仍须至少包含 1 行可执行代码（`project_total >= 1`），否则记为 `empty` 并阻断。
  - 当 `project_total >= 1` 且相对 `base` 的变更在纳入源码集合中不触及任何可执行行时，记录 `reason: "no_applicable_lines"`（`covered: 0`、`total: 0`、`valid: true`），但仍**强制要求**命令退出码为 `0` 且 JUnit XML 至少包含 1 条通过用例（`passed >= 1`、`failed == 0`、`skipped == 0`）。
- **强制完整运行与报告完备性**：`passed` 与 `no_applicable_lines` 均要求 `command_exit == 0`、JUnit XML 无失败且无跳过（`passed >= 1`、`failed == 0`、`skipped == 0`），并且 `coverage-json` 或 `lcov` 报告覆盖全部纳入匹配的源码文件（漏报任一文件记为 `incomplete`）。

## 当前测量与历史裁决分离及 `current.reason`

`pyramid-coverage-status-v1` 严格分开 **`current`**（当前候选的准入状态）与 **`historical`**（最近一次适用审计或关闭的裁决）：

- 仅 `current` 决定此刻能否通过审计或关闭。采集之后修改任何受绑定项目文件都会使 `current` 立即失效（`valid: false`、`reason: "stale"`）。
- `historical` 记录 `{writer, verdict, evidence_ref}`（`writer` 为 `"pyramid-coverage-v1"` 或 `null`）。
  - 在缺少测量或测量无效时提交失败审计，会记录 `writer: "pyramid-coverage-v1"`、`verdict: "fail"`、`evidence_ref: null`。
  - 随后重新执行 `coverage --collect` 通过后，仅更新 `current` 为 `passed`，`historical` **保持 `fail`**，直到下一次适用审计产生新的裁决。
  - 显式 `verdict: "pass"` 必须附带非空 `evidence_ref`（`sha256:<64hex>`）。

| `current.reason` | `valid` | 含义与处理方式 |
| --- | --- | --- |
| `passed` | `true` | 满足精确整数门槛，JUnit 全部通过且报告完整 |
| `no_applicable_lines` | `true` | `changed` 范围变更未触及可执行行，且全项目非空、JUnit 全部通过 |
| `missing`、`stale` | `false` | 尚未采集，或采集后项目文件发生变更；重新运行 `coverage --collect` 并重取守卫 |
| `below_minimum`、`empty` | `false` | 覆盖率低于精确门槛，或未测得可执行行；补充测试或源码，不得降低规则 |
| `command_failed`、`tests_failed`、`tests_skipped`、`incomplete` | `false` | 命令非零退出、测试失败或跳过，或覆盖率报告漏报已纳入的源码文件 |
| `policy_mismatch` | `false` | 当前计划门槛不符合 `.pyramid-coverage.json`；需经受保护 `replan` 对齐升级 |
| `baseline_unavailable` | `false` | `changed` 范围指定的 `base` 提交在本地 Git 不可达 |
| `invalid` | `false` | 输入不可读、遇到不允许的符号链接或证据受损 |
| `off`、`unspecified` | `null` | 无硬性覆盖率门槛生效 |

## 输入绑定、隐式跳过目录与已知限制

- `coverage --collect` 绑定已批准策略（`policy_sha256`）和项目文件（`inputs_sha256`），包括测量范围外未纳入 Git 的文件。即使可执行行没变，在扫描目录中新增 `.DS_Store` 也会让旧证据变为 `stale`。最后一次修改后请重新采集。采集会推进 `graph_version`，提交审计或关闭前请刷新就绪状态和变更守卫。
- **隐式跳过的依赖/缓存目录**：按目录名跳过 `node_modules`、`venv`、`.venv`、`__pycache__` 与 `.pytest_cache`（不纳入测量与输入绑定，其中依赖变化不会导致证据 `stale`）。项目根目录下的 `.coverage` 与 `.coverage.*` 仅在本身不是纳入源码文件时跳过。
- **当前限制**：
  - 项目树内其他符号链接或非普通文件会使采集失败（`invalid`）。
  - 其他构建或报告目录（如 `coverage/`、`htmlcov/`）**不会**自动忽略，因为可能包含实际源码；应把额外输出写到项目树外，并仅使用 `{report}` 与 `{junit}` 临时占位路径，避免测试命令写脏项目树导致 `stale`。
  - 采集命令的标准输出与错误会被丢弃，且超过 30 分钟自动终止；排查命令失败时请直接使用临时路径手动运行命令。
  - 项目格式 V3 及既有 schema-1 / schema-2 计划保持可用；`5.3.0` 写入者在创建、更新或恢复前会拒绝 schema-3 计划；仓库 `.pyramid-coverage.json` 规则会在每次通过型审计与关闭时重新校验（失败审计仍可记录）。

## 临时项目可运行示例

在 POSIX shell 中使用隔离临时项目（复用 `example-harness-plan.json` 并升级为 `schema_version: 3`）：

```bash
box="$(mktemp -d)"
pyr=plugins/pyramid-task/scripts/pyramid.py
base_plan=plugins/pyramid-task/assets/example-harness-plan.json
mkdir -p "$box/home" "$box/proj/src" "$box/bin"

printf 'def add(a, b):\n    return a + b\n' > "$box/proj/src/app.py"
cat > "$box/bin/fake_cov.py" <<'EOF'
import json, pathlib, sys
pathlib.Path(sys.argv[1]).write_text(
    json.dumps({"files": {"src/app.py": {"executed_lines": [1, 2], "missing_lines": []}}}),
    encoding="utf-8",
)
pathlib.Path(sys.argv[2]).write_text(
    '<?xml version="1.0" encoding="utf-8"?>'
    '<testsuite name="t" tests="1" failures="0" errors="0" skipped="0">'
    '<testcase classname="t" name="test_add"/></testsuite>',
    encoding="utf-8",
)
EOF

python3 - "$base_plan" "$box/plan.json" "$(command -v python3)" "$box/bin/fake_cov.py" <<'EOF'
import json, pathlib, sys
plan = json.loads(pathlib.Path(sys.argv[1]).read_text(encoding="utf-8"))
plan["schema_version"] = 3
plan["coverage_gate"] = {
    "scope": "project", "minimum": 90,
    "include": ["src/**/*.py"], "exclude": [],
    "format": "coverage-json",
    "command": [sys.argv[3], sys.argv[4], "{report}", "{junit}"],
}
pathlib.Path(sys.argv[2]).write_text(json.dumps(plan, indent=2), encoding="utf-8")
EOF

env -i HOME="$box/home" PATH=/usr/bin:/bin PYRAMID_USAGE=off PYTHONDONTWRITEBYTECODE=1 \
  python3 "$pyr" create --project "$box/proj" --actor planner --plan "$box/plan.json" --json >/dev/null

# 采集前只读查询（退出码 0，reason 为 "missing"）
env -i HOME="$box/home" PATH=/usr/bin:/bin PYRAMID_USAGE=off PYTHONDONTWRITEBYTECODE=1 \
  python3 "$pyr" coverage --project "$box/proj" --json

# 采集覆盖率证据（退出码 0，reason 为 "passed"，推进 graph_version）
env -i HOME="$box/home" PATH=/usr/bin:/bin PYRAMID_USAGE=off PYTHONDONTWRITEBYTECODE=1 \
  python3 "$pyr" coverage --project "$box/proj" --collect --actor tester --json
```

## 当前验证状态

- **文档命令临时目录核对（隔离环境 `env -i`，`PYRAMID_USAGE=off`，`PYTHONDONTWRITEBYTECODE=1`，Python 3.12.13）**：
  - 实测 schema-3 门槛计划（`minimum: 90`）`create` 退出 `0`；采集前只读 `coverage --json` 退出 `0` 且 `reason: "missing"`；通过型 `coverage --collect --actor tester --json`（`2/2`）退出 `0`、`reason: "passed"`、`graph_version: 2`；修改 `src/app.py` 后只读查询转为 `reason: "stale"`（退出 `0`）；未达标 `coverage --collect`（`1/2`）退出 `1`、`reason: "below_minimum"`、`graph_version: 3`；`inspect --status --json` 顶层 `line_coverage` 与之一致（退出 `0`）。
- 独立 CLI 测试覆盖两种报告格式、精确门槛比较、空项目、变更未触及可执行行、报告文件为链接及采集中编辑文件。补采集后，原审计失败记录仍保留。测试还检查了与 5.3.0 的兼容性，并对照了快照与原生覆盖率查询。测试使用临时项目和合成行报告。
