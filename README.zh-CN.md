# Pyramid Task

**让编程助手跨会话接着做，也让你看清哪些功能还没验过。**

Pyramid Task 是面向 **Codex** 和 **Claude Code** 的插件与独立 Skill。它把目标、任务、交接记录和测试证据保存在项目的 `.pyramid/` 目录里。换一个会话，助手也能查到上次做到了哪一步。

[安装](#安装) · [独立 Skill 安装](#独立-skill-安装无需插件) · [第一次使用](#第一次使用) · [本地演示](#本地演示) · [交互示例](https://kmerdan.github.io/pyramid-task/#walkthrough) · [存储与资源管理](#存储与资源管理) · [English](README.md)

> **“昨天改好了 CSV 导入。上传到一半失败了，重新上传会不会重复写入？”**

| 新会话需要知道什么 | 交接示例 |
|---|---|
| 改了什么 | 导入程序会跳过已保存的行。 |
| 验过什么 | 同一份完整文件连续导入两次，没有重复记录。 |
| 还缺什么 | 没有验证导入中途失败后重试的情况。 |
| 下一步做什么 | 写完第 50 行时中断，再导入全部 100 行，核对每个 ID 都恰好出现一次。 |

代码可以标为**已实现**。独立检查确认重试结果之前，恢复能力仍是**待验证**。

## 安装

需要 Python 3.10 或更高版本，以及支持插件的客户端。按你使用的客户端选择一组命令，安装后在项目中打开新会话。

新目标默认评估验证策略。所选 Plan 模型会逐项建议使用普通验收、仅做 [Lean 4 规划验证](docs/releases/5.2.0.md)，或同时验证规划和验收。了解收益、局限和成本后，由你决定范围。选择启用后才会检测本地环境，安装须另行同意。[操作说明](plugins/pyramid-task/references/model-routing.md)。

**稳定版** [5.3.0](https://github.com/KMerdan/pyramid-task/releases/tag/v5.3.0) 来自 `main` · [发布说明](docs/releases/5.3.0.md) · [工作原理](#工作原理)

用 `inspect --status` 查看当前目标还缺哪些验收条件、哪些证据可以复用。默认最多同时使用两个子代理。[提交前范围检查和宿主临时输出隔离](docs/planning/v5.0/README.md#使用边界)均按需启用。

长任务可用 `models pin` 在缓存外保留运行版本，用 `models collect` 汇总并行复核的原始意见。用 `models budget` 查最低上下文用量，用 `models diagnose` 在本地判断中断原因。详见[并行复核与中断恢复](plugins/pyramid-task/references/dispatch-recovery.md)。

用 `models preflight` 在本地预检大请求，用 `inspect --status NODE` 查看重复复核和失效检查的范围。[变更复核](plugins/pyramid-task/references/review-efficiency.md)只用于中间排查，保留全部必需核查和独立验收。同时需要准备验收和采集证据时，用 `inspect --audit-readiness NODE --with-harness` 一次取回两份完整结果。

独立合成用例可用 `--context-profile minimal`，开发草稿可用 `task` 保留当前任务要求。正式提交和独立验收继续使用完整上下文。详见[请求预览与本地授权记录](plugins/pyramid-task/references/model-disclosure.md)。

### Codex

```bash
codex plugin marketplace add KMerdan/pyramid-task --ref main
codex plugin add pyramid-task@kmerdan-skills
```

### Claude Code

```bash
claude plugin marketplace add KMerdan/pyramid-task
claude plugin install pyramid-task@kmerdan-skills
```

<details>
<summary>更新已安装的插件</summary>

升级可能清理旧版缓存。先完成正在使用旧版的批次，或把对应的完整运行版本固定在缓存外。新会话确认加载的版本后再使用新命令。

**Codex**

```bash
codex plugin marketplace upgrade kmerdan-skills
codex plugin add pyramid-task@kmerdan-skills
```

**Claude Code**

```bash
claude plugin marketplace update kmerdan-skills
claude plugin update pyramid-task@kmerdan-skills
```

重启客户端。更新所有会写入这个项目的客户端。还有旧版客户端读取归档时，请保留普通归档目录。如果版本仍然没变，用 `codex plugin marketplace list` 或 `claude plugin marketplace list` 检查插件源指向 GitHub 还是本地目录。

</details>

### 独立 Skill 安装（无需插件）

如果不想安装插件、配置插件市场、运行 Monitor 或打开 Orca，可以安装独立 Skill（`pyramid-task-standalone`）。它与插件共用同一套 Python 运行时和 V3 契约，需要 Python 3.10 及以上版本。

```bash
# 从 Pyramid Task 源码检出直接安装
python3 compat/pyramid-task-standalone/scripts/pyramid_skill.py install --host codex
python3 compat/pyramid-task-standalone/scripts/pyramid_skill.py install --host claude

# 或先构建脱离源码的便携目录，再在目标机器安装
python3 compat/pyramid-task-standalone/scripts/pyramid_skill.py build --output /path/to/build-dir
python3 /path/to/build-dir/pyramid-task-standalone/scripts/pyramid_skill.py install --host codex
```

- **安装位置**：Claude Code 默认安装到 `$CLAUDE_CONFIG_DIR/skills/pyramid-task-standalone`（未设置时为 `~/.claude/skills/pyramid-task-standalone`）；Codex 默认安装到 `~/.agents/skills/pyramid-task-standalone`；自定义位置可用 `--skills-dir DIR`。
- **校验与调用**：启动新会话，在安装目录运行 `python3 scripts/pyramid_skill.py verify --project /path/to/your/project`（或附带 `--host`），然后在 Codex 中使用 `$pyramid-task-standalone`、在 Claude Code 中使用 `/pyramid-task-standalone`。
- **与插件并存**：针对独立副本的维护请求（安装、校验、修复、回滚、卸载）以及明确指定 `pyramid-task-standalone` 的请求优先走独立副本；其余工作流请求在已安装插件时默认优先使用 `pyramid-task:*`。切换已有项目前先核对两者的 `runtime_version`。

<details>
<summary>升级、回滚或卸载独立 Skill</summary>

参数解析成功后命令会输出单个 JSON 对象，成功退出 `0`，拒绝或失败退出 `2`（`--help` 与参数错误输出用法文本）；附加 `--dry-run` 可只预览不写入。项目 `.pyramid/` 数据、检查点、用量记录、其他 Skill、插件及宿主配置一律保留。

```bash
# 升级或修复（上一个完好不同版本会保留在 .previous/）
python3 compat/pyramid-task-standalone/scripts/pyramid_skill.py install --host codex

# 回滚到上一保留版本（之后请对项目重新运行 verify --project）
python3 compat/pyramid-task-standalone/scripts/pyramid_skill.py rollback --host codex

# 仅卸载此独立 Skill 目录
python3 compat/pyramid-task-standalone/scripts/pyramid_skill.py uninstall --host codex
```

安装目录内若存在本地改动或额外文件，默认拒绝替换或删除，需显式附加 `--force`。完整参数、资源解析、中断恢复、宿主发现与验证范围见[独立 Skill 安装指南](docs/standalone-skill.zh-CN.md)。

</details>

## 第一次使用

Pyramid 把想要达成、可以实际验证的结果称为 **Intent（目标）**。在还没有 Pyramid 计划的项目中，把下面这段话发给助手。

```text
使用 pyramid-task:create 规划一个中断后可以恢复的 CSV 导入功能。
重新上传同一份文件时，每一行都只能对应一条记录。
告诉我第一步做什么，以及怎么证明中断后能安全重试。
```

1. **确认计划。** 一次选好规划（Plan）、执行（Execute）、检查（Check）和咨询（Advise）四个角色的模型。已有代码的项目还会记录当前行为和改动可能影响的部分。
2. **开始开发。** 直接说“领取下一个可以开始的任务，实现它，记录跑了哪些检查。”Pyramid 会跟踪前置条件和负责人。
3. **验收结果。** 接着说“检查导入中断后的恢复行为，给我看证据。”独立检查会逐项核对验收条件。

项目已有计划时，先用 [inspect](plugins/pyramid-task/skills/inspect/SKILL.md) 查看现状。需要切换目标时再用 [new-intent](plugins/pyramid-task/skills/new-intent/SKILL.md)。

## 中断后继续

5.3.0 可在关键进展后用 [checkpoint](plugins/pyramid-task/references/working-checkpoints.md) 保存 handoff 增量、明确选中的临时文件和决定记录的位置。它保留当前租约，不触发模型调用。新会话先用 `inspect --project ROOT --continuation --json` 查找工作，再用 `--continuation NODE` 核对任务。只有正式暂停的任务可以执行 `resume`。未保存的修改、运行进程和授权仍需现场核对。

关机或换会话后，先检查现场。

```text
使用 pyramid-task:inspect 查找上一次导入测试和交接记录。
对照现在的代码，告诉我还有什么没验，当前由谁负责。
```

| 发现的情况 | 下一步 |
|---|---|
| 上次执行中断 | 检查负责人、任务租约和磁盘上的改动。恢复已暂停的任务，或在符合条件时重新领取。 |
| 实现已完成，缺少测试记录 | 标记 `proof_gap`，补齐证据，再明确发起独立检查。 |
| 重试确实产生了重复行 | 在任务范围内修复，重跑受影响的检查。 |
| 现有计划无法满足要求 | 预览最小修正，检查影响范围。修改受保护的目标需要负责人批准。 |

交接缺信息时再查历史。[120 个项目的对照测试](docs/releases/4.5.0.md#controlled-benchmark)中，重复查询未变化事实的次数从 24 次降到 9 次。交接完整时，额外查询反而耗时。该测试没有证明总体耗时或返工减少。

## 本地演示

在仓库根目录的 POSIX shell 里运行以下命令。示例使用临时目录和 Python 标准库，无需安装插件、调用模型或启动 Docker。

```bash
demo="$(mktemp -d)"
pyr=plugins/pyramid-task/scripts/pyramid.py
python3 "$pyr" create --project "$demo" --actor demo \
  --plan plugins/pyramid-task/assets/example-plan.json >/dev/null
python3 "$pyr" inspect --project "$demo" --summary
python3 "$pyr" visualize --project "$demo" --output "$demo/report.html"
echo "$demo/report.html"
```

内置示例演示操作失败后如何恢复。摘要中唯一可以开始的任务是 `RESEARCH-101`。用浏览器打开最后输出的 HTML 文件，就能看到它排在第一步的原因。

## 查看进度

对助手说 **“打开 Pyramid 实时视图”** 或 **“保存一份独立 HTML 报告”**。目标视图显示已通过的检查和下一步，历史视图解释以前的决策，技术图展示任务依赖。

<details>
<summary>查看任务受阻时的界面截图</summary>

[![目标视图，包含任务受阻的原因及下一步](docs/images/pyramid-task-map.png)](docs/images/pyramid-task-map.png)

</details>

<details>
<summary>用命令行查询单个任务或打开实时报告</summary>

从源码仓库根目录运行，替换项目路径和任务 ID。

```bash
pyr=plugins/pyramid-task/scripts/pyramid.py
project=/path/to/your/project
python3 "$pyr" inspect --project "$project" --knowledge TASK-201 --json
python3 "$pyr" visualize --project "$project" --live --open --json
```

只读查询最多返回 14 条完整记录，总计不超过 8 KiB，并标明来源、时效和省略情况。记录冲突时请核对当前源码。查看实时报告期间保持进程运行。

</details>

<details>
<summary>查看实验中的解释视图</summary>

[交互预览](https://kmerdan.github.io/pyramid-task/#report-image)展示了 [QingYunA 的 Answer me with HTML](https://github.com/QingYunA/answer-me-with-html) 生成的[示例报告](docs/images/pyramid-task-explanation.png)和 [Pyramid 内置渲染效果](docs/images/pyramid-task-explanation-builtin.png)。稳定版使用上面的目标、历史和技术视图。

</details>

## 存储与资源管理

**按需启用。** 当前项目沿用 V3 目录结构。请从源码仓库根目录执行以下只读命令，把 `project` 换成已有 Pyramid 计划的目录。

```bash
pyr=plugins/pyramid-task/scripts/pyramid.py
project=/path/to/your/project
python3 "$pyr" storage status --project "$project"
python3 "$pyr" storage plan --project "$project"
python3 "$pyr" resources inspect --project "$project"
```

- **查空间。** 分开查看事件、证据和归档的占用。保留活跃事件和最近一个回退点。
- **少复制。** 经审核的受管 Git worktree 可以跳过已被 Git 跟踪的 Pyramid 数据。原本就忽略这些文件的项目可能没有收益。
- **查归属。** 宿主可以登记哪些任务仍需要某个 worktree、容器或镜像。释放占用声明不等于授权删除。Pyramid 不做全局清理。
- **保留恢复能力。** 导出压缩包会多占空间。移走原归档目录前，必须单独批准，确认独占访问、独立备份和足够的净节省。

在 [36 次 A–F 对照测试](docs/releases/4.6.0-rc.1.md)中，三个受管 worktree 少复制约 2 MiB 元数据，创建时间也更长。一个可压缩归档在保留两份包后，文件分配量减少 **51.35%**，卷级可用空间读数没有变化。冷恢复 p95 耗时为原版的 **2.93 倍**。真实 Docker 空间收益尚未测量。

[存储、恢复与降级](docs/storage-4.6.md) · [Git 和 Docker 资源归属](plugins/pyramid-task/references/resource-claims.md)

## 技能速查

<details>
<summary>按要做的事查找技能</summary>

| 你想做什么 | 对应技能 |
|---|---|
| 启动计划、了解现有系统 | [create](plugins/pyramid-task/skills/create/SKILL.md) · [assess](plugins/pyramid-task/skills/assess/SKILL.md) · [impact](plugins/pyramid-task/skills/impact/SKILL.md) |
| 查找可执行任务、记录进度 | [inspect](plugins/pyramid-task/skills/inspect/SKILL.md) · [take](plugins/pyramid-task/skills/take/SKILL.md) · [update](plugins/pyramid-task/skills/update/SKILL.md) |
| 交接或恢复任务 | [pause](plugins/pyramid-task/skills/pause/SKILL.md) · [resume](plugins/pyramid-task/skills/resume/SKILL.md) |
| 验收结果、查看项目 | [audit](plugins/pyramid-task/skills/audit/SKILL.md) · [visualize](plugins/pyramid-task/skills/visualize/SKILL.md) |
| 拆分任务、修正或简化计划 | [expand](plugins/pyramid-task/skills/expand/SKILL.md) · [replan](plugins/pyramid-task/skills/replan/SKILL.md) · [simplify](plugins/pyramid-task/skills/simplify/SKILL.md) |
| 协调并行任务 | [orchestrate](plugins/pyramid-task/skills/orchestrate/SKILL.md) |
| 结束或切换目标、追溯决策 | [lifecycle](plugins/pyramid-task/skills/lifecycle/SKILL.md) · [new-intent](plugins/pyramid-task/skills/new-intent/SKILL.md) · [history](plugins/pyramid-task/skills/history/SKILL.md) |

</details>

## 工作原理

技能引导模型分析和决策。协调者通过 Python 运行时提交项目变更。运行时校验变更与前置条件，记录事件，计算哪些任务可以开始。隔离环境中的执行者把改动和证据交回协调者。

![协调者和模型通过 Python 运行时工作。项目记录用于生成视图和归档。Git 与 Docker 宿主独立核对资源声明。](docs/images/pyramid-task-logical-workflow.zh-CN.svg)

**重启后还能查到什么？** 计划、状态、事件、交接记录、结项报告和验收证据都会保留。历史记录按时间追加，切换目标后仍可回查。任务图、任务页和 HTML 视图可以从这些记录重新生成。清理空间时请保留原始证据。

<details>
<summary>模型如何交接工作、复核结果与修正计划</summary>

Plan 起草计划，Advise 调查不确定的问题，Execute 负责实现。启用模型路由后，证据就绪的实现可以触发 Check。协调者复核结论并提交验收记录。若检查明确指出缺少证据，需要补齐证据，再显式发起独立检查。

执行者先收到当前任务所需的上下文，缺少事实时可以按需查询。实现有问题时，在任务授权范围内修复。计划本身阻碍目标时，先预览修正方案。只有目标负责人可以批准修改受保护的目标。

[模型路由](plugins/pyramid-task/references/model-routing.md) · [纠正计划](plugins/pyramid-task/references/corrective-planning.md) · [测试证据](plugins/pyramid-task/references/development-harness.md) · [既有系统](plugins/pyramid-task/references/brownfield-assurance.md)

</details>

[系统架构](docs/architecture.md) · [独立 Skill 安装](docs/standalone-skill.zh-CN.md) · [运行时与测试](docs/runtime-navigation.md) · [参与贡献](CONTRIBUTING.md) · [版本历史](CHANGELOG.md) · [MIT 许可证](LICENSE)
