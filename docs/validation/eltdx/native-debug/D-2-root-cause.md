# T02 D-2 根因报告：原生 SIGSEGV(139) 定位与修复

- 任务：task-2（P1 D-2，T08 在 ryzen 原生 Linux 复测发现）
- 结论：解析器把 WTSTickStruct 按值传给原生 push 接口，而 C 端签名是指针。
  ctypes 在 wrapper 未设置 argtypes 时把结构体实例按值编组，C 端把结构体首 8 字节
  当作指针解引用 → SIGSEGV。与「worker 线程调用」无关：主线程同样崩。
- 修复：EltdxParser._process_record() 推送时显式 ctypes.byref(tick)，与仓库既有
  demo（demos/test_extmodules/run.py:40、demos/datakit_allday/runTest.py:180）一致，
  也符合契约「push_quote_from_extended_parser(parser_id, tick_ptr, DEFAULT_PROC_FLAG)」。

## 1. 红色反馈环（ryzen，已实际跑通）

镜像：wtpy-eltdx:eltdx-qa-20261130T1423-ryzen
材料：/tmp/wtpy-eltdx-qa-20261130t1420（T08 公开 QA 材料，只读复用，未改）

    QA=/tmp/wtpy-eltdx-qa-20261130t1420
    docker run -d --name t02-crash-base --env-file $QA/fixtures/env-one-code.env \
      --mount "type=bind,source=$QA/config-datakit,target=/etc/wtpy/datakit,readonly" \
      --mount "type=bind,source=$QA/fixtures,target=/qa-fixtures,readonly" \
      --mount "type=bind,source=$QA/demos-common,target=/etc/wtpy/common,readonly" \
      wtpy-eltdx:eltdx-qa-20261130T1423-ryzen deploy/docker/run_datakit.py
    sleep 12
    docker inspect t02-crash-base --format {{.State.Running}}/{{.State.ExitCode}}   # false/139

判定：12s 内 ExitCode=139 即红。修复后同一命令 60s 存活（见 §4）。

## 2. 最小化：合成 push 探针（无 eltdx、无网络）

outputs/eltdx/native-debug/probe/EltdxParser.py 是 debug-only 探针，挂载覆盖
site-packages/wtpy/apps/EltdxParser.py，在 connect() 里构造一条合成 WTSTickStruct 并
调用 engine.push_quote_from_extended_parser。2×2 矩阵一次只改一个变量：

| 模式 | 传参 | 调用线程 | 结果 |
| --- | --- | --- | --- |
| value_main | 结构体实例（按值） | MainThread（engine 回调线程） | exit 139 |
| byref_main | byref(tick) | MainThread | 存活，push returned |
| value_thread | 结构体实例（按值） | Python worker 线程 | exit 139 |
| byref_thread | byref(tick) | Python worker 线程 | 存活，push returned |

线程维度不影响结果，传参维度决定崩溃 → H2（线程亲和）、H3（生命周期/GC）被排除。

## 3. 根因链

1. WtDtWrapper.push_quote_from_exetended_parser(self, id, newTick, uProcFlag) 直接调用
   self.api.parser_push_quote(bytes(id), newTick, uProcFlag)，未设置 argtypes。
2. C 侧 parser_push_quote(const char* pid, WTSTickStruct* tick, uint32_t flag) 的第二
   个参数是指针。
3. 传入 WTSTickStruct() 实例时 ctypes 按值编组结构体；C 函数把结构体首字段（exchg 的
   字节）当成地址解引用 → libWtDtPorter.so+0x729fa SIGSEGV。faulthandler 栈：
   EltdxParser._process_record → WtDtEngine.py:63 → WtDtWrapper.py:64 → libffi →
   libWtDtPorter.so。
4. 只在真实订阅连通、首条 tick 推送时触发，与 T08 的「非法代码被忽略则存活、有效代码
   2–8s 崩」一致。

## 4. 修复与验证（ryzen，候选源码单文件挂载，其余与镜像基线一致）

修复：engine.push_quote_from_extended_parser(self.id(), byref(tick), DEFAULT_PROC_FLAG)。

| 场景 | 结果 |
| --- | --- |
| 镜像基线解析器 + 真实网络 + SSE.600000 | 12s 内 exit 139（红，复现） |
| 候选解析器 + 真实网络 + SSE.600000，60s | alive=true, restarts=0, 无 Fatal/Segmentation（R1） |
| 候选解析器 + --network none + SSE.600000，20s | alive（订阅失败重试中，不崩） |
| 基线镜像（无 eltdx parser）+ stop | exit 139（见 §5） |
| 候选解析器 + stop | exit 139（见 §5，与基线相同） |

## 5. stop 时 139 属于镜像基线缺陷，不是解析器引入

同一 stop 动作（docker stop -t 25）下的对照：

| 场景 | exit |
| --- | --- |
| wtpy-base:eltdx-qa-20261130T1423-ryzen（无 eltdx，含 config/demos 挂载）×3 | 139, 139, 139 |
| 同一基线镜像，无任何挂载 ×1 | 139 |
| eltdx 镜像，codes=[]（不创建 TdxClient） | 139 |
| eltdx 镜像，探针解析器（不创建 TdxClient、不联网） | 139 |
| eltdx 镜像，候选解析器 | 139 |

日志均在 [datakit] datakit stopped 之后出现
terminate called without an active exception，属 WonderTrader porter 退栈阶段的
std::terminate；修复前后不变。T08 停止验收应以基线镜像同样 139 为对照结论，或单开任务
修 native teardown（本任务不允许改 native/basefiles）。

## 6. 回归测试

- tests/integration/eltdx_parser/test_parser_native_safety.py::
  test_tick_is_pushed_as_pointer_not_by_value —— 断言 push 参数是 byref 指针（_obj 存在）
  且 uProcFlag=1。
- test_five_level_mapping_units_and_proc_flag 同样断言 is_pointer is True。
- tests/integration/eltdx_parser/mock_eltdx.py::MockEngine 记录 is_pointer 并提供 tick()
  解引用：后续若退回按值传参会立刻红。

## 7. 未决/边界

- tests/integration/eltdx_end_to_end/e2e_support.py:138 的 RecordingEngine 假定收到结构体
  实例；按契约修正后该用例读 tick.exchg 失败（pytest：1 failed, 247 passed, 1 skipped）。
  该测试替身已由 lead 退回 T06 负责人修正（T02 不改该文件）：在
  RecordingEngine.push_quote_from_extended_parser 里存 getattr(tick, "_obj", tick) 并
  保留 is_pointer 即可恢复该用例。
- outputs/eltdx/live/scripts/live_sample.py:277 同样按结构体字段遍历，T09 取样脚本需同类
  解引用。
