# ![Pyramid Task](docs/readme/cover.zh-CN.svg)

[日本語](README.md) · **简体中文** · [English](README.en.md) · [![CI](https://github.com/KMerdan/pyramid-task/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/KMerdan/pyramid-task/actions/workflows/ci.yml) · Python 3.10+ · [Apache-2.0](LICENSE)

**Pyramid Task 是 Codex 和 Claude Code 的规划与验证插件。** 从用户想做的事出发，反推出要完成的任务，再把各项改动合起来验证。换个会话，也能看清哪些行为已经测过，哪些还需要确认。

[工作原理](#金字塔如何运作) · [安装](#安装) · [第一条指令](#第一条指令) · [系统架构](#系统架构) · [配套工具](#配套工具)

## 金字塔如何运作

用户上传了一份包含 100 位联系人的 CSV 文件，导入到一半时断网了。再传一次同一个文件，会不会有人被漏掉，或者被存了两遍？

**从上往下规划。** 把用户的目标放在塔尖，找出能演示给用户看的成果，再拆出支撑每项成果的具体任务。

| 层次 | 要回答的问题 | CSV 导入示例 |
| --- | --- | --- |
| 目标 | 用户想做什么？ | 导入中断后，可以放心重传同一个文件。 |
| 成果 | 怎样才算做到了？ | 已保存的联系人不会重复，剩余联系人一个也不少。 |
| 任务 | 需要实现和测试什么？ | 根据联系人 ID 识别已保存的行，编写中断后重试的测试。 |

**从下往上验证。** 各项改动分别通过检查后，还要放在一起试。保存第 50 行后立即中断导入，重传同一个文件，把存下来的 ID 和原始 CSV 逐个比对。

> **总数是 100，也可能少了一个人。** 如果 ID `050` 出现两次，`051` 一次都没出现，测试就失败。独立复核者要确认原来的 100 个 ID 都在，而且每个只出现一次。

## 安装

需要 Python 3.10 或更高版本。按你使用的工具执行对应命令，然后在项目中开启新会话。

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

## 第一条指令

项目里还没有 Pyramid 计划时，可以把这段话发给编程助手。

```text
用 pyramid-task:create 规划一个中途中断后可以重试的 CSV 导入功能。
重传同一个文件后，每个联系人 ID 都必须恰好对应一条记录。
告诉我现在可以先做哪项任务，以及怎样验证中断后的重试。
```

确认计划后，告诉助手：“认领一项现在能做的任务，完成改动，记录你跑过的测试。” 依赖关系决定哪项任务可以先开始。即使每项改动单独测都能通过，只要重试时还有重复记录，目标就没有达成。

**想在新会话里继续？** 打开同一个项目，先查上次的交接记录。

> 用 pyramid-task:inspect 查看上次交接。哪些操作已经测过，哪些还需要验证？

<details>
<summary>不安装插件，先试跑本地示例</summary>

准备好 Git、Python 和 POSIX shell。仓库自带的故障恢复示例只创建临时项目，整个过程无需调用模型。

```sh
git clone https://github.com/KMerdan/pyramid-task.git
cd pyramid-task
demo="$(mktemp -d)"
pyr=plugins/pyramid-task/scripts/pyramid.py
python3 "$pyr" create --project "$demo" --actor demo \
  --plan plugins/pyramid-task/assets/example-plan.json >/dev/null
python3 "$pyr" inspect --project "$demo" --summary
python3 "$pyr" visualize --project "$demo" --output "$demo/report.html"
echo "$demo/report.html"
```

`ready` 应该只列出 `RESEARCH-101`。在浏览器打开最后输出的 HTML 文件，就能看到其他任务在等什么。

</details>

## 系统架构

![助手汇报改动和测试，Python CLI 校验并保存项目记录，再根据记录生成进度视图。](docs/readme/architecture.zh-CN.svg)

助手提出计划和验证方法。Python CLI 检查依赖关系，把计划、负责人、测试结果和交接记录保存在项目的 `.pyramid/` 目录。下次打开项目时，仍能从一项具体任务追溯到它所支撑的目标。

[进度界面](docs/images/pyramid-task-map.png) · [交互演示](https://kmerdan.github.io/pyramid-task/#walkthrough) · [如何规划成果](plugins/pyramid-task/references/demonstrable-increments.md) · [如何验证](plugins/pyramid-task/references/development-harness.md)

## 配套工具

Pyramid Task 可以独立完成从规划到验收的流程。需要团队分工或实时查看进度时，可以按需添加以下工具。

![Crew 协调分工，Monitor 读取项目记录，并把结果提供给 Orca 侧栏。](docs/readme/together.zh-CN.svg)

- [Pyramid Crew for Orca](https://github.com/KMerdan/pyramid-crew-orca) 把实现和复核分给不同的助手。
- [Pyramid Monitor](https://github.com/KMerdan/pyramid-monitor) 按已登记的工作树汇总进度，生成周报。
- [Pyramid Monitor for Orca](https://github.com/KMerdan/pyramid-monitor-orca) 从 Monitor 读取当前工作树的数据，在 Orca 侧栏展示。

---

[技能列表](plugins/pyramid-task/skills/) · [设计文档](docs/architecture.md) · [参与贡献](CONTRIBUTING.md) · [变更记录](CHANGELOG.md) · [发布版本](https://github.com/KMerdan/pyramid-task/releases)
