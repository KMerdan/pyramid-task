# 5.0 dev · 并行交付与验收

基线为 v4.6.0 (14d1368)，旧 5.0 自适应规划试验冻结在 archive/old-5.0。禁止合入旧分支。保留 V3、按需 knowledge、纠正式 replan、资源占用与存储恢复。无默认 Memory、自动 Advisor、递归重规划或迁移。

## 从反馈到实施

两份报告的观察窗口重叠。198 次审核中 16 次失败，11 次集中在一个任务，约 45 分钟包含修复时间。无法推断这些失败在首轮均可见。根台账的零事件不能代表所有项目。评价使用批准与正式验收保持独立。

1. P0 用 inspect --status 看单根当前 intent。复用 4.6 的 runtime_snapshot、Observer 阶段、audit-readiness、诊断和 closure_ready。区分记录通过、可审核、可关闭和实际部署。Gate 通过后仍检查 outcome。原审核契约只有 passed / failed，前提未满足时保留诊断和恢复条件。技术判断由 Check 完成。
2. P0 同一轮覆盖独立可见问题。先测试自动 Check 提示，再单独测试手动审核和真实返工。修复引入和修复后才可见的问题另计。无新事实不循环重试。按 4.6 corrective-planning 处理结构性冲突。
3. P0 后续以明确根列表汇总 lifecycle、history 和归档，标识错误、缺失、重复及历史范围。存储包按需读取，不自动恢复。P1 用 harness --explain、proof-analysis 和 refresh_inspection_ids 对照候选。不同候选重验相关输入，缺历史不推测复用。已记录 failure_class 先补事实再显式 audit，普通中断才用 models pending-checks。状态查询不派发模型。
4. P2 量起点到 Gate、outcome 和关闭的墙钟时间，另列未完成、重开及外部等待。按真实并发、任务类型和阶段回测 P50/P80。历史不足、无期限等待、缺少共同完成定义均显示未知。不能用实现中位数乘任务数。

## 并行路线

独立回归可在设备等待期间继续。对同一候选的停止、重连和结果一致性可分别收集观察，汇合后仍由一个指定 Check 判决。独占设备、重叠写入、输入不明或无隔离环境时串行。不要移动真实依赖或弱化联合 Gate。

- 任务间沿用同 wave 的 parallel-ready、orchestrate、独立 worktree 和 resource claims。协调者独占台账写入，按 guard 逐项整合。跨批次滚动仅做离线回放，先验证共享刷新、在途资源和 join。
- 任务内优先复用有效 RUN 和隔离的普通测试进程。只在已领取的父任务上用剩余槽位派只读 helper-job-v1，冻结候选并在 implemented 前汇合。校验快照、权限、实际变更和 helper-result-v1。超时或不一致保持未决，不重复启动未知状态的写任务。模型策略、receipt 和独立审核保持生效。
- 分开验证宿主原生线程与正式模型派发。Codex Desktop、CLI、Claude Code 各自先测只读零派发和明确双代理正对照，再比较自然请求、显式 Skill、强化派发指令、入口路由。记录实际加载路径、子线程、工作重叠和回收。看不到的记未知。不得从描述推定已派发。
- 单节点反复失败不会因并发 pending_checks 获益。先量多节点就绪密度，再单独比较并发 1 和 2，保留节点锁、绑定复核、稳定顺序和逐项恢复。

## 首次 A/B 预案

A 直接读 v4.6.0 的 automatic-check.md，B 读工作区候选。四个合成观察包采用 AB、BA 交替，独立无工具会话。比较行为缺陷召回、误报、未满足前提分类、错误放行、输出有效性、墙钟与 token。先验证集中审核，避免同时改变并发度。探索性小样本不能证明节省时间。若同等覆盖而成本更高，不默认推广。下一轮在同一基线分别增加隔离测试并行和宿主 Helper，记录端到端完成率、候选失效、返工、费用、墙钟区间并集和资源回收。任何越权、漏放或重复写入均阻止推广。

## 开发版使用与实测进度

在新工作区运行。ROOT 指向一个已有的 V3 项目。以下查询不启动 Worker。

```sh
python3 plugins/pyramid-task/scripts/pyramid.py inspect --project ROOT --status
python3 plugins/pyramid-task/scripts/pyramid.py inspect --project ROOT --status --max-agents 2 --full --json
```

已实现当前 intent 的文本及 JSON 视图。默认每类最多展示八条，焦点审核沿用 readiness-summary 截断规则。焦点依据 Observer 的展示顺序，不能推断唯一执行顺序。验收条件和所需证据是合同要求，不能推断已经缺失。可执行节点计数包含审核节点。建议分组使用显式容量或 parallel-ready 默认值 4，包含协调者，不探测实际宿主容量或资源占用。领取前须按原流程重新核对资源。

[第一轮配对结果](../../../benchmarks/gate_delivery/README.md)覆盖自动审核指令及普通进程并发。手动审核、宿主委派、跨根汇总、正式 Check 并发和 ETA 仍待独立验证。本开发版不修改已安装插件或已发布的 4.6.0。
