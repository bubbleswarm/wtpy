# Python 3.14 GA / HFT 优化器独立审查报告（第四轮 / Linux 根因修复复审）

审查对象：wtpy/apps/WtCtaGAOptimizer.py、wtpy/apps/WtHftOptimizer.py（SA5 第四轮：Pool 改为显式 process map、WT_GA/WT_HFT_START_METHOD、HFT 清理避免掩盖异常），两套测试包：生产 tests/optimizer_ga_hft 与独立 tests/optimizer_ga_hft_review。

方式：只读审查生产代码；本地与远程测试都实际执行；远程使用 Tabby 内置 MCP（127.0.0.1:3001）直连 ryzen 会话，在全新的隔离目录 ~/wt-validation/ga-hft-review-final-20261129T1640Z 内运行，未安装任何包、未 sudo、未 pkill、未修改他人目录（旧 fix 目录只做只读拷贝）。

## 0. 最终数字（本轮实测）

| 环境 | 生产 tests/optimizer_ga_hft | 独立 tests/optimizer_ga_hft_review | forkserver 聚焦 |
| --- | --- | --- | --- |
| Windows（本机 .venv, CPython 3.14.6） | 42 passed + 2 skipped（82.7s） | 43 passed + 1 skipped（148.2s） | 由 skipped 覆盖（Windows 无 forkserver） |
| Linux ryzen（Python 3.14.10, venv-0621z） | 44 passed（22.96s） | 44 passed（40.05s） | 生产 2 passed；review 1 passed |

两侧均 0 failed；Windows 的 3 个 skip 全是“平台无 forkserver”的条件跳过，Linux 上同样的用例实际执行并通过。
之前（第三轮）唯一的概率性失败 test_run_ga_optimizer_after_go_keeps_writing_the_shared_cache 已被修复：现在的实现新增可变参数 k3（进入策略名 → 第二轮 key 必与第一轮不相交），我隔离重复 8 次 8/8 通过，本轮 3 次全量生产套件也全绿。

远程环境事实（只读核实）：ryzen 主机 Linux 6.8.0、8 核、1.3T 可用；venv-0621z 提供 CPython 3.14.10 + deap 1.4 + pandas 3.1.1 + numpy 2.5.5；PYTHONPATH 指向隔离目录的 src，原生库随该目录 build/ 提供。

## 1. 显式 process map 的正确性（本轮重点）

实现（WtCtaGAOptimizer.py）：
- _spawn_context() 按 WT_GA_START_METHOD（默认 spawn）取上下文并按方法名缓存（:67-82）；HFT 侧对称提供 WT_HFT_START_METHOD（WtHftOptimizer.py:38-53）。
- _process_map(context, func, iterable, workers)（:124-194）：一次评估起一个子进程，最多 workers 个并发；结果按输入下标回填；子进程异常原样重抛并附 notes；子进程无消息退出显式抛 RuntimeError；finally 回收剩余子进程。
- run_ga_optimizer 用 functools.partial(_process_map, context, workers=worker_num) 注册 toolbox.map（:809-817），不再使用 Pool。

我用 8 个独立用例逐条验证（tests/optimizer_ga_hft_review/test_review_ga_process_map.py）：

| 断言 | 结果 |
| --- | --- |
| 结果顺序与输入一致，即使完成顺序相反（slow/fast/middle 完成乱序） | 通过 |
| 一次评估一个进程：4 个 item 得到 4 个互不相同的 pid，且都不等于父进程 pid | 通过 |
| 并发上限 = workers：时间线解析出的峰值并发恰为 2（workers=2，4×0.35s，总耗时 >= 两波） | 通过 |
| 子进程异常：父进程抛回原异常（ValueError），__notes__ 含“子进程 traceback”与子函数名，且所有子进程被回收 | 通过 |
| 子进程无消息退出（os._exit(3)）：父进程抛 RuntimeError 且消息含“遗传算法工作进程异常退出，exitcode=3”，不挂死 | 通过 |
| 空输入返回 []；workers=0 时按 1 处理 | 通过 |
| forkserver 上下文下同一 map 正常工作（Linux 实际执行；Windows 条件跳过） | 通过 |
| 不可 pickle 的子进程异常：退化为 RuntimeError exitcode=1（见 §3.1，已知限制） | 通过（固化现状） |

fail-fast 与清理语义：出错时 error 置位 → break → finally 对 running 中每个 task 关管道、terminate、join(5) → raise error；与旧 Pool 相比，不会再出现“第二次 map 丢任务/父进程挂死”。第一轮的 HFT fail-fast/大结果/traceback 契约在本轮回归全部通过。

## 2. HFT 侧同步修复

- _spawn_context 支持 WT_HFT_START_METHOD（:38-53）。
- _kill 改为无超时 join（:297-312），注释说明 POSIX 下带超时的 Process.join 内部会走 multiprocessing.connection.wait，若外部把该函数替换成抛错，清理动作会反过来掩盖原始异常；close/terminate 同样改为无超时 join（:367-391）。
- 新增 _cleanup_task_quietly（:401+）：清理阶段异常只忽略，不掩盖正在传播的原始异常。
- 回归：test_wait_failure_reaps_workers_and_raises（wait 被 patch 成抛 OSError 时必须抛“等待优化器子进程失败”且子进程全回收）、test_go_documents_the_cta_fast_path、真实 tick 84,339 tick/2 成交/指标恒等式/可重复 —— 全部继续通过；远程 forkserver 聚焦 2 项生产 + 1 项 review 通过。

## 3. 仍存在的问题（均为低级别；无真实失败）

### 3.1 GA 的 map 子进程入口没有 error_text 兜底（诊断降级）

_map_child_entry 在异常分支只有 conn.send(("error", ...))，失败时 except: pass（:90-94），随后 re-raise 让子进程以 exitcode=1 退出；父进程因此只看到 RuntimeError("遗传算法工作进程异常退出，exitcode=1")，原始异常文本丢失。HFT 的 _child_entry 保留了 error_text 兜底（WtHftOptimizer.py:170-175），GA 侧没有。
证据：test_unpicklable_child_exception_degrades_to_exitcode_error（用 args 含 lambda 的 ValueError 触发）。建议照 HFT 补 error_text 分支，把 str(error)+traceback 发回去。

### 3.2 起进程失败时管道句柄未纳入清理

内层 while 里先 context.Pipe 再 Process/start，若 start() 抛错（pickle 失败等），这对 conn 还没进 running，finally 不会关它。句柄会被 GC 回收，但在高频场景属于小泄漏。建议 try/except 包住 Pipe+start，失败时立即 close 两个 conn。

### 3.3 收到结果后只 join(5) 不兜底 terminate

正常路径收完消息后 proc.join(5)；若子进程 5s 内仍未退出，代码既不 terminate 也不记录，可能留下一个存活子进程。建议 join(5) 后若仍 is_alive() 则 terminate+join 并记一条 warning。

### 3.4 没有看门狗

_receive_child_message 用 conn.poll(None)（:115），任何子进程在原生引擎里挂死都会让整轮 map 无限等待（与旧 Pool 相同）。若要彻底消除挂死风险，可加可选的 per-task timeout。

### 3.5 FIFO 收集导致的吞吐偏斜（非缺陷）

父进程按启动顺序等待（running.pop(0)），所以第 1 个 item 慢会推迟收集已完成的其他结果；不会死锁（父进程始终先读管道再 join），只是吞吐次优。若在意，可改成 connection.wait 多路等待。

### 3.6 HFT _kill 用无超时 join 的代价

这是为避免“外部 patch connection.wait 掩盖原始异常”而做的取舍；代价是被 terminate 后仍不可中断的原生子进程会让 _kill 挂住。建议在注释基础上再加一层保护（例如第二次 join 前 kill，或可配置超时）。

### 3.7 上一轮遗留的其它低级别项（未变化）

外部传入普通 dict 不会被转换成 proxy；go(interval=...) 无效、running_worker 只减不加；绩效口径的 profit==0 计亏损、年化 244 vs 240、maxdd+0.1；GA 空缓存裸 IndexError；真实 tick 数据仅 CFFEX.IF.HOT 20210104–06（his/ticks 需自行铺设）。

## 4. 本轮验证覆盖与未覆盖

已覆盖（本机 + ryzen 隔离目录，均为当前工作区代码 + 我自己的 review 测试）：
- 两套测试在 spawn（Windows/Linux）下的全量结果；
- Linux 下生产 44 项 + review 44 项全绿；
- forkserver 聚焦：生产 2 项（GA/HFT 各一）、review 1 项（_process_map under forkserver）。

未覆盖（明确不声称）：
- forkserver 下的**全量** 44 项（只跑了聚焦子集）；
- 其它主机/发行版、以及 fork 启动方式（代码只按环境变量取 context，fork 未专门验证）；
- 整库其它测试组（见 §5）。

## 5. 能否最终整库验收

单条 pytest tests/ 仍然**不能**（与第三轮一致）：
- tests/analytics 在非顶层 conftest 声明 pytest_plugins → collection error；
- tests/integration/abi/test_ctypes_layout.py 与 tests/abi/ 同名模块冲突 → collection error；
- docker_runtime（136 项）需要 Docker/Linux 容器运行时，Windows 本机不可；
- datahelper（116 项）依赖 tqsdk/baostock/tushare/rqdata 等外部数据源与凭据。

可以按仓库既有分组验收，且本轮已把 optimizer 两组在 Windows 与 Linux 都跑通：
- 必跑且已绿：tests/optimizer_ga_hft（Win 42+2skip / Linux 44）、tests/optimizer_ga_hft_review（Win 43+1skip / Linux 44）、tests/optimizer_cta、tests/optimizer_cta_review、tests/analytics、tests/abi、tests/monitor、tests/monitor_auth、tests/integration 子集；
- 需环境：docker_runtime、datahelper。
结论：**GA/HFT 两个优化器可以判定为最终可验收（双平台、双套件、forkserver 聚焦）；“整库一条命令验收”仍不可用，需要先修两个 collection 问题并为 docker_runtime/datahelper 设 marker/CI 分组。**

## 6. 建议优先级

1. §3.1 给 GA map 补 error_text 兜底（唯一会丢失诊断信息的残留）。
2. §3.2/3.3 起进程失败与收结果后的句柄/进程兜底。
3. §3.4 可选 per-task timeout（挂死防线）；§3.5 如在意吞吐再改多路等待。
4. 修两个 collection 问题 + marker 分组，达成“整库一条命令”。
5. 若要把结论推广到 fork 启动方式，再补一轮 fork 下全量验证。

## 7. 远程操作记录（可复现）

- 会话：Tabby MCP http://127.0.0.1:3001，sessionId cefff3a3-2c3c-4e28-a0ec-34bbd443d76f（标题 ryzen，SSH 已连接）。
- 隔离目录：/home/ubuntu/wt-validation/ga-hft-review-final-20261129T1640Z（new），其 src 由只读拷贝 ga-hft-fix-20261129T072725Z/src 得到，再解包本地当前工作区的 overlay（生产改动文件 + 两套测试）。
- 运行方式：PYTHONPATH=<new>/src；python 用 ~/wt-validation/venv-0621z/bin/python；命令 pytest ... -q -p no:cacheprovider --timeout=1200；forkserver 聚焦用 WT_GA_START_METHOD/WT_HFT_START_METHOD=forkserver 加 -k forkserver。
- 未安装包、未 sudo、未 pkill、未改动生产文件或他人目录。
