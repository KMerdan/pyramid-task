# 独立 Skill 安装指南

[English](standalone-skill.md) · [独立运行时基线](standalone-baseline.md) · [README](../README.zh-CN.md)

当希望在不安装 Pyramid Task 插件、不配置插件市场、不运行 Monitor、也不打开 Orca 的情况下使用完整的 Pyramid Task V3 工作流时，可以安装独立 Skill（`pyramid-task-standalone`）。现有 Codex 和 Claude Code 插件安装方式保持不变，两者共用同一套 Python 运行时、schema、宿主适配器、参考文档和示例资源。

## 环境要求与支持的宿主

- **Python**：3.10 或更高版本（运行时与安装脚本仅依赖 Python 标准库）。若默认 `python3` 版本低于 3.10，请在下列命令中改用可用的 Python 3.10+ 解释器（例如 `python3.12`）。
- **离线可用范围**：创建、领取、更新、暂停、恢复、验收、关闭、查询与原生 HTML 报告均无需插件、插件缓存、插件市场、Monitor、Orca 或计量钩子。
- **模型路由限制**：`models run` 等路由模型操作仍依赖宿主自身的 CLI 与账号。

| 宿主 | `--host` 取值 | 默认技能目录 | 安装后目录 | 会话内调用 |
| --- | --- | --- | --- | --- |
| Claude Code | `claude` | `$CLAUDE_CONFIG_DIR/skills`（未设置时为 `~/.claude/skills`） | `<skills>/pyramid-task-standalone` | `/pyramid-task-standalone` |
| Codex | `codex` | `~/.agents/skills` | `~/.agents/skills/pyramid-task-standalone` | `$pyramid-task-standalone` |
| 自定义目录 | *（使用 `--skills-dir DIR`）* | `DIR` | `DIR/pyramid-task-standalone` | 取决于宿主的技能搜索路径 |

> [!NOTE]
> Codex 也会读取 `$CODEX_HOME/skills`（默认 `~/.codex/skills`）。请只在 `~/.agents/skills` 或 `$CODEX_HOME/skills` 保留一份 `pyramid-task-standalone`。如果两处同时存在，使用 `--host codex` 运行 `pyramid_skill.py` 会输出重复副本警告。

## 安装

参数解析成功后（以及触发 Python 低于 3.10 的早期版本检查时），`pyramid_skill.py` 会输出单个 JSON 对象：退出码 `0` 表示成功（`"ok": true`），退出码 `2` 表示拒绝或失败（`"ok": false`，附带可操作的 `error` 信息及涉及的文件列表）。无效的命令行参数和 `--help` 会输出标准用法文本（参数错误时退出码为 `2`）。

### 方式一：从仓库源码检出直接安装

在 Pyramid Task 仓库根目录运行：

```bash
# Claude Code
python3 compat/pyramid-task-standalone/scripts/pyramid_skill.py install --host claude

# Codex
python3 compat/pyramid-task-standalone/scripts/pyramid_skill.py install --host codex

# 安装到自定义技能目录
python3 compat/pyramid-task-standalone/scripts/pyramid_skill.py install --skills-dir /path/to/skills
```

如需先预览变更而不写入磁盘，附加 `--dry-run`：

```bash
python3 compat/pyramid-task-standalone/scripts/pyramid_skill.py install --host codex --dry-run
```

### 方式二：构建独立安装目录，在无源码检出的机器上安装

先在有源码检出的环境中生成自包含目录（输出路径必须在源码树之外），复制到目标机器后即可脱离源码和插件缓存完成安装：

```bash
# 在有源码检出的机器上构建
python3 compat/pyramid-task-standalone/scripts/pyramid_skill.py build --output /path/to/build-dir

# 在目标机器上安装（无需源码仓库或插件缓存）
python3 /path/to/build-dir/pyramid-task-standalone/scripts/pyramid_skill.py install --host codex
```

**不要**直接把 `compat/pyramid-task-standalone/` 复制到宿主技能目录：源码目录不含 `.runtime/` 和 `install.json`，`verify` 会直接拒绝并提示按上述命令安装。

安装完成后，启动新的宿主会话以发现 `pyramid-task-standalone`。

## 调用与工作流路由

宿主发现该 Skill 后：

- **Claude Code**：使用 `/pyramid-task-standalone`
- **Codex**：使用 `$pyramid-task-standalone`

每个会话开始时先核对当前安装和目标项目格式：

```bash
# 在已安装目录中执行（或通过 --host / --skills-dir 指定安装位置）
python3 scripts/pyramid_skill.py verify --project /path/to/your/project
```

入口 `SKILL.md` 会按请求路由到捆绑在 `.runtime/skills/<name>/SKILL.md` 中的对应工作流（覆盖 `create`、`new-intent`、`inspect`、`take`、`update`、`pause`、`resume`、`audit`、`lifecycle`、`assess`、`impact`、`replan`、`expand`、`simplify`、`orchestrate`、`history`、`visualize`）。所有相对路径（如 `../../scripts/pyramid.py`）、schema、宿主适配器、参考文档与示例计划均从 `.runtime/` 内解析，文件清单与校验算法直接复用 `pyramid_runtime_pin.inventory()`，与现有插件共用一套运行时，不维护第二套判定逻辑。

调用示例：

```text
使用 $pyramid-task-standalone 为当前仓库规划一个支持中断后重试的 CSV 导入功能，并列出第一个可执行任务。
```

```text
/pyramid-task-standalone 检查当前项目状态、未完成交接记录和待验证检查。
```

## 版本识别与资源校验

每个独立安装目录都包含 `install.json` 清单（`schema: "pyramid-standalone-skill-v1"`，`skill: "pyramid-task-standalone"`），并随包在 `schemas/install.schema.json` 分发对应的 JSON Schema（Draft 2020-12，7 个字段全部必填且禁止额外字段）。清单记录以下信息：

- `runtime_version`：捆绑运行时的语义版本号（例如 `5.3.0`）
- `project_format`：支持的 `.pyramid/project.json` 项目格式版本（整数 `3`；安装器比 JSON Schema 更严，拒绝 `3.0` 这类浮点数）
- `content_sha256`：`.runtime/` 文件清单的 SHA-256 摘要（与 `pyramid_runtime_pin` 同口径）
- `source`：从 Git 检出构建时的来源提交 `commit` 及 `uncommitted_changes` 标记，无 Git 导出树时为 `null`
- `files`：入口文件（含 `schemas/install.schema.json`）与 `.runtime/` 全部文件的逐文件 SHA-256 摘要

`install.json` 出现多余字段、缺少必填字段或类型不符时，目录会被视为不受管并退出 `2`，且不改动原有内容。

运行 `verify` 可查看版本信息、实际 `cli` 路径（`.runtime/scripts/pyramid.py`）、当前 `python` 解释器路径以及可回滚的 `previous` 版本：

```bash
python3 compat/pyramid-task-standalone/scripts/pyramid_skill.py verify --host claude --project /path/to/your/project
```

常见拒绝场景（退出码 `2`）：

| 场景 | 行为 | 处理方式 |
| --- | --- | --- |
| Python 版本低于 3.10 | 直接退出 `2` 并提示解释器要求 | 改用 Python 3.10+（例如 `python3.12`）重新运行 |
| 直接复制源码目录（缺 `.runtime/`） | `verify` 拒绝并指出缺少运行时 | 从完整检出或 `build` 产物重新运行 `install` |
| 安装目录内文件缺失或被修改（且 `install.json` 仍完整） | `verify` 列出 `missing` / `modified` 文件列表 | 重新运行 `install`（如需覆盖本地修改，包括受管 `.previous/` 内的额外/改动文件，附加 `--force`）。**例外**：若 `install.json` 本身缺失、损坏，或必填字段缺失/类型错误，该目录会被视为不受管，`install`（含 `--force`）无法就地修复，须先移开目录再重新安装 |
| 项目格式不兼容（例如缺少 V3 清单） | `verify --project` 与运行时 CLI 拒绝操作 | 使用该项目的匹配运行时版本；不要手造 `.pyramid/project.json` |
| 目标目录不受管、安装目录内 `.previous` 不受管（无有效 `install.json` 的非空目录、普通文件或符号链接），或非空残留目录（`.staging`/`.old`/`.removing`）无法确认归属 | 破坏性维护操作（升级/降级/替换/修复型 `install`、`rollback`、`uninstall`，含 `--force` 与 `--dry-run`）对不受管 `.previous` 的三种形态一律退出 `2` 并保留原内容与链接目标。相同完整版本的重复 `install`（普通、`--force`、`--dry-run` 及两者组合）中，只有真实目录才是 `.previous` 预留位置，因此不受管非空目录返回 `0`（`unchanged`）且不触碰，而普通文件或符号链接视为当前安装的额外条目，返回 `2` 指出 `.previous` 并原样保留。空残留目录在实际维护命令下会被清理 | 先手工移开无关路径或改用其他 `--skills-dir` |

## 与现有插件并存时的入口与版本选择

独立 Skill（`pyramid-task-standalone`）与插件（`pyramid-task:*`）可以同时安装：

1. **独立版维护请求最先处理**：安装、修复、升级、校验、回滚或卸载独立副本的请求始终由 `pyramid-task-standalone` 处理，即使插件已安装也不转交，且安装/修复/回滚/卸载不要求 `verify` 先通过。
2. **显式指定独立版优先**：对于常规工作流请求，只要用户要求使用独立副本或点名 `pyramid-task-standalone`，就使用独立副本。
3. **其余工作流默认插件优先**：当会话中已可用插件技能 `pyramid-task:*` 且用户未指定独立版时，默认由插件接管，`pyramid-task-standalone` 不介入。
4. **单任务不混用**：同一个任务内不要混用插件运行时和独立 Skill 运行时；对已有项目切换入口前，先核对两边的 `runtime_version` 并告知用户。
5. **旧入口兼容**：`compat/pyramid-task-planner/SKILL.md` 优先路由到已安装的 `pyramid-task` 插件，插件不存在时再路由到 `pyramid-task-standalone`。

## 重复安装、升级、失败恢复、回滚与卸载

`install`、`rollback`、`uninstall` 均可使用 `--host claude|codex` 或 `--skills-dir DIR`，并支持 `--dry-run`（仅预览不写入）、`--force`（放弃受管安装目录内的本地修改/额外文件）以及可选 `--json`。（`verify` 接受可选的 `--host` 或 `--skills-dir`、可选的 `--project` 及可选 `--json`；参数解析成功后所有子命令默认即输出 JSON。）

### 重复安装与升级

```bash
# 仅预览变更
python3 compat/pyramid-task-standalone/scripts/pyramid_skill.py install --host codex --dry-run

# 执行升级、降级或修复
python3 compat/pyramid-task-standalone/scripts/pyramid_skill.py install --host codex
```

- **幂等重复安装**：目标版本完好且文件清单完全一致时直接返回 `action: "unchanged"`，不做任何写入。只有真实目录才是 `.previous/` 预留位置：当 `.previous` 为不受管非空目录且其余安装文件完整一致时，相同版本重复 `install`（含普通、`--force`、`--dry-run` 及组合）返回 `0`（`unchanged`）且不触碰该目录；当 `.previous` 为普通文件或符号链接时，它会被视为当前安装的额外条目，重复 `install` 返回退出码 `2` 并原样保留其内容与链接目标。
- **升级 / 替换**：安装不同版本时返回 `action: "upgraded"`、`"downgraded"` 或 `"replaced"`，并将上一个完好版本保留在安装目录的 `.previous/` 中。
- **缺失修复**：同一版本存在缺失文件时返回 `action: "repaired"`；若检测到已修改文件或额外文件，默认拒绝，需显式附加 `--force` 才会覆盖。
- **中断恢复**：安装和切换使用点号隐藏目录（`.pyramid-task-standalone.staging`、`.pyramid-task-standalone.old`、`.pyramid-task-standalone.removing`），新建暂存目录 `.staging` 在最后一步写入 `SKILL.md`，避免半写安装被宿主发现。**只有实际执行非 `--dry-run` 的维护命令**（`install`、`rollback` 或 `uninstall`）才会触发中断恢复与残留清理；`--dry-run` 仅预览，不做任何清理或写入，也不会体现待做的恢复（例如仅剩可恢复的 `.old` 副本时，`uninstall --dry-run` 会报 `not-installed`，而实际执行 `uninstall` 会先恢复再卸载）。恢复会清理空的残留目录以及可确认由本安装器管理的残留目录（含有效 `install.json` 且无额外不受管文件）；若目标目录、`.previous` 或非空残留目录无法确认归属（包括 `install.json` 损坏、写入 `.staging/install.json` 时崩溃，或 `install`/`uninstall --force` 中途被打断导致残留仍含本地改动），安装器会保留其原内容并退出 `2`，提示先手工移开——即使附加 `--force` 也绝不会删除不受管路径。**已知限制**：在切换或卸载中断后、尚未运行下一次实际维护命令清理前，由于 Claude Code 会扫描 `skills/` 下的点号目录，可能会暂时列出残留的 `.pyramid-task-standalone.old` 或 `.pyramid-task-standalone.removing`（两者保留了旧副本的完整 `SKILL.md`），运行一次实际 `install`、`rollback` 或 `uninstall` 即可清除。

### 回滚

```bash
# 预览回滚
python3 compat/pyramid-task-standalone/scripts/pyramid_skill.py rollback --host codex --dry-run

# 切回上一次保留的完好版本
python3 compat/pyramid-task-standalone/scripts/pyramid_skill.py rollback --host codex
```

- `rollback` 会将 `.previous/` 恢复为当前安装。只有当前被替换的副本本身完整时，才会保留到 `.previous/` 供再次执行 `rollback` 切回；若当前副本已损坏，回滚后直接丢弃、不保留为 `.previous/`。
- 若未保留完好的上一版本，`rollback` 退出 `2`；此时请从目标版本自身的源码检出或构建产物重新执行 `install`。
- 回滚后请对每个活跃项目运行 `verify --project <project-root>`。旧版运行时会拒绝不支持的新版计划 schema，切勿手改或降级项目数据以迁就旧版运行时。

### 卸载

```bash
# 预览卸载
python3 compat/pyramid-task-standalone/scripts/pyramid_skill.py uninstall --host codex --dry-run

# 删除当前独立 Skill 及其 .previous 备份
python3 compat/pyramid-task-standalone/scripts/pyramid_skill.py uninstall --host codex
```

- 目标位置未安装时，`uninstall` 退出 `0` 并返回 `action: "not-installed"`。
- 若安装目录内存在本地修改或额外文件，默认拒绝卸载，仅在附加 `--force` 后删除。
- **始终保留的数据**：用户项目的 `.pyramid/` 目录、交接记录、测试证据、历史编年史、私有检查点、本地用量库（`~/.local/state/pyramid-task`）、其他 Skill、已安装插件以及宿主配置绝不被修改或删除。

## 验证口径与未验证范围

文档严格区分已执行的隔离命令核对、隔离宿主发现探针、尚待完成的独立回归测试，以及留由用户自行完成的验收范围：

- **已在隔离临时目录实测（`env -i`，独立 `HOME`、`CODEX_HOME`、`CLAUDE_CONFIG_DIR`，`PYRAMID_USAGE=off`，`PYTHONDONTWRITEBYTECODE=1`，macOS arm64，Python 3.12.13）**：
  - CLI 生命周期与拒绝场景：源码树外 `build --output`、`install --host codex|claude` 与 `--skills-dir`、幂等重复安装、`--dry-run` 不写入、安装后 `verify --project`、完整副本往返 `rollback`（使用合成的 `5.3.1` 副本）、损坏副本回滚后丢弃损坏副本、缺失/改动/额外文件检测、`--force` 覆盖受管改动、`uninstall` 与重复卸载 `not-installed`，以及 Python 3.9.6 退出 `2` 并输出 JSON 错误。
  - 清单、Schema 与恢复保护：随包分发的 `schemas/install.schema.json`（Draft 2020-12）与安装器均已验证无 Git 导出树（`source: null`）和 Git 检出（`source.commit` + `uncommitted_changes: false`）两类真实构建产物，且均拒绝缺字段、类型/路径错误、未知字段和五类末尾换行字符串并原样保留目录。`project_format: 3.0` 差异已固定边界（`3` 两边接受；`3.0` 通过 JSON Schema 但 CLI 退出 `2` 且不改文件；布尔值、`0`、非整数与字符串两边均拒绝）。在残留目录独立测试中，三类非空未受管 `.staging`/`.old`/`.removing` 残留及夹带外来文件的受管残留均原样保留并拒绝，而空残留、已标记卸载残留与半写暂存可在非 `--dry-run` 下正常恢复（预览保留待清理目录）。在独立的 `.previous` 保护测试中，不受管 `.previous` 的三种形态（非空目录、普通文件、符号链接）在 18 组破坏性升级/回滚/卸载（含 `--force` 与 `--dry-run`）下均退出 `2` 且保留内容与链接目标；12 组同版重复安装按三种形态分别返回 `0`/`unchanged`（目录）或 `2`（文件/符号链接）且均保持原样。
  - 既有 V3 与插件对照：使用 `5.3.0` 插件创建并暂停的 V3 项目可通过含 Schema 的同一独立运行时构建物完成 `verify --project`、恢复、验收失败返工与关闭；全流程与插件运行时及 `models pin` 运行时摘要保持一致。
  - 隔离宿主发现探针：使用含 Schema 的同一构建物，Codex `0.180.0`（`codex debug prompt-input`，退出 `0`）与 Claude Code `2.1.358`（`-p --output-format stream-json --verbose`，本地回环 HTTP 模拟服务按预期返回 HTTP 400、未调用真实模型）均单独发现 `pyramid-task-standalone` 入口，与临时本地市场安装的 17 条 `pyramid-task:<name>` 插件工作流并存不冲突，卸载独立版后 17 条插件工作流仍保留。
  - 本机独立全量校验与单测（含随包 `schemas/install.schema.json` 的最终代码树，macOS arm64，Python 3.12.13，`jsonschema` 4.26.0）：
    - `git diff --check`：退出码 `0`。
    - `python3 tools/validate_repository.py`：退出码 `0`（17 个插件技能、71 个插件 schema，另校验独立入口、路由与随包安装清单 Schema）。
    - `make check`：退出码 `0` — 插件套件 **427 通过、0 失败、5 跳过**（4 项可选本地 Lean 4 与 1 项一次性 Docker 网络测试）；维护者工具套件 **66 通过、0 失败、0 跳过**（含 `test_standalone_skill.py` **12 通过、0 失败、0 跳过** 与 `test_skill_guidance.py` **18 通过、0 失败、0 跳过**）。（补齐 Schema 前候选的 427/0/5 插件与 63/0/0 维护者结果单独记录，不混入本版计数。）
- **未验证 / 保留给用户自行完成的验收**：**远端 CI 尚未运行或核实**；未在 Linux 容器或 Windows 上另行执行独立 Skill 安装验证；真实登录账号下由模型按路由实际调用工作流的 Codex / Claude Code 交互式会话、安装到当前用户真实家目录或 Orca 配置、以及与本机 Monitor/Orca 的最终整合验收。
