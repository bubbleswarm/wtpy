# Python 3.14 · CTA 优化器 spawn 改造独立审查报告

| 项 | 内容 |
| --- | --- |
| 审查对象 | `wtpy/apps/WtCtaOptimizer.py`（工作区改动，未提交）+ `tests/optimizer_cta` + 本次新增的 `tests/optimizer_cta_review` |
| 审查方式 | 只读静态审查 + 独立复跑 + 独立测试（不修改生产代码） |
| 环境 | Windows，`D:/code/wtpy/.venv/Scripts/python.exe` = **Python 3.14.6**，pytest 9.2.0 |
| 轮次 | 第 1 轮：初版 spawn 改造；**第 2 轮：SA4 修复空 worker 与 fail-fast 后复审** |
| 结论 | 无 P0/P1；第 1 轮的两项 P2 均已修复且有独立证据。剩余为 P3 级注记与既有缺陷 |

## 0. 第 2 轮复审变化（本次更新）

| 第 1 轮问题 | 现状 | 证据 |
| --- | --- | --- |
| P2-1 空参数 worker（`worker_num > 组数` 白建引擎） | **已修复** | 新增 `build_worker_batches`(:227)：`worker_cnt = min(worker_num, total_size)`，`base = total//cnt`、`extra = total%cnt` 依次 +1 均分；`go()`:659 依据该结果建进程。2 组 / 8 worker 实测 **2 个进程、分片 [1,1]**，无空参数进程 |
| P2-2 无 fail-fast（一个 worker 崩溃后其余跑完才报错） | **已修复** | `__wait_workers__`(:597) 一旦发现非零退出立即对每个在跑 sibling 调 `__stop_worker__`(:577) 再 `break`；`__stop_worker__` = `terminate()` → `join(10)` → `kill()` 兜底 → `join()`；`finally`(:635) 再兜底一次。实测 30 s / 60 s 的 busy sibling 在 **< 15 s** 内被终止，无残留子进程 |
| P3-2 `worker_num=0` 触发 `ZeroDivisionError` | **已修复**（worker_num 部分） | `go()`:649 在 `__gen_tasks__`（即写 marker）与 `Manager()` **之前**抛 `ValueError("worker_num必须为正整数...")`；`build_worker_batches`:235 同样拒绝。实测不产生 marker/CSV/子进程 |

第 2 轮复跑：`tests/optimizer_cta` **32 passed in 43.86s**；`tests/optimizer_cta_review` **34 passed in 45.13s**（均为 `.venv/Scripts/python.exe` + `-p no:cacheprovider`）。**Linux/macOS 的 spawn 与 forkserver 仍未实测，本轮不改变该结论。**

## 1. 结论摘要（第 2 轮）

| 核查项 | 结论 | 关键证据 |
| --- | --- | --- |
| 显式 spawn context 贯穿 Manager/Process | **成立** | `go()` 只调用一次 `get_optimizer_mp_context()`，Manager 与 Process 均取自该 context；子进程自报 `get_start_method()=="spawn"`、`pid` 互异且 ≠ 父；AST 证明全模块无全局 `Process/Manager/Pool`、无 `set_start_method` |
| payload 无 `self`/策略类/native wrapper | **成立** | 递归白名单只有 str/int/float/bool/dict/list/tuple + Manager 代理；`strategy_ref == {"module":"DualThrust","qualname":"StraDualThrust"}`；payload 无 `strategy_type` 键、无 `__self__` |
| 模块级 worker/策略 import 可靠 | **成立** | `run_task_group` 模块级、`co_freevars == ()`；子进程侧 `load_strategy` 成功；审查自有模块 `review_stra.ReviewDualThrust` 真实跑通 |
| 公开 API/返回/notify 兼容 | **兼容**（3 处行为变化，见 §5） | `start_task_group` 仅尾部新增 `strategy_ref`；`go/config_backtest_env/config_backtest_time/set_strategy` 签名不变；notifier 三回调实参数与 `progress==done*100/total` 由测试固定 |
| 异常传播/terminate-join-kill/shutdown | **无泄漏 + fail-fast** | 8 条失败路径均无残留 `Worker[*]`/`SyncManager`，`counter` 结束后失效；busy sibling 被主动终止而非等待 |
| 重复运行 / `worker_num > 组数` | **正确且经济** | 同实例两次 `go()` 结果一致；2 组 / 8 worker → 2 进程、分片 [1,1]；分片在 `total` 与 `worker_num` 全组合下 `sum == total` 且无 0 分片 |
| marker/summary CSV 语义 | **与旧实现一致**（含既有 quirk） | marker 键 == CSV `name` 列；UTF-8-BOM；首列无名索引；`outputs_bt/<name>/summary.json` 数值一致；失败运行留下 marker 但不产出 CSV |

## 2. 审查与复跑

```bash
# 生产者用例（独立复跑）
D:/code/wtpy/.venv/Scripts/python.exe -m pytest tests/optimizer_cta -q -p no:cacheprovider --timeout=600
# 32 passed in 43.86s

# 本次独立用例
D:/code/wtpy/.venv/Scripts/python.exe -m pytest tests/optimizer_cta_review -q -p no:cacheprovider --timeout=300
# 34 passed in 45.13s
```

两套用例都只有解释器噪声告警：`<frozen site>:101: RuntimeWarning: Unexpected value in sys.prefix, expected D:\code\wtpy\.venv, got D:\code\wtpy\..venv`（与本改动无关）。

**仅 Windows/CPython 3.14.6 实测；Linux/macOS 的 `spawn` 与 `forkserver` 未验证**，相应判断仅为静态审查结论。

## 3. 逐项核查证据

### 3.1 spawn 上下文

- `WORKER_START_METHOD = "spawn"`；`get_optimizer_mp_context()` → `multiprocessing.get_context(WORKER_START_METHOD)`。
- `go()` 取一次 context，`manager = mp_context.Manager()`、`p = mp_context.Process(...)` 均绑定同一 context，没有回落到全局默认。
- 独立测试 `test_context_is_spawn_for_manager_and_process`：包装工厂记录到 **恰好 1 次**调用，`start_method=="spawn"`、`context.Process.__name__=="SpawnProcess"`；子进程回写 `start_method=="spawn"`、pid 与父不同、各 worker 互不相同。
- `test_source_has_no_global_process_or_manager_constructor`：AST 确认无 `multiprocessing/mp.Process|Manager|Pool` 调用，也无 `set_start_method`。

### 3.2 payload 纯净性

`build_task_group_payload` 生成 `group_name/env_params/params/counter/capital/rf/period/strategy_ref/cpp_stra_module/cpp_stra_type/errors`。递归白名单遍历无违规对象；`"strategy_type" not in restored`；策略类只以 `{"module","qualname"}` 出现，子进程内由 `load_strategy` 重新导入。`build_strategy_reference` 对不可导入的类提前抛中文 `ValueError`，发生在任何进程启动之前。

### 3.3 模块级 worker / 策略导入

`run_task_group` 模块级、可按引用 pickle，子进程经 spawn 准备数据中的 `sys.path` 重新 import 目标模块与策略模块；独立测试用**审查自有模块**跑通真实回测，证明不依赖 `demos/Strategies` 恰好在路径上。

**陷阱（非缺陷）**：`wtpy/apps/__init__.py` 用类覆盖了同名子模块属性，`import wtpy.apps.WtCtaOptimizer as m` 得到的是**类**而非模块（`m.mq` 直接 AttributeError）；测试/工具须用 `importlib.import_module(...)`。

### 3.4 公开 API / 返回结果 / notifier

- `start_task_group` 前 3 位参数仍是 `env_params, gpName, params`，末尾新增 `strategy_ref`；旧 7 位置参数与新关键字调用都能 `bind`。
- `go()` 仍是 `__gen_tasks__` → `on_start(len(tasks))` → 轮询 `on_state(total_size, done, done*100/total, ms)` → 成功尾部 `on_stop(total_size, ms)`。
- `test_notifier_lifecycle_contract`：顺序 start→state*→stop，`started==2`、`stopped[0]==2`、每个 state 的 `progress == done*100/2`、最后一次 `done==2`。
- 返回值仍是 `None`（结果落在 marker JSON / CSV / `outputs_bt/`）。

### 3.5 异常传播与资源回收（含 fail-fast）

`go()` 的 `try` 覆盖进程创建与等待，`finally` 对每个进程 `__stop_worker__`（terminate → join(10) → kill 兜底 → join）后 `manager.shutdown()`。`__wait_workers__` 自身也有 `try/finally`：notifier 抛错等异常路径同样会终止并回收所有仍存活的 sibling。

| 路径 | 结果 | 证据 |
| --- | --- | --- |
| worker 内异常 | `RuntimeError: 参数优化任务执行失败: Worker[1]异常退出(exitcode=1)` + manager `errors` 明细 | `test_worker_exception_detail_reaches_the_caller` |
| worker 退出码 3 | 同上含 `exitcode=3`；marker 已写、**CSV 不产出** | `test_worker_nonzero_exit_is_reported_and_children_reaped` |
| **fail-fast（30 s busy sibling）** | 崩溃 worker 出现后其余被立即终止，整体 **< 15 s** 返回 | `test_fail_fast_kills_busy_siblings_instead_of_waiting` |
| **fail-fast（60 s busy sibling）** | 结束后 `multiprocessing.active_children()` 为空 | `test_fail_fast_reaps_busy_sibling_leaving_no_child_behind` |
| `on_start` 抛错 | 在 Manager 创建前抛出，无 worker 启动 | `test_notifier_on_start_failure_happens_before_any_process` |
| `on_state` 抛错 | 长跑 worker 被终止、manager 关闭、异常上抛 | `test_notifier_on_state_failure_terminates_workers_and_shuts_manager` |
| `on_stop` 抛错 | 结果发布后上抛 | `test_notifier_on_stop_failure_propagates_after_workers_finished` |
| `worker_num<=0` | `ValueError`，**无 marker/CSV/子进程** | `test_go_rejects_non_positive_worker_num_before_side_effects`（0、-1） |
| 空参数空间 | 不 spawn 进程，marker `{}`、空 CSV、`on_start(0)/on_stop(0)`，无除零 | `test_empty_parameter_space_skips_workers_but_writes_outputs` |

### 3.6 分片与 `worker_num` 边界（新实现）

```python
worker_cnt = min(worker_num, total_size)      # total_size==0 -> []
base_cnt   = total_size // worker_cnt
extra_cnt  = total_size % worker_cnt          # 前 extra_cnt 个进程各 +1
```

- 每个分片 `>= 1`（`total>0` 时），`sum(batches) == total`，分片极差 `<= 1`，进程数 `== min(worker_num,total)`——由 `test_batches_are_balanced_and_never_empty` 在 10 组 `(total,worker_num)` 上固定。
- 不再出现第 1 轮的空参数 worker：2 组 / 8 worker 实测 2 进程、[1,1]；3 组 / 2 worker 为 [2,1]。
- marker 仍在 `__gen_tasks__` 内、**早于**进程启动写出；因此失败运行会留下 marker 而无 CSV（既有顺序，第 2 轮用断言固定）。

### 3.7 marker / summary CSV 语义

`test_marker_and_summary_csv_semantics`（真实引擎、2 组）固定：marker 键集合 == CSV `name` 列、`name` 带 `set_strategy` 前缀（`RV_`）、每条 `outputs_bt/<name>/summary.json` 的 `Sharpe`/`总交易次数` 与 CSV 一致、`utf-8-sig`（BOM `EF BB BF`）、表头首列为空字符串（`to_csv()` 保留无名索引列；`drop(labels=["name"])` 仍注释，属既有行为）。

## 4. 问题清单（第 2 轮）

| 编号 | 级别 | 状态 | 说明 |
| --- | --- | --- | --- |
| P2-1 空参数 worker | 中 | **已解决** | `build_worker_batches` 均分 + `min(worker_num,total)`；无空分片 |
| P2-2 无 fail-fast | 中 | **已解决** | 轮询内立即 terminate/kill sibling；finally 兜底；实测 < 15 s |
| P3-1 | 低 | 未处理 | 每个 spawn 子进程重新 import 模块，顶部 `mq = WtMsgQue()` 立即 `LoadLibrary(...\x64\WtMsgQue.dll)`（实测 `mq._wrapper.api._name`），即使不用 notifier；单次 import 实测 **2.323 s**（含 numpy/pandas）。Windows 既有、Linux 由 fork 变 spawn 后新增成本 |
| P3-2b | 低 | 未处理 | `worker_num` 已校验；但缺 `time_ranges` 时 `__gen_tasks__` 仍 `KeyError`，缺 `strategy_type`（只调 `set_cpp_strategy`）时 `go()` 仍 `AttributeError` |
| P3-3 | 低 | 设计取舍 | `go()` 现在会抛 `RuntimeError`；成功后 `manager.shutdown()` 使 `optimizer.counter` 不可再读（旧实现泄漏 Manager，事后可读） |
| P3-4 | 低 | 未处理 | 失败信息把全部 `errors` 明细拼进一条异常字符串，无条数/长度上限；worker 被强杀（无 Python 异常）时无 traceback，仅有 exitcode |
| P3-5 | 低 | 未处理 | `counter.value += 1` 对 Manager 代理是非原子读-改-写，进度可能少计（不影响 CSV 与分组结果） |
| P3-6 | 低 | 未处理 | 用户 notifier 抛异常会中止整个优化（`on_state` 会终止其余 worker）；失败路径不调用 `on_stop` |
| P3-7 | 低 | 新增注记 | `__stop_worker__` 先 `join(10)` 再 `kill()`：若多个 sibling 都卡在原生库内部，最坏为 10 s × N 的串行等待；当前只有真的卡死才付这个代价 |
| P3-8 | 低 | 既有 | 失败运行会留下 marker 文件（marker 在 spawn 前写出），下游若“见到 marker 就当有结果”会误判 |

## 5. 行为变化（非缺陷，需知悉）

1. **强制 spawn**：不再依赖平台默认启动方式。Linux/macOS 由 `fork` 变 `spawn`——子进程不继承父内存，父脚本顶层代码会在每个 worker 重跑，策略类与 worker 必须可按名字导入。
2. **失败可见化 + fail-fast**：worker 非零退出由“静默”变为 `RuntimeError`，且其余 worker 会被立即终止（第 1 轮是跑完再抛）。
3. **按需建进程**：实际进程数 `min(worker_num, total)`，小网格不再出现空转 worker。
4. **资源回收**：子进程 terminate/join/kill、Manager `shutdown()`；代价是 `counter` 事后失效。
5. **payload 契约**：`start_task_group` 尾部新增 `strategy_ref`，策略类改为模块引用（旧调用方式仍可用）。

## 6. spawn 固有局限（不是本次回归）

- 局部/嵌套策略类无法被子进程导入：现在提前得到明确 `ValueError`。
- 策略定义在 `__main__` 时，只有父脚本能按 `sys.argv[0]` 重新导入才可用（`python -c`/Jupyter 不行）。
- 父脚本顶层无保护的副作用代码会在每个 worker 重复执行，须用 `if __name__ == "__main__":` 保护；`demos/cta_optimizer/runOptmizer.py` 已保护。
- 跨进程只能传可 pickle 的数据：引擎/notifier/native 句柄只能留在父进程。

## 7. 既有缺陷（仅记录，按要求不扩大修复）

1. **`analyze()` 拼写缺陷**：`WtCtaOptimizer.py` 的 `analyze()` 调用 `self.__ayalyze_result__(...)`，该类没有此方法（模块级函数叫 `ayalyze_result`，worker 路径用的是正确拼写），一旦走到该行必抛 `AttributeError`。同名拼写在 `WtCtaGAOptimizer`/`WtHftOptimizer` 中是**类方法**（那边可用），属历史命名混乱。**本次未修**。
2. 两个 demo 的 `analyze` 调用参数名错误：`demos/cta_optimizer/runSummary.py`、`demos/hft_optimizer/runSummary.py` 传 `markerfile=`，签名是 `out_marker_file=` → `TypeError`。
3. `__gen_tasks__` 的 `order_by_field` 分支：`[order_by_field] + param_names.remove(order_by_field)`（`remove` 返回 `None`）→ `TypeError`。
4. `self.strategy_type` 只在 `set_strategy` 中赋值，`__init__` 未初始化。
5. CSV 保留无名索引列；`drop(labels=["name"])` 仍被注释。

## 8. 未覆盖 / 未验证

- **Linux/macOS 的 spawn 与 forkserver 未实测**（本机无 Linux）。
- 真实长跑（分钟级、`worker_num>1` 的完整网格）未跑；真实引擎用例只做 1-2 组短回测。
- C++ 策略路径（`set_cpp_strategy` + `setExternalCtaStrategy`）只做静态核查，未实测。
- `WtCtaGAOptimizer` / `WtHftOptimizer` 的同类用法不在本次范围。

## 9. 独立测试清单（`tests/optimizer_cta_review`，34 passed）

| 文件 | 用例 | 证明什么 |
| --- | --- | --- |
| `test_spawn_wiring.py`（5） | context 记录 / AST / payload 白名单 / 子进程导入策略 / 签名绑定 | spawn 贯穿、payload 纯净、按引用导入、向后兼容 |
| `test_distribution_and_edge_cases.py`（18） | 2 组-8 worker→[1,1]；3 组-2 worker→[1,2]；空参数空间；`build_worker_batches` 10 组平衡/无空分片；`worker_num<=0` 被拒；`go()` 在无副作用前拒绝 | 新分片契约与参数校验 |
| `test_failures_and_shutdown.py`（8） | 非零退出 / worker 异常 / notifier 三阶段抛错 / 生命周期契约 / **fail-fast 30 s** / **fail-fast 60 s 无残留** | 异常传播、fail-fast、无进程与 Manager 泄漏 |
| `test_real_runs.py`（3） | 同实例重复 `go()` / marker+CSV 语义 / 审查自有模块策略 | 真实引擎下的幂等性、BOM 与索引列、`outputs_bt` 数值一致 |

复跑：

```bash
D:/code/wtpy/.venv/Scripts/python.exe -m pytest tests/optimizer_cta_review -q -p no:cacheprovider --timeout=300
```

除 `test_real_runs.py`（需要 native 回测库，未就绪时自动 skip）外，其余用例把 `run_task_group` 替换为模块级替身 `review_support.logging_task_group`，从而廉价、确定性地驱动真实 `go()` 进程管理路径；替身只替换父进程模块属性，不修改生产代码。

## 10. 结论

第 2 轮确认：**显式 spawn 上下文贯穿 Manager/Process、payload 只传可 pickle 配置、策略与 worker 按模块引用在子进程重建、失败可观测且不再泄漏进程/Manager** 这几条目标依然成立；第 1 轮的两项 P2（空参数 worker、无 fail-fast）已被 SA4 修复，并有独立测试固定新契约（2 组/8 worker → [1,1]；忙 worker 在 < 15 s 内被终止、无残留）。剩余问题均为 P3 级（worker 启动 import 成本、错误信息长度、进度计数非原子、notifier 异常语义、`__stop_worker__` 的 10 s 等待），可按需在后续小步处理。既有 `analyze()` 拼写缺陷与 demo 参数名错误仍按只读审查要求记录，未修改。
