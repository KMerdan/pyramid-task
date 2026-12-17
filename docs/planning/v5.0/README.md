# 5.0 dev · 缩短当前交付的验收路径

基线为 v4.6.0（14d1368）。旧 5.0 保持冻结在 archive/old-5.0。保留 V3 台账、生命周期、独立审核和正式关闭条件。反馈窗口有重叠，不能将失败次数等同于独立缺陷数。

## 本轮的两个 P0

1. 验收可见性。以当前项目的当前 Intent 为边界，复用 Observer、audit-readiness、已有 Check 诊断、任务阻塞和关闭条件。默认查看当前焦点，也能指定一个主路径节点。区分已记录通过、当前证据有效、审核前提和可关闭。显示尚能推进的任务、缺失事实和恢复动作。没有明确分类的数据保持未知。验收覆盖缺证、实现失败、外部等待、未分类、通过后证据失效、暂停和关闭。
2. 减少重复验证。对焦点的每项证据调用现有 harness 校验，展示可复用 RUN、需刷新、待采集、前提阻塞或无法判定。绑定检查沿用 4.6 的生产者合同、输入、环境、观察和文件校验。缺少历史不能推断以前未执行。禁止从有效 RUN 自动推出审核通过。继续使用现有 refresh_inspection_ids、proof-analysis、harness --explain 和提交时复核。验收覆盖共享和独立输入、证据损坏、旧计划、重复查询及变更后的再提交。

共同约束为只读查询、无模型启动、无新缓存、无新台账。按现有 schema 和测试验证。先完成两项，再按[预登记协议](../../../benchmarks/acceptance/protocol.md)对比 4.6。任何错误复用、漏放、隐式写入或降低验收标准均阻止推广。区别减少查询和减少检查，报告负结果。

## 本轮范围与取舍

- P1 保留同一协调者、两个并发子代理的默认预算。显式 max-agents 含协调者，默认 3。沿用 wave、资源声明、工作区隔离和审核契约。宿主实际容量需另行核对。暂缓动态调度引擎和默认并行审核。
- P2 的耗时汇总、外部等待统计和估时均未纳入本轮。
- 排除跨项目汇总、历史 Intent 完成率、自动 Advisor、默认 Memory 和递归重规划。复用 history 追溯原因。
- [审核及返工实验](../../../benchmarks/gate_delivery/host-and-rework.md)未观察到集中提示改善质量或轮数，恢复 4.6 审核提示。保留[证据复用实验](../../../benchmarks/pipeline/README.md)与[并发实验](../../../benchmarks/dispatch/README.md)的适用边界。5.0 dev 未发布。

## 当前开发版

5.0.0-dev.1 已收敛，尚未发布。[版本说明](../../releases/5.0.0-dev.1.md)列出了与稳定版的差异、使用条件和切换注意事项。

两项 P0 已实现并完成[两轮配对验证](../../../benchmarks/acceptance/README.md)。在本工作区传入已有项目根目录和真实节点编号。

```sh
python3 plugins/pyramid-task/scripts/pyramid.py inspect --project "$ROOT" --status
python3 plugins/pyramid-task/scripts/pyramid.py inspect --project "$ROOT" --status "$NODE" --json
python3 plugins/pyramid-task/scripts/pyramid.py inspect --project "$ROOT" --status "$NODE" --full --json
```

默认焦点按 Observer 展示次序确定，不代表唯一执行路径。一个已记录通过的 Gate 仍可能因输入变化阻止关闭。指定节点时默认返回 pyramid-node-status-v1，复用 readiness-summary 与 harness，仅显示该节点的审核、执行、验证、诊断和证据。需要全项目上下文或完整验收标准时追加 --full，恢复 pyramid-status-v1。关闭或归档后默认查询只读回顾。单项审核前提仍可直接查 audit-readiness。

- 看 focus.blockers、closure_blockers、holds 和 diagnoses，分别了解审核前提、关闭条件、任务记录和失败检查。先满足 missing、resume，再按 action 显式复核。未知原因保留原文，不从自由文本推断模型故障。无历史时不声称已完成。
- 看 evidence。reuse 表示本次校验有可用观察，audited_runs 仅列匹配生产者已通过审核的 RUN。核对覆盖范围和独立性后才能引用。父节点首次提交仍需附上证明，审核前提可能提示尚未提交。refresh 表示已有生产者记录未通过当前校验，collect 表示当前记录中找不到有效观察，blocked 表示采集条件不足，unknown 表示缺少候选绑定。
- 需要新采集时用 inspect --harness NODE。拒绝原因可查 inspect --harness NODE --explain，影响范围可查 inspect --proof-analysis NODE。查询不冻结文件，正式提交按原 guard 和证据校验重新检查。保留旧版 readiness、证据合同与项目格式。

## 真实 Agent 交叉验证

[早期会话](../../../benchmarks/agent_delivery/README.md)发现只提供新命令难以改变查询路径。[两轮交叉实验](../../../benchmarks/agent_delivery/crossover/README.md)中，精简节点输出并明确技能指引后，全部 6 个 5.0 会话使用了新入口。共同合格的 5 对累计未缓存输入下降 17.46%，墙钟下降 22.11%。两组均无重复返工。5.0 有 1 次范围外文件残留，严格验收 5/6，暂不视为通过质量目标。

后续两次验证独立统计。它们都以当时的 5.0 开发版为对照，不能替代与 4.6 的对比。

- [提交前范围检查](../../../benchmarks/agent_delivery/scope/README.md)将两次有残留的提交拦在正式验证之前，两组仍然都要清理并重提。常规场景未观察到稳定提速。
- [宿主临时输出隔离](../../../benchmarks/agent_delivery/scratch/README.md)让延迟写入场景的额外重提从 2 次降到 0 次。12 次交付都通过复验。同步写入的两对隔离组均更慢。样本只覆盖可控的构建环境，不能推断所有项目都能降低耗时或 Token。

## 使用边界

- 单个任务独占一个有界项目时，可在改动前执行 `take --scope-check`，提交时配对使用 `update --status implemented --scope-check`。保持结果 JSON 在项目外。Git 项目须忽略 `.pyramid/local-v1/`。多任务共用集成根目录时，按补丁分别核对。参见[范围检查](../../../plugins/pyramid-task/references/submission-scope.md)。
- 宿主可将可丢弃的构建副产物写到项目外的专属目录。只有确认交接、独占、身份及内容且所有使用者已退出时才允许回收。中断或遇到未知文件时保留现场。参见[资源契约](../../../plugins/pyramid-task/references/resource-claims.md)。
- 保留 4.6 的 V3 台账及独立审核条件。切换版本前先处理未完成的范围检查和临时资源，4.6 不执行新增的范围核对。
