# Python 3.14 核心改动独立复审：pandas-analytics / native-abi / pushsvr-async

复审者：独立代码审查/测试代理（core-review）
v1：2026-11-29 11:36（初版，指出 2 个 P2 与 ABI 真值缺失）
**v2：2026-11-29（本轮：独立复审两项 P2 修复是否关闭，并按 linux-integration 的 ABI 取证更新"真值缺失"结论）**

解释器：`D:/code/wtpy/.venv/Scripts/python.exe` — CPython 3.14.6 (MSC v.1944 64 bit AMD64)
依赖实测：pandas 3.1.1、numpy 2.5.5、starlette 1.10.0、fastapi 0.165.0、uvicorn 0.55.0、websockets 17.4
对照版本：pandas 2.3.3（仓库内 `.pylibs_pd2/pandas`，仅 `PYTHONPATH` 覆盖；未安装任何包、未创建环境）

本文件仍是本次复审**唯一**写入的文件：未修改任何生产源码，未修改/新增任何测试。

---

## 0. 结论摘要（v2）

| 项 | 状态 |
| --- | --- |
| 测试结果 | analytics **24 passed**、abi **130 passed**、monitor **9 passed ×2 连续**、integration(abi+libs+native) **77 passed / 3 skipped**；零 failed。 |
| P2-1 pandas 3 CoW 使 `output_closes` 方向列静默失效 | **已关闭**（整列重赋值 + 真实 xlsx 回读 + run_new 路径，含 `ChainedAssignmentError` 转 error 全绿） |
| P2-2 PushSvr `gpevt/chnlevt` 忽略 groupid | **已关闭**（三种消息统一 `msg.get('groupid','')`；5 客户端组隔离用例覆盖 gplog/gpevt/chnlevt 双向静默） |
| ABI「真值来源缺失」 | **已补齐（本轮已独立复验）**：WSL g++ 13.3 对 v0.9.9 头文件 static_assert 通过；头文件衍生的 golden 与 `abi_spec` 数值零分歧；ryzen 真实 3.14.10 进程 13/13 dlopen + 两宿主 sha256 一致。**仍未验**：引擎真正启动跑一次回测。 |
| 新发现问题 | 无新增 P1/P2 回归；有 1 项 P3 级"修复未覆盖的类型严格性"与若干既有缺陷（见 `7）。 |
| 仍开放的既有问题 | P3 注释依据不实（2 处）；run_new 其他既有缺陷；PushSvr 订阅无授权/无组校验、未订阅连接收全量、worker 串行无界队列（均不在本轮修复范围） |

---

## 1. 测试执行（本轮实测）

三目录（本轮）：

```
$ .venv/Scripts/python.exe -m pytest tests/analytics tests/abi -p no:cacheprovider --timeout=300 -q
154 passed in 3.15s

$ .venv/Scripts/python.exe -m pytest tests/monitor -p no:cacheprovider --timeout=240 -q     # 连续两次
9 passed in 27.84s
9 passed in 27.74s
```

三目录合并跑一次：**163 passed in 29.44s**（24+130+9），与分次结果一致。

分目录收集：analytics **24**、abi **130**、monitor **9**（v1 为 21/130/8）。新增：`tests/analytics/test_bt_analyst_direction_export.py`（3 个用例）与 `tests/analytics/xlsx_readback.py`（真实 xlsx 解析）；monitor 新增 1 个组隔离用例。

"以 warning 为 error"的独立复核（不依赖测试里的 marker）：

```
$ pytest tests/analytics -q -W error::pandas.errors.ChainedAssignmentError   -> 24 passed
$ pytest tests/abi       -q -W error::pandas.errors.ChainedAssignmentError   -> 130 passed
```

即整个 analytics 套件（不只新增用例）在 `ChainedAssignmentError` 被当作异常时仍全绿；仓库内没有 pytest 配置文件，所以这不是靠全局 ini 生效的。

集成/取证侧（本轮一并实跑）：

```
$ pytest tests/integration/abi tests/integration/libs tests/integration/native -q -rs
77 passed, 3 skipped in 2.82s
SKIPPED tests/integration/abi/test_ctypes_layout.py:66  no field-level proposition recorded for WTSBarStruct
SKIPPED tests/integration/abi/test_ctypes_layout.py:77  no field-level proposition recorded for WTSBarStruct
SKIPPED tests/integration/native/test_abi_static_assert_runs.py:71  no C++ compiler available
```

（v1 记录的 159 = 151 + 8，本轮 154 + 9 = 163；上面三条命令合计不含 integration。）

---

## 2. pandas-analytics

### 2.1 月/年桶语义：v1 已证实无回归，本轮未改动

4 处转换（全仓库 `resample(` 仅这 4 处）：

- `wtpy/apps/WtBtAnalyst.py:1761`（`ME`）、`:1783`（`YE`）
- `wtpy/monitor/WtBtSnooper.py:586`（`ME`）、`:608`（`YE`）

v1 的跨版本证据（保留）：同一 fixture 下 pandas 2.3.3 的 `M/Y` 结果与 3.1.1 的 `ME/YE` **逐桶完全一致**，且都等于 golden（三组 fixture、含月末 15:00/23:59、年末、跨年边界；`202402` 合计 6.0）。3.1.1 下 `M/Y` 抛 `ValueError: ... no longer supported`。本轮代码该段未变。

### 2.2 P2-1（已关闭）：`output_closes` 方向列在 pandas 3 下静默失效

原缺陷（v1 已实测）：`df_closes['direct'].replace('SHORT','空', inplace=True)` 在 pandas 3 CoW 下只改临时 Series，frame 保留 `LONG/SHORT`，仅发 `ChainedAssignmentError` 警告，导出 xlsx 静默错误。

当前实现（`wtpy/apps/WtBtAnalyst.py:1182-1185`）：

```python
# pandas 3 copy-on-write: an inplace replace on df_closes['direct'] only
# updates the temporary Series, so the whole column has to be reassigned
df_closes['direct'] = df_closes['direct'].replace({'SHORT': '空', 'LONG': '多'})
```

复审判定：修复正确且是**最小改动**。映射式 `replace` 一次完成两个方向，语义与原来两次全值替换等价（`replace` 对字符串列是整值匹配，不会误改包含 LONG 的长字符串）；列被重新赋值，CoW 下必然写回 frame。

新测试（`tests/analytics/test_bt_analyst_direction_export.py`，3 个用例）我逐条核过，判定为**真实的端到端验证**而非自我复述：

1. `test_output_closes_exports_chinese_direction`：用真实 `xlsxwriter` 建工作簿 → 调真实 `output_closes()` → `xlsx_readback.read_workbook()` 解析真实 .xlsx，读"C 列/第 4 行起"的方向单元格，断言等于 `多/空` 且不含 LONG/SHORT；同时断言其它列（B 代码、J 盈利、closeprice）未被重赋值波及。shell 级验证"单元格文本确实写进文件"，比断言函数内部变量强。
2. `test_output_closes_does_not_warn_chained_assignment`：`warnings.catch_warnings(record=True)` + `simplefilter("always")`，断言无 `ChainedAssignmentError` 记录——这是行为级守卫，与 `@pytest.mark.filterwarnings("error::pandas.errors.ChainedAssignmentError")`（仅第 1 个用例带 marker）互补。
3. `test_run_new_exports_chinese_direction`：真实 `WtBtAnalyst.run_new()`，读真实 closes/funds/trades.csv，写真实 xlsx 与 summary.json；仅 stub 掉 `strategy_analyze/trading_analyze/funds_analyze`（这三个面板依赖生产形态数据，本机仍不可用），方向列仍由真实 `output_closes()` 产生。

关于第 3 个用例的 stub 是否"作弊"，我核对了调用契约：`output_closes` 第一行是 `worksheet = workbook.get_worksheet_by_name('交易列表')`（`WtBtAnalyst.py:1147`），即**该 sheet 必须由上游 `strategy_analyze` 预先创建**；生产 `run_new` 里 `strategy_analyze` 先于 `output_closes` 执行，所以 stub 预建同名 sheet 是对生产顺序的忠实模拟，不是绕过。测试 docstring 里"run_new creates the sheet too late for its own call ordering"的措辞含糊，实质是"sheet 由 strategy_analyze 建、output_closes 只取用"。

### 2.3 既有限制（本轮不要求修复，属 run_new 既存缺陷）

1. **`run_simple()` 的 summary 路径拼接缺分隔符**：`wtpy/apps/WtBtAnalyst.py:1693` 为 `filename = folder + 'summary.json'`（对比 `run_new` 用 `os.path.join(folder, "summary.json")`）。会把 summary.json 写成与策略目录同级的 `<策略名>summary.json`（如 `...\strat1summary.json`），既非预期位置也不是该文件名。既有 bug，与本次两项修复无关。
2. **`df_funds['date'][0]` 位置式"取首行"**：`:1630`（`run_new`）、`:1672`（`run`）。在 `read_csv` 的 RangeIndex 上属标签访问，pandas 3.1.1 与 2.3.3 均可用（v1 实测），**不是回归**；但上游一旦 `set_index/sort_values` 就变 KeyError，建议 `.iloc[0]`。
3. **`output_closes` 对缺失 sheet 无显式报错**：`get_worksheet_by_name` 返回 `None` 时会在 `worksheet.write_row` 处抛 `AttributeError: 'NoneType' object has no attribute 'write_row'`，排查成本高；建议显式断言或自建 sheet。
4. **`run()` / `run_simple()` 仍无测试覆盖**（`run_new` 现已被第 3 个用例覆盖到方向列与 summary.json）。
5. **年桶复用列名 `monthly_profit`**（`run_flat` 年度块）：仅内部命名瑕疵，输出键由 `YEAR_KEYS` 决定。
6. **空 `closes.csv` → `TypeError`**（`resample(on='time')` 需要 DatetimeIndex；空 CSV 使 time 列为 object）：pandas 2.3.3 与 3.1.1 同样如此，属既有行为，`test_bt_snooper_resample.py` 已用用例固化。

---

## 3. native-abi

### 3.1 `_pack_` 前移：布局中性；注释理由不成立（P3，未改）

`_pack_ = 8` 现位于 `_fields_` 之前：`wtpy/WtCoreDefs.py:30/236/279/317/349`。两点复核结论不变：

- 5 个结构的成员最大自然对齐均为 8，`pack(8)` 与默认对齐等价，**前移不改变任何 offset/itemsize**。
- `WtCoreDefs.py:28-29` 注释称"不依赖具体 CPython 版本对赋值顺序的处理差异"；v1 实测本机 3.14.6 **晚赋值 `_pack_` 仍被采纳**（late `_pack_=1` → sizeof 9，与 early 相同），故注释把"源码契约"描述成"规避解释器差异"，属 P3 注释准确性问题，非回归。

### 3.2 dtype 重写与 signedness：v1 已证实，本轮未改动

`wtpy/WtDataDefs.py:32/41/50` 的显式 `np.dtype({names, formats, offsets, itemsize})` 修掉了旧元组写法丢失原生填充的问题（旧：Trans 108≠112、OrdQue 284≠280）。itemsize 512/88/112/280/96 三方一致，signedness 有 ctypes 声明类型、numpy `kind`、以及字节级 sentinel 三层证据（`u4=4000000000`、`u8=1.8e19`、`i8=-1.2e12` 经 `np.frombuffer` 读回）。`WTSOrdQueStruct.to_tuple` 的 `tuple(self.volumes)` 修复使 60 元组成立（原实现必抛 AttributeError）。字节序为原生小端，`np.frombuffer` 生产路径（多记录 stride）有端到端测试。

### 3.3 ABI「真值来源缺失」：已补齐，且本轮由我独立复验

v1 的限制是"仓库无头文件、测试 oracle 是手写 `abi_spec.py`，无法证明与原生库一致"。linux-integration 补了三层证据，我逐层复核如下：

**(a) 编译期：真实头文件的 static_assert（我本轮亲自复跑，非引用结论）**

```
$ bash tests/integration/native/run_abi_static_assert.sh
g++ (Ubuntu 13.3.0-6ubuntu2~24.04.1) 13.3.0     # WSL Ubuntu 24.04, x86-64 LP64
WTSTickStruct   size=512
WTSBarStruct    size=88
WTSOrdQueStruct size=280 volumes@80 qsize@76
WTSOrdDtlStruct size=96 index@64 price@72
WTSTransStruct  size=112 index@64 price@80 askorder@96 bidorder@104
ABI static_assert suite: OK                    # rc=0
```

它 `#include "WTSStruct.h"` 自参考源码 `D:/code/wondertrader`（HEAD `1e7c9193` = `v0.9.9-28-g1e7c9193`），且该目录下 `WTSStruct.h / WTSTypes.h / WTSMarcos.h` 与 tag `v0.9.9`（commit `bac153c64fa6cf8c7f5d13d8a439ccf98f403274`）**diff 为空**，故断言布局即 v0.9.9 布局。输出中的 size/offset 与 `abi_spec.py`、`WtCoreDefs.py`、`WtDataDefs.py` **逐项相同**。

**(b) 快照期：头文件衍生 golden 与测试 oracle 数值零分歧（我本轮亲自比对）**

`tests/integration/abi/golden_abi_wondertrader_v0_9_9.json`（`schema:1`，provenance: tag `v0.9.9`/commit `bac153c…`/头文件路径/packing `#pragma pack(push,8)`/LP64 little-endian）对 `tests/abi/abi_spec.py`：

```
sizes:      Tick 512, Bar 88, OrdQue 280, OrdDtl 96, Trans 112   （两边完全一致）
field-level numeric disagreements: 0
```

即 v1 的"oracle 自洽但不可外部验证"已解除：**oracle 现在被真实头文件的衍生快照锚定**。`tests/integration/abi/test_abi_roundtrip.py` 进一步以 golden（而非 abi_spec）为输入做 ctypes↔numpy sentinel 往返，已随 77 passed 通过。

**(c) 加载期：随包 `.so` 在真实 3.14 进程内可用（peer-reported，我核对了证据文件与比对测试）**

`docs/python-3.14-upgrade-validation.md` `3.6/`3.6.1 记录：WSL(Ubuntu, py3.12.3) 与 ryzen（conda-forge **CPython 3.14.10**，隔离前缀）双环境 **13/13 `ctypes.CDLL` 成功**、`ldd` 无缺失、glibc 需求 ≤2.17、5 个 porter 家族库自报 `UNIX v0.9.9 Build@Dec 31 2023 22:42:33–22:48:20`、两宿主 size 与 sha256 一致。证据落在 `tests/integration/evidence/linux_native_probe_ryzen_py314.txt`（124 行，含每库 size/sha256 前缀/dlopen/get_version）与 WSL 侧的完整摘要文件，并由 `tests/integration/libs/test_ryzen_probe_crosscheck.py` 与 bundled `wtpy/wrapper/linux` 文件做 13/13 逐库比对（本轮该测试通过）。此层为**peer-reported 证据 + 本地一致性校验**，我没有 ryzen 主机，无法直接复跑。

### 3.4 仍未验证（重要，勿误读为"ABI 全部已验证"）

1. **引擎运行未验**：13/13 dlopen 只证明"这些 ELF 在本机内核/glibc + 3.14 进程里能加载、能取 version"，**没有**配置、策略工厂、柜台/数据插件，因此"能跑一次完整回测/实盘"仍未知（upgrade-validation 自己也这样标注）。本次复审同样未做。
2. **`WTSBarStruct` 的字段级偏移只有 spec 一处来源**：golden 未记录 Bar 的逐字段 proposition（因此 `test_ctypes_layout.py` 有 2 个 skip），static_assert 对 Bar 也只断言了 `size=88`。Bar 的 11 个字段偏移目前**仅由 `abi_spec.py` 声明**（按 date u4/reserve u4/time u8 后接 8 个 double 的顺序，风险很低，但严格说未经编译期证实）。
3. **编译期门在无原生编译器的宿主上是 skip 而不是 fail**：`tests/integration/native/test_abi_static_assert_runs.py` 在本机 `SKIPPED ... no C++ compiler available`（它不探测 WSL 的 g++）。也就是说"ABI 上的编译器证明"依赖有人手动跑 `run_abi_static_assert.sh`（本轮由我跑通），CI 上不会自动失败。
4. ryzen 侧 sha256 为 **16 位前缀**（证据文件已注明），与 WSL 完整摘要的比对由测试完成；这是可接受的工程折中，但不是全摘要逐位比对。

---

## 4. pushsvr-async

### 4.1 已证实修复（v1 结论，本轮未变）：跨线程发送不再自建事件循环

旧代码在 worker 线程 `get_event_loop()`→失败则 `new_event_loop()+set_event_loop()`→`run_until_complete(gather(send_json...))`→`loop.close()`，用另一个循环驱动 uvicorn 持有的 socket。现实现：`connect()` 捕获 `asyncio.get_running_loop()`（`PushSvr.py:68-83`），`broadcast()` 用 `asyncio.run_coroutine_threadsafe` + `concurrent.futures.wait(timeout=send_timeout=5.0)`（`:133-180`），超时/取消/异常三条路径都 `_discard_connection`（锁内移除 + 把 `close()` 提交回服务器循环）。`forbid_private_loop_use`（monkeypatch，调用栈含 PushSvr.py 即 AssertionError）与源码静态守卫双重覆盖。`disconnect()` 幂等。

### 4.2 P2-2（已关闭）：`gpevt/chnlevt` 现已按 groupid 隔离

当前 worker（`wtpy/monitor/PushSvr.py:236-238`）：

```python
for msg in messages:
    # gplog/gpevt/chnlevt 都按 groupid 隔离投递；历史消息缺失 groupid 时
    # 按空串处理，沿用"空 groupid = 广播给所有连接(含未订阅连接)"的既有语义
    self.broadcast(msg, msg.get("groupid", ""))
```

复审判定：**缺陷关闭**，且改法与报文结构自洽（三类 notify 都把 `groupid` 放进 message）。兼容性也正确：`msg.get("groupid","")` 使"历史/外部注入的无 groupid 消息"退化为空串=广播给所有连接，与 gplog 旧语义一致，不会把无 groupid 的消息误丢给空集。

新用例 `tests/monitor/test_pushsvr_loop.py::test_group_events_are_isolated_for_every_message_type` 覆盖强度我逐行核对过：

- 5 个真实 websocket（G1×2、G2×2、未订阅 erin），全部经真实 uvicorn/middleware 注册；
- 对 gplog、gpevt、chnlevt **各自**断言：G1 成员 + 未订阅者收到，G2 两名客户端 `assert_silent(timeout=0.3)`；
- 反向再做一遍 G2 的三类消息（对称性，避免"只对某个 group 生效"的假实现）；
- 再用白盒方式注入 **无 groupid** 的 gpevt/chnlevt，断言 5 个客户端全收到（兼容性回归）；
- 报文比对是完整 dict 相等（含 `groupid/channel/data/evttype` 全字段），不仅查类型。

这比我 v1 建议的最小改法更彻底，且"未订阅仍全收"的既有语义被显式固化（见 4.3）。

### 4.3 既有语义（保留，未变）：未订阅/无 session 的连接接收所有组广播

`PushSvr.py:106` 的过滤仍是"只有已设置 groupid 且不同才跳过"。两个直接后果：

- 未订阅的连接依旧能看到**所有组**的日志、事件、订单/成交（新用例已把"erin 收到 G1/G2 全部消息"写成断言）；
- 若业务要求"未订阅=不收"，需改过滤语义并同步改测试——属产品决策，本轮不做。

### 4.4 注释依据不实（P3，未改）

`PushSvr.py:59-60` 注释称"WebSocket 继承 Mapping，`__eq__` 比较 scope 内容"。v1 实测：`issubclass(WebSocket, Mapping)` 为真，但 `WebSocket.__eq__` 解析到 `object.__eq__`，两个 scope 完全相同的 WebSocket 也不同（`a == b` False、`b in [a]` False）。故按身份比较**值得保留**（不依赖上游语义），但注释理由应改为"不依赖 WebSocket 的 `__eq__`/`__hash__` 语义"。

### 4.5 PushSvr 其余限制（本轮未修，建议后续单独处理）

1. **订阅无授权、无组存在性校验**（P2 设计缺口，既存）：`on_subscribe_group` 只要求连接已注册并且报文含 `groupid`，随后 `session["groupid"] = data["groupid"]`。任何已登录客户端都可订阅任意组（包括别组），从而收到该组日志/事件/订单/成交。组隔离只挡"订阅了别的组"的客户端，**不防主动越权订阅**。建议：结合 tokeninfo 做 group ACL。
2. **groupid 类型未归一化**（P3，本轮修法带来的新暴露面）：`session["groupid"] = data["groupid"]` 原样存 JSON 值，而 `notifyGrp*` 的 groupid 来自服务端（`WtMonSvr` 各路由均为 `groupid: str = Body(...)`）。若客户端发 `{"groupid": 1}`，则 `1 != "1"` 恒为真，该客户端**静默收不到本组任何消息**（修复前 chnlevt/gpevt 因不过滤而仍能收到）。建议 `str(data["groupid"])`，或订阅时校验类型并回报错误。
3. **worker 串行 + 1s 轮询 + 无界队列**（既存）：单条最坏阻塞 `send_timeout`×慢连接数；`messages` 无上限。本轮加超时是改进方向，若需吞吐应改队列 + 并发广播。
4. **日志噪声**（P3）：快照后连接恰好断开时可能出现成对的 `broadcast failed` / `close stale connection failed`。
5. `loop is None` 分支实际只在服务器循环已关闭时可到（`targets` 非空 ⇒ `server_loop` 已设），属无害防御代码；`connect()` 的注册仍受 `tokeninfo` 条件限制（既存，与 `WtMonSvr` 登录后写 session 的顺序一致）。
6. 锁/线程审计（正面）：集合修改全在 `self.lock` 内、发送在锁外提交、`self.mutex` 只护队列、二者不嵌套；未发现持锁等待事件循环或死锁路径。

---

## 5. 本轮未做的事

- 未修改任何生产源码与测试；唯一写入文件是本文件。
- 未在 ryzen 主机复跑 13/13 dlopen（无该主机），只核对了证据文件与本地 `test_ryzen_probe_crosscheck.py` 的比对逻辑与通过结果。
- 未启动引擎做一次真实回测（缺配置/插件；upgrade-validation 亦标注未做）。
- 未做数百连接规模的并发/长稳压测（monitor 仍是集成级：9 用例，含超时、慢客户端、异常断连、生命周期泄漏）。

## 6. 复现命令

```bash
cd /d/code/wtpy
.venv/Scripts/python.exe -m pytest tests/analytics tests/abi tests/monitor -p no:cacheprovider --timeout=240 -q
.venv/Scripts/python.exe -m pytest tests/analytics -q -W error::pandas.errors.ChainedAssignmentError
.venv/Scripts/python.exe -m pytest tests/integration/abi tests/integration/libs tests/integration/native -q -rs
bash tests/integration/native/run_abi_static_assert.sh          # WSL g++ 13.3，期望 ABI static_assert suite: OK
# 方向列回归最小复现（2.2）
.venv/Scripts/python.exe -c "import pandas as pd; df=pd.DataFrame({'direct':['LONG','SHORT']}); df['direct']=df['direct'].replace({'SHORT':'空','LONG':'多'}); print(df['direct'].tolist())"
# 旧写法在 pandas 3 下静默失效（对照用，勿写回代码）
.venv/Scripts/python.exe -c "import pandas as pd; df=pd.DataFrame({'direct':['LONG','SHORT']}); df['direct'].replace('SHORT','空',inplace=True); print(pd.__version__, df['direct'].tolist())"
```

## 7. 遗留项清单（不要求本轮修复，按建议优先级）

| # | 位置 | 级别 | 问题 | 建议 |
| --- | --- | --- | --- | --- |
| 1 | `wtpy/apps/WtBtAnalyst.py:1693` | P3 | `run_simple` 用 `folder + 'summary.json'` 拼路径，缺分隔符 | 改 `os.path.join(folder, "summary.json")` |
| 2 | `wtpy/monitor/PushSvr.py` `on_subscribe_group` | P2(设计) | 订阅无授权/无组校验，可越权订阅任意组 | 结合 tokeninfo 做 group ACL |
| 3 | `wtpy/monitor/PushSvr.py` 订阅赋值 | P3 | groupid 类型原样存，数字型 groupid 会静默丢消息 | `str(...)` 归一化或校验 |
| 4 | `wtpy/monitor/PushSvr.py:106` | 语义 | 未订阅连接收所有组广播；测试已固化 | 需产品决策，改则同步改测试 |
| 5 | `wtpy/apps/WtBtAnalyst.py:1147` | P3 | 缺 sheet 时抛 `AttributeError` 而非明确错误 | 显式断言或自建 sheet |
| 6 | `wtpy/apps/WtBtAnalyst.py:1630/1672` | P3 | `df_funds['date'][0]` 脆弱标签访问 | 改 `.iloc[0]` |
| 7 | `wtpy/WtCoreDefs.py:28-29`、`wtpy/monitor/PushSvr.py:59-60` | P3 | 注释理由与实测不符 | 按实测改写措辞 |
| 8 | `tests/integration/native/test_abi_static_assert_runs.py` | P3 | 无原生编译器时 skip，不探测 WSL | CI 加编译器镜像，或在文档标注需手动跑 |
| 9 | `tests/integration/abi/golden_abi_wondertrader_v0_9_9.json` | P3 | Bar 无字段级 proposition（2 个 skip） | 补 Bar 字段偏移到 golden |
| 10 | 引擎运行 | 待验 | 13/13 dlopen ≠ 能跑回测 | 需要配置/插件的最小回测 smoke |
