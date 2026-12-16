# 如何复核实验

在本目录使用 Python 3.12 和支持窗口函数的 SQLite。无需调用模型即可复核已保存的交付物。

```sh
python3 -B -m unittest
python3 -B score.py
python3 -B project.py /path/to/jobs.db results/one/A.json dashboard > dashboard.csv
python3 -B project.py /path/to/jobs.db results/one/A.json escalations > escalations.csv
```

数据库需要包含 [project.py](project.py) 中定义的 jobs 和 receipts 两个表。生产数据无需参与实验。通过只读连接创建临时视图，使用独立 Python 参考实现核查行值、空值和重复次数。开发数据为 90、37 个任务，隐藏数据为 0、1、213、517 个任务，CSV 联调另用 121 个任务。回执包含乱序、并列时间戳、重复、Unicode、空字符串、引号和换行。检查范围不含性能、维护性和安全审计。

## 重新调用宿主

以下操作会消耗模型额度并在本机保存普通 Codex 会话。始终使用新目录，避免覆盖记录。要求可用原生子代理、CODEX_THREAD_ID 和本机各线程 rollout 的 token_count。保留本机日志供复核，不将原始日志加入版本控制。

```sh
out=$(mktemp -d)
python3 -B run.py "$out/one" BEADC
python3 -B run.py "$out/two" CDAEB
python3 -B score.py "$out/one" "$out/two"
```

- run.py 只向工作目录复制 slot.py。每次提交返回下一项任务或同一项的检查错误。调度和验收在宿主外的同一 Python 进程执行。任务间没有文件冲突和人工等待。按依赖派发，空闲时按槽号优先。B/C 组有批次屏障，所有组初始均有注册屏障。
- 事件含相对秒数、动作、槽号、任务名。score.py 重放派发顺序、依赖、槽位占用、批次屏障、开发检查、隐藏验收和 CSV 集成。并发按所有领取至通过区间的时长之和除以开发段时长计算，包含工具与队列时间。
- 运行时按宿主原生 spawn_agent 成功事件核对线程和登记身份。只在现场核对身份，离线复核依赖保存的核对结果。thread_usage 按主线程、派生顺序排列。usage 是顶层统计，与主线程相符，不能再加一次。输出已含推理用量。附加字段 session_offsets 是每个实验线程首条本机会话记录相对主线程首条记录的秒数，model 和 effort 取各线程 turn_context。它们由实验结束后的日志复核补录。相对时间只表示记录出现时间，不能直接当作模型启动用时。
- 预检中 B 用时 50.30 秒，traffic 被拒两次后通过。E 在 49.96 秒结束，traffic 连续四次被拒。复现发现 SQLite 可能把上游视图的隐式扫描登记到消费视图，空列名触发误拒。修正后保留具名列检查，并新增回归测试。预检没有逐线程完整用量，独立于正式两轮。
