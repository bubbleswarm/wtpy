# wtpy Python 3.14 与依赖最新版升级评估报告

| 项目 | 内容 |
|---|---|
| 评估日期 | **2026-11-29** |
| 评估对象 | 当前工作区的 wtpy 源码、依赖声明、Docker/Compose 部署与运行自检 |
| 目标 | 标准 CPython 3.14（优先 Linux x86-64），并评估依赖最新版；3.14t 单列，不默认纳入首期 |
| 方法 | 代码静态复核、Python/依赖官方文档、PyPI JSON 包元数据；另做了一次非 3.14 的轻量 ABI 布局复核 |

> **验证边界：本次未实际完成 Python 3.14 全链路测试，也未完成真实行情、柜台下单、生产监控或三个优化器的 3.14 端到端测试。** 本报告是升级评估，不是上线验收证明。轻量 ABI 复核环境为 **CPython 3.12.14、Windows x64、NumPy 2.3.5**，只加载结构定义，没有实例化原生引擎；不能将其冒充为 Python 3.14 测试结果。
>
> 本次只新增本报告，没有修改其他项目文件。报告中的“最新版”均指评估日从 PyPI 观察到的版本；实施时应重新解析并锁定，而不是在生产环境直接 `pip install -U`。

## 0. 实施进展（2026-11-29 补记）

> 本节记录评估之后各组件的**实际落地状态**，由 linux-integration 代理维护。正文 §1–§11 保留为评估时点的历史论证；凡与本节冲突，以本节和
> [python-3.14-upgrade-validation.md](python-3.14-upgrade-validation.md) 为准。
> **本文不因改造落地而改为“可上线”**：§9.3 的硬门槛中，Docker 构建/运行、ryzen Linux 运行时与整库验收仍未完成。

| 编号 | 评估时的结论 | 现状 | 证据 |
|---|---|---|---|
| D1 依赖集合 | 旧 pin 无 cp314 wheel，必须整体重解析 | **已完成并通过离线审计**：生产锁 35 = 34 运行期 + `packaging`，加 7 项测试锁，与 PyPI 最新非 yanked 稳定版差异为零；14 个直接 pin（含 `pycryptodome==4.6.0`）在 Linux 普通 3.14 上 abi3/纯 wheel 可用；`pip check` 与 Linux dry-run 通过；`cffi`/`pycparser`/`platformdirs` 经 Linux wheel METADATA + 标签 dry-run 确属 `deap→moocore` 闭包，Docker review 已撤销该 D1 误报 | `requirements.txt`、`requirements-test.txt`、`deploy/docker/constraints.txt`、`docs/python-3.14-dependency-validation.md`；离线导入见 `tests/integration/offline/` |
| D2 Docker 基座 | 默认 3.10，两处写死同一 digest | **已完成并通过**：无缓存 build 成功、镜像自检 `status=ok`、容器全链路 **91/91 pass，0 fail/0 blocked，EXIT=0**（容器 Python 3.14.10；回滚基线为上一轮验证镜像，非旧生产稳定版）**：`python:3.14-slim-bookworm`（digest `e60ad028…8c3d`，3.14.10），tag `wtpy:0.9.9.3-py314`；本机未 build/run，不得视为通过 | `Dockerfile`、`compose.yaml`、`deploy/docker/verify_runtime.py`（本地平台无关检查） |
| D3 pandas 重采样 | 4 处 `M`/`Y` 必须改 | **已完成**：4 处改为 `ME`/`YE`（WtBtAnalyst 1761/1783，WtBtSnooper 586/608）；`tests/analytics` 21 项在 3.14/pandas 3.1.1 全绿，并用 pandas 2.3.3 旧版做双向等效 | `tests/analytics/` |
| D4 PushSvr 跨线程 | 临时 loop 归属错误 | **已完成**：lifespan 捕获 running loop，工作线程用 `run_coroutine_threadsafe`，删除临时 loop，5s 发送超时；`tests/monitor` 连续两次 8 passed | `wtpy/monitor/PushSvr.py`、`tests/monitor/` |
| D5 ctypes/NumPy ABI | 三个结构偏移/宽度/有符号性不一致 | **已完成并已编译验证**：`_pack_` 在 `_fields_` 前、定宽类型、显式 dtype offsets；C++ `static_assert` 由 g++ 13.3.0 对 v0.9.9 头文件编译通过（Tick512/Bar88/OrdQue280/OrdDtl96/Trans112）。**Bar 的 12 个成员已逐字段闭合**（含 hold/bid@72、add/ask@80 两个匿名联合），命名差异（money→turnover 等）改由 golden 的 ctypes_name/numpy_name 映射断言，测试里不再有 Bar 字段级 skip | `tests/abi/`、`tests/integration/abi|libs|native/` |
| D6 `np.float` 别名 | 3.14/NumPy 2.5 下会抛 `AttributeError` | **已完成**：`wtpy/` 内已无 `np.float`/`np.int`/`np.bool`/`np.object` 调用 | `wtpy/apps/WtHftOptimizer.py` |
| C1 优化器启动方式 | 3.14 默认 forkserver，需显式 context | **CTA 双平台闭环**：Linux SIGABRT 根因是无模板时 `'{}'` 使原生 root logger 为 null（Windows 容忍），已补合法默认 `root/info/sinks=[]` 与回退测试（默认不落盘）。Windows 35 + review 34 绿；**ryzen spawn 35、forkserver 35、review 34 全绿**，原 exitcode=6 消失、无残留。此前两个 P2 已复审关闭。**GA/HFT Linux 挂死已修复，等最终复审**（详见 §0.1 第 3 条） | `tests/optimizer_cta/`、`tests/optimizer_cta_review/`、`docs/python-3.14-cta-review.md` |
| C2 `_pack_`/`_layout_` | 非 Windows 的 MSVC 布局选择已弃用 | **已完成（标准 GIL）**：五结构 `_layout_="ms"` + `_pack_=8` 双属性且都在 `_fields_` 前，fresh 解释器 warning-as-error + AST 守卫；`tests/abi` 130→137（Windows 与 ryzen 均 137 绿）；**3.19 移除该选择前需改默认布局，3.14t 未测** | `tests/integration/abi/test_mirror_types_are_fixed_width.py` |
| C3 datahelper/tqsdk | 同环境 `pandas<3.1` 与 3.1.1 硬冲突 | **已完成（隔离轨）**：`.venv-tqsdk314` = Python 3.14.6 + tqsdk 3.10.6 + pandas 3.0.6，全 wheel 安装、`pip check`、真实 SDK 导入与私有 API 签名核对均通过，隔离环境 `tests/datahelper` **129 passed + 4 xfail**；主环境 pandas 3.1.1、未装 tqsdk，**124 passed / 1 optional skip / 4 xfail**；
  ryzen Linux 同为 **124 / 1 / 4**（六处 JSON 显式 UTF-8 + 字节级读回，`module_import_clean` 按告警来源归因 + 子进程取证）；**真实下载仍未验** | `tests/datahelper/`（含新增 `test_dh_tqsdk_real_sdk.py`）、`.venv-tqsdk314` |
| R1–R3 回归 | 未见必须改源码的证据 | **进行中**：本报告新增的离线集成、ABI、来源校验已绿；FastAPI/websockets 与原生引擎仍待 Linux 实测 | `tests/integration/` |

### 0.1 仍未完成（不得提前标通过）

1. **Docker/Compose 最终验收通过**：缺陷修复后 `run_all.sh --skip-build` **91/91 pass，0 fail / 0 blocked，EXIT=0**；
   镜像 `wtpy:0.9.9.3-py314-val-20261129t1050z`，**Id `sha256:ba650b0af0a519b69f0c6ded3ce97df0b1961f26a366f9991d2ada0d952e741e`**，
   `RepoDigests=[]`（本地 build 未 push，Id 即唯一不可变标识；回滚基线 `e20a346d…` 是另一镜像，不可互替）；
   无缓存 build 成功、镜像自检 PASS（`verify_runtime status=ok`、四引擎独立 PID 288/297/306/314）。
   通过项：monitor/WS、VAL-17 token、trading 16（datakit/cta running、`exchange.membin` 非空、`network=none`、
   固定数据两遍 `trades_sha256` 一致、`egress_blocked=true`）、VAL-16 卷属主、停止清理、备份恢复 19、回滚 6。
   **边界**：回滚基线只是上一轮验证镜像，非旧生产稳定版；未真实下单/接行情；未覆盖生产镜像与生产卷；
   仓库不自带可运行 CTA 策略，验收使用 `deploy/validation/mock` 策略 overlay。
2. ~~ryzen Linux 运行时未验收~~ **已完成**：3.14.10 整库 728/14/4 通过、原生引擎在优化器子进程实际运行、
   容器内四引擎自检 `status=ok`；固定数据回测以容器内两遍 `trades_sha256` 一致作为一致性证据（§8.3/§8.4）。
   宿主无 python3.14/gcc/sudo，正用 micromamba 在 `~/wt-validation/py314` 建隔离 3.14 前缀；13 个 `.so` 来自
   `/home/ubuntu/wtpy`（既有 checkout，HEAD `45afe76`，不属于本任务，不得改动）。
   Docker 侧因 `ubuntu` 不在 docker 组、socket permission denied、sudo 需密码而 blocked；基座 3.14.10 已通过 registry API 复核。
   **外部前置项**：**B0 已解除**——DSH 原生 mcp-client(tabby) 仍断连，但 Tabby 桌面 MCP（`127.0.0.1:3001`）在线，
   ryzen-deployment 用 `deploy/validation/tools/tabby_mcp.py`/`tabby_exec.py` 直连 JSON-RPC（枚举 36 工具、
   新 SSH 会话 `cefff3a3-…`，`sshConnected=true`），ryzen 未重启、`~/wt-validation/py314` 3.14.10 与证据完好；
   **B1 已解除**：ryzen 上已完成 docker build 与容器全链路实跑（见 §0.1 第 1 条）。
3. **整库验收：本地 + Linux 均通过（2026-11-29）**。同一脚本 `tests/integration/run_repo_acceptance.sh`
   （11 个必需目录 + 不可 skip 的 C++ 门）在两平台执行：
   - **Windows / CPython 3.14.6**：EXIT=0，350 s，**732 passed / 10 skipped / 4 xfailed**
     （日志 `evidence/final_local_acceptance.txt`）；
   - **ryzen / CPython 3.14.10**：EXIT=0，125 s，**728 passed / 14 skipped / 4 xfailed**
     （日志 `evidence/final_linux_acceptance.txt`）。
   差异仅为平台条件集成：Linux 上 `integration` 的 C++ 门测试真实编译执行（85 passed、无 skip），
   `docker_runtime` 多了 daemon 相关 skip。容器/Compose 亦已通过 **91/91（0 fail/0 blocked，EXIT=0）**，
   边界（回滚基线非生产稳定版、未真实下单/行情、未覆盖生产镜像与卷、mock 策略 overlay）见 §0.1 第 1 条；
   `verify_runtime` 非容器自检因引擎硬编码 `/var/lib/wtpy/cta` 在宿主要 root 而无法执行。
   历史过程（撤回期与 7 绿/4 红 → 修复）见 validation 报告 §8.2。
   **GA/HFT Linux 挂死已定位并修复（等最终复审）**：根因是原生 `WtBtEngine` 同进程二次构造 SIGSEGV(exit 11)、
   Pool 第二次 map 丢任务反复重建 worker；改为"一评估一进程"显式 process map 后 Windows 42+2skip（×3）、ryzen 44、review 36 绿，
   HFT 清理 `wait` 异常已修。**新实现的最终独立复审未完成前不计为放行**。修复含 1/4 MiB 管道边界、
   fail-fast、Manager 生命周期、手续费口径、pandas 警告，并新增真实 `ET_HFT` tick 成交与绩效回放（非 `ET_CTA` 冒充）。
   该目录已作为第 11 个必需套件加入 `run_repo_acceptance.sh`。
   **Windows 侧本地已放行到容器阶段（不等于 Linux / 容器通过）**：docker-review 最终复核确认 `docker_runtime`(131) + `monitor_auth`(65) + `monitor`(10)
   = **206 passed / 5 skip / 0 failed**，35 锁 / 14 直接 pin / 元数据一致，其 D2/D3/D5/D6/D7 与认证文档闭环。
   **容器/Compose 已通过：91/91 pass，0 fail / 0 blocked，EXIT=0**（容器 Python 3.14.10，`verify_runtime status=ok`），
   边界见 §0.1 第 1 条。
   `tests/docker_runtime` 在 3.14.6 主环境最新实测 **131 passed / 5 daemon-skip / 0 failed**：
   - **环境红已解决**：13/14 元数据差异的根因是仓库根旧 `wtpy.egg-info` 抢占 sys.path；editable reinstall +
     重建 `egg_info` 后 14 个直接 pin（第 14 个 `pycryptodome==4.6.0`）在仓库根与非仓库 cwd 均生效。
   - **已修复（产品，monitor-auth）**：`check_auth` 先 `json.loads` 再取 `expiretime`，并补结构/过期校验；
     `tests/monitor_auth` **65 passed**（已纳入必需套件，共 10 个目录），`tests/docker_runtime` 131 passed / 5 skipped / 0 failed。
     默认 seckey 已改 16 字节并加显式 key 校验，补了离线"签发→解密→`check_auth`"全链路测试。
     未覆盖：认证 HTTP/DataMgr/**容器内 token** 链路、既有 session/CBC 信任模型未改。
   PushSvr groupid 接缝已收尾（`tests/monitor` 10 passed ×2，本代理独立复跑 10 passed）；组授权与"未订阅收全量"是既有产品策略。
4. **3.14t（free-threading）未测**，仍未纳入首期。
5. **无构建凭据**：13 个随附库中 5 个通过 `get_version()` 自报 `UNIX v0.9.9`（构建时间 Dec 31 2023 同批次），其余 8 个无版本信息，维持“弱证据”。
6. **补丁版本口径**：本地 `.venv` 为 **3.14.6**，Docker 基座为 **3.14.10**，二者不相等；文档统一写 **3.14.x**，
   任何“通过”只对其实际运行的补丁版本成立，不宣称补丁级一致。
7. **无真实账号下载**：datahelper/天勤的结论均来自离线与桩测试，没有真实凭据登录与下载；
   "签名核对通过"不等于"服务端可用"。
8. ~~全新 venv 安装未证明~~ **已闭环**：ryzen 从零 venv + 同一锁安装 **35 包成功**、`pip check` 与 import 通过；
   根因是 8.26 MB `pydantic-core` simple 页面在 40 s 内多次截断，pip 26.2.2/26.3 均可解析，cp314 wheel 未被 yanked，
   **锁未改**，用 `--timeout 180 --retries 10` 稳定复现。`ResolutionImpossible` 不再是源码/依赖阻塞。
   **遗留**：docker-runtime 正在把超时/重试加入 Docker 构建，容器内 clean install 仍待 B1 复验。
9. ~~`verify_runtime` 两条受限~~ **已解除**：容器内自检 `status=ok`、四引擎各自独立子解释器（PID 288/297/306/314），
   多引擎 root logger 冲突已修；卷属主以 uid 10001 在容器内验证（VAL-16）。
   **仅剩环境限制**：宿主非容器自检因引擎硬编码 `/var/lib/wtpy/cta` 需 root，属环境非产品缺陷。
10. ~~`_layout_='ms'` 缺失~~ **已修复**：五结构 `_layout_="ms"`+`_pack_=8` 均在 `_fields_` 前，新增 warning-as-error 与 AST 守卫；
    `tests/abi` 137 绿（Windows + ryzen 3.14.10），Linux 旧包 5 条 warning → 新源码 0，sizeof/dtype 不变。
    **限制**：未在 3.19 验证（该选择计划 3.19 移除，届时须改默认布局）；C++ `static_assert` 仍是独立布局依据。

## 1. 结论与发布建议

**结论：可以有条件启动升级，但当前状态不应直接切换到 Python 3.14 生产环境。**

必须先完成的发布阻断项：

1. **重建依赖集合**：`pandas==1.3.5`、`numpy==1.23.5` 没有适用于 CPython 3.14 的 wheel；`websockets==10.4` 虽可用通用纯 Python wheel 安装，但没有其原生加速模块的 cp314 wheel，且版本过旧；最新版 FastAPI 还与当前 Starlette 约束冲突。
2. **修复 pandas 重采样别名**：`M → ME`、`Y → YE`；pandas 3.0 已正式移除旧别名。
3. **重构 PushSvr 推送模型**：工作线程不能把 FastAPI WebSocket 的发送协程放到临时新事件循环中执行。
4. **修复并验证 ctypes ↔ NumPy ABI 映射**：当前三个结构的字段偏移/宽度/总大小已有可复核的不一致。这不是 Python 3.14 才产生的问题，但会直接破坏原生数据解释，必须阻断发布。
5. **明确优化器的进程启动上下文**：Python 3.14 在 Linux 等 POSIX 平台把默认启动方式从 `fork` 改为 `forkserver`，不能继续依赖隐式继承父进程状态。
6. **删除 NumPy 旧别名调用**：`WtHftOptimizer.py:275` 仍调用已从 NumPy 命名空间删除的 `np.float`，应改为内置 `float` 或直接使用数值常量。

**天勤约束不能用“升级所有包”解决**：`tqsdk 3.10.6` 声明 `pandas>=1.1.0,<3.1`，与 `pandas 3.1.1` 在同一个环境中不可同时满足。必须选择“核心最新版、天勤隔离”或“同环境 pandas 3.0.6 兼容轨道”。

## 2. 分级清单

分级含义：**确定改造**＝现有代码/约束与目标明确不兼容或已有确定错误；**条件改造**＝是否出错依赖入口、平台、原生 ABI 或部署选择，但必须增加约束和验证；**仅需回归**＝没有从本次证据推出必须改源码，但不能免除测试。

| 编号 | 范围 | 分级 | 结论 |
|---|---|---|---|
| D1 | requirements、setup、constraints | **确定改造** | pandas/NumPy 旧 pin 无适用 3.14 wheel，websockets 版本过旧；直接依赖与传递依赖必须整体重解析 |
| D2 | Dockerfile、Compose 基础镜像 | **确定改造** | 当前默认仍为 Python 3.10，且两处固定同一 3.10 digest |
| D3 | WtBtAnalyst、WtBtSnooper 重采样 | **确定改造** | pandas 3.x 中 `M`/`Y` 已移除，分别改为 `ME`/`YE` |
| D4 | PushSvr 跨线程 asyncio | **确定改造** | 临时 loop 不是 Uvicorn/FastAPI 所在 loop，且被立即关闭 |
| D5 | WtCoreDefs/WtDataDefs 三个结构化 dtype | **确定改造** | Trans/OrdDtl/OrdQue 的 ctypes 与 NumPy 布局或类型宽度不一致 |
| D6 | WtHftOptimizer 的 NumPy 调用 | **确定改造** | `np.float` 已删除；替换为内置 `float` 或数值常量，并回归年化指标 |
| C1 | 三个 Optimizer 的 multiprocessing | **条件改造** | 3.14 默认 `forkserver`；pickle、主模块导入、Manager 与原生库状态必须显式处理 |
| C2 | `_pack_`、`_layout_`、3.14t | **条件改造** | 非 Windows 的 MSVC 布局选择已弃用；是否设置 `ms` 必须由原生头文件决定 |
| C3 | datahelper 可选依赖与 tqsdk | **条件改造** | 懒导入使核心可解耦，但同环境安装受 `pandas<3.1` 硬约束 |
| R1 | 常规 ctypes 动态库加载和回调注册 | **仅需回归** | 标准 3.14 下未见必须更换 `cdll.LoadLibrary`/`CFUNCTYPE` 的证据 |
| R2 | setup.cfg、Compose 安全与卷配置 | **仅需回归** | `universal=0`、非 root、profiles、健康检查和卷设置不因 3.14 自动失效 |
| R3 | FastAPI WebSocket API、websockets 包升级 | **仅需回归** | `send_json` 仍是异步 API；但 PushSvr 的调用线程/loop 属于 D4，不在此项免责 |

## 3. 依赖、打包与部署

### 3.1 当前声明为什么必须改 —— 确定改造

- [requirements.txt:1–11](../../requirements.txt#L1-L11) 与 [setup.py:24–36](../../setup.py#L24-L36) 重复声明依赖，并把 pandas 固定为 1.3.5；[deploy/docker/constraints.txt:1–2](../../deploy/docker/constraints.txt#L1-L2) 又固定 NumPy 1.23.5、pandas 1.3.5，[constraints.txt:27](../../deploy/docker/constraints.txt#L27) 固定 websockets 10.4。
- PyPI 的 [pandas 1.3.5](https://pypi.org/pypi/pandas/1.3.5/json)、[NumPy 1.23.5](https://pypi.org/pypi/numpy/1.23.5/json)、[websockets 10.4](https://pypi.org/pypi/websockets/10.4/json) 文件清单均没有 `cp314` wheel。前两者不能在 3.14 上沿用现成二进制制品；websockets 10.4 另有 `py3-none-any` 纯 Python wheel，所以不能仅凭缺少 cp314 就断言其完全无法安装，但它过旧且未经过本项目的 3.14 验证。本项目不应把老版本源码就地编译作为首选升级路径。
- [setup.py:20](../../setup.py#L20) 的 `python_requires='>=3.8.0'` 与“全部直接依赖最新版”不再一致。最新版 NumPy 2.5.5 要求 Python ≥3.12，因此核心包若采用本报告的最新版组合，建议把下界改为 **≥3.12** 并增加 3.14 classifier；若项目明确只支持 3.14，也可直接声明 **≥3.14**。选择 ≥3.12 意味着 3.12/3.13 也必须进入 CI；若必须继续支持 3.8–3.11，应另维护兼容分支/依赖集合，不能用同一份无约束声明掩盖差异。
- [setup.py:39–41](../../setup.py#L39-L41) 的 extras 为空，使 datahelper 的可选依赖边界没有进入包元数据；应与 C3 一起设计，而不是把所有数据源 SDK 塞入核心依赖。

### 3.2 评估日观察到的直接依赖最新版

下表是**版本事实快照**，不是未经测试即可发布的 lockfile。wheel 一栏只说明观察到了 `cp314` 或通用的 `py3-none-any` 制品，不代表 wtpy 已通过运行测试。

| 包 | 当前约束/声明 | 2026-11-29 PyPI 最新版 | Python 要求与评估 |
|---|---|---|---|
| [numpy](https://pypi.org/pypi/numpy/2.5.5/json) | requirements 未 pin；constraints 1.23.5 | **2.5.5** | ≥3.12；有 cp314 wheel。NumPy 2.5 官方说明支持 3.12–3.14 |
| [pandas](https://pypi.org/pypi/pandas/3.1.1/json) | 1.3.5 | **3.1.1** | ≥3.11；有 cp314 wheel；3.14 下要求 NumPy ≥2.3.3 |
| [chardet](https://pypi.org/pypi/chardet/7.7.0/json) | 未 pin；constraints 5.2.0 | **7.7.0** | ≥3.10；有通用 wheel |
| [PyYAML](https://pypi.org/pypi/pyyaml/6.0.4/json) | 未 pin；constraints 6.0.2 | **6.0.4** | ≥3.10；有 cp314 wheel |
| [XlsxWriter](https://pypi.org/pypi/xlsxwriter/3.3.4/json) | 未 pin；constraints 3.2.0 | **3.3.4** | ≥3.8；有通用 wheel |
| [pyquery](https://pypi.org/pypi/pyquery/2.1.0/json) | 未 pin；constraints 2.0.1 | **2.1.0** | 有通用 wheel；仍需回归 HTML/XML 行为 |
| [psutil](https://pypi.org/pypi/psutil/7.2.2/json) | 未 pin；constraints 6.1.1 | **7.2.2** | ≥3.6；标准 3.14 可由 abi3 wheel 覆盖，另有 cp314t wheel |
| [fastapi](https://pypi.org/pypi/fastapi/0.165.0/json) | 未 pin；constraints 0.115.6 | **0.165.0** | ≥3.11；要求 Starlette ≥1.6.0，与当前 pin 冲突 |
| [uvicorn](https://pypi.org/pypi/uvicorn/0.55.0/json) | 未 pin；constraints 0.34.0 | **0.55.0** | ≥3.11；standard extra 要求 websockets ≥13.0 |
| [deap](https://pypi.org/pypi/deap/1.4.4/json) | 未 pin；constraints 1.4.1 | **1.4.4** | 通用 wheel；新增强制依赖 `numpy`、`moocore` |
| [websockets](https://pypi.org/pypi/websockets/17.4/json) | ≥10.4；constraints 10.4 | **17.4** | ≥3.11；有 cp314 wheel；官方 changelog 已验证 3.14 兼容性 |

补充事实：

- [FastAPI 0.165.0 元数据](https://pypi.org/pypi/fastapi/0.165.0/json) 要求 `starlette>=1.6.0`，而 [constraints.txt:13–18](../../deploy/docker/constraints.txt#L13-L18) 固定 FastAPI 0.115.6、Starlette 0.41.3、Pydantic 2.10.4 等。不能只把 FastAPI 一行改成最新版；应重新解析 Starlette、Pydantic、pydantic-core、AnyIO、typing 扩展及新增依赖。
- [DEAP 1.4.4 元数据](https://pypi.org/pypi/deap/1.4.4/json) 新增 `moocore`。[moocore 0.3.2](https://pypi.org/pypi/moocore/0.3.2/json) 提供 `cp310-abi3` wheel，而非 `py3-none-any`；应把它写入**重新生成的传递依赖锁**，不要误加为 wtpy 的直接依赖。
- NumPy 2.5.0 官方[发布说明](https://numpy.org/doc/stable/release/2.5.0-notes.html)写明支持 Python 3.12–3.14，并包含大量过期弃用项；因此 NumPy 升级不能只做导入测试。
- websockets 官方[changelog](https://websockets.readthedocs.io/en/stable/project/changelog.html)在 16.0 记录“Validated compatibility with Python 3.14”；14.0 起默认启用新 asyncio 实现。当前 PushSvr 没有直接导入 websockets，但 Uvicorn 的 WebSocket 驱动仍需做集成回归。

**实施建议**：setup/requirements 表达直接依赖的兼容范围，constraints 或等效 lockfile 固定本次验证通过的完整直接+传递闭包；两处 pandas 声明必须同步，Docker 构建必须执行 `pip check`。不要把“全部最新版”理解成每次构建重新浮动解析。

### 3.3 Dockerfile 与 Compose

**确定改造：**

- [Dockerfile:2–3](../../Dockerfile#L2-L3) 默认是 `python:3.10-slim-bookworm@sha256:…`；[compose.yaml:3–11](../../compose.yaml#L3-L11) 的 `WTPY_BASE_IMAGE` 默认再次写死同一 3.10 镜像。两处必须同步改为选定的 Python 3.14 基础镜像，并在实施当天重新获取、验证新 digest；**不得沿用 3.10 digest，也不在本报告中臆造 3.14 digest**。

  > **更新（2026-11-29）**：实施阶段已选用 `python:3.14-slim-bookworm`（digest `e60ad028afdcdd14772a3d46decf0eaf616720f9102aeb4397a2045ff6718c3d`，对应 3.14.10），
  > `Dockerfile` 与 `compose.yaml` 两处已同步，镜像 tag `wtpy:0.9.9.3-py314`；构建工具链升至 pip 26.3 / setuptools 84.2.1 / wheel 0.48.0。
  > **镜像尚未在本机构建与运行**，本条状态是"改造完成、验证未完成"。
- [Dockerfile:14](../../Dockerfile#L14) 固定 pip 24.3.1、setuptools 75.6.0、wheel 0.45.1。评估日 PyPI 最新版分别为 [pip 26.3](https://pypi.org/pypi/pip/26.3/json)、[setuptools 84.2.1](https://pypi.org/pypi/setuptools/84.2.1/json)、[wheel 0.48.0](https://pypi.org/pypi/wheel/0.48.0/json)。可在验证后升级，但同样应固定到已验证版本，而非浮动 latest。
- [Dockerfile:19](../../Dockerfile#L19) 已使用 constraint 并执行 `pip check`，应保留；需要增加干净 3.14 环境的实际解析证明。
- [deploy/docker/README.md:7](../../deploy/docker/README.md#L7) 仍描述 Python 3.10，实施时应同步文档。

**仅需回归：**

- Compose 的 `init`、非 root 用户、`no-new-privileges`、`cap_drop`、日志轮转见 [compose.yaml:12–22](../../compose.yaml#L12-L22)；monitor 健康检查见 [compose.yaml:40–45](../../compose.yaml#L40-L45)；trading profiles 与共享卷见 [compose.yaml:47–90](../../compose.yaml#L47-L90)。没有发现这些配置因 Python 3.14 必须改写，但必须用新镜像做启动、健康检查、停止和卷恢复测试。
- [verify_runtime.py:15–24](../../deploy/docker/verify_runtime.py#L15-L24) 检查打包资产，[verify_runtime.py:26–54](../../deploy/docker/verify_runtime.py#L26-L54) 用 ldd 检查 SO，[verify_runtime.py:56–73](../../deploy/docker/verify_runtime.py#L56-L73) 实例化四类引擎。这是有用的烟雾测试，但**没有覆盖 pandas 重采样、PushSvr 实际 WebSocket 推送、优化器子进程或真实 datahelper 下载**。

## 4. ctypes 原生 wrapper 与 WtCoreDefs/WtDataDefs

### 4.1 常规动态库与回调 —— 标准 3.14 下仅需回归

- [PlatformHelper.py:18–37](../../wtpy/wrapper/PlatformHelper.py#L18-L37) 按 Windows/Linux 和位数选择 DLL/SO；[WtWrapper.py:28–47](../../wtpy/wrapper/WtWrapper.py#L28-L47) 与 [WtBtWrapper.py:28–47](../../wtpy/wrapper/WtBtWrapper.py#L28-L47) 用 `cdll.LoadLibrary` 加载并设置部分 `restype/argtypes`。
- 这些是原生 C ABI 边界，不是按 `cp314` 标签分发的普通 Python C 扩展；不能仅凭“没有 cp314 后缀”判断要重编，也不能仅凭“能 LoadLibrary”判断 ABI 正确。仍须核对目标 OS/CPU、C/C++ 编译器、结构布局、所有导出函数签名和回调生命周期。
- 长期回调多数保存为实例属性，例如 [WtBtWrapper.py:394–402](../../wtpy/wrapper/WtBtWrapper.py#L394-L402) 和 [WtWrapper.py:440–447](../../wtpy/wrapper/WtWrapper.py#L440-L447)，已有显式保留引用。同步调用中临时创建的回调仍应验证原生侧是否确实同步、是否可能延迟调用。
- Python 3.14 的 ctypes 已支持 free-threading，但这**不证明随包原生库及其回调在 3.14t 下线程安全**。首期建议限定标准 GIL 版本；3.14t 另立条件改造和专项压力测试。

### 4.2 `_pack_` / `_layout_` —— 条件改造，不能机械移动字段

[WtCoreDefs.py:28–98](../../wtpy/WtCoreDefs.py#L28-L98)、[WtCoreDefs.py:234–246](../../wtpy/WtCoreDefs.py#L234-L246)、[WtCoreDefs.py:277–292](../../wtpy/WtCoreDefs.py#L277-L292)、[WtCoreDefs.py:315–327](../../wtpy/WtCoreDefs.py#L315-L327)、[WtCoreDefs.py:347–359](../../wtpy/WtCoreDefs.py#L347-L359) 都把 `_pack_=8` 写在 `_fields_` 之后。

> **更新（2026-11-29）**：这五处 `_pack_ = 8` 已全部移到 `_fields_` 赋值之前（WtCoreDefs.py:30/236/279/317/349），
> 并由 `tests/integration/abi/test_mirror_types_are_fixed_width.py` 用 AST 守卫"必须在 `_fields_` 之前"以及"禁止 c_ulong 等平台相关类型"。
> 之所以需要 AST 守卫：本 CPython 在顺序错误时也可能给出相同尺寸，运行期检查抓不到；而 `c_ulong` 在 Windows 是 4 字节、LP64 上是 8 字节，
> 只有源码级检查能挡住 LP64 目标上的静默错位。

Python 3.14 官方 [ctypes 文档](https://docs.python.org/3.14/library/ctypes.html)明确：

- `_pack_` 必须在 `_fields_` 赋值前定义，否则没有效果；
- 非 Windows 上依靠非零 `_pack_` 选择 MSVC 兼容布局已弃用，计划 3.19 移除；若确实需要该布局，应显式设置 `_layout_='ms'`；
- 3.14 还修正了位域布局，使其更接近平台编译器默认行为。

因此不要简单把所有 `_pack_` 移到前面：那可能改变现有布局。正确顺序是先取得同一版本 WonderTrader 原生头文件，以 `sizeof`/`offsetof` 确认 ABI，再决定：

- 原生侧使用平台默认布局：保留平台默认，并用 golden test 证明是否可移除无效/弃用声明；
- 原生侧明确使用 MSVC 布局：在 `_fields_` 前设置 `_layout_='ms'`，需要 packing 时也提前设置 `_pack_`；
- 没有证据证明当前代码已触发 3.14 位域变更，故不把它写成确定故障。

### 4.3 NumPy 结构化 dtype —— 确定改造，发布阻断

[WtDataDefs.py:10–34](../../wtpy/WtDataDefs.py#L10-L34) 以列表形式创建结构化 dtype，未指定 `align=True` 或显式 offsets/itemsize。NumPy 官方[结构化数组文档](https://numpy.org/doc/stable/user/basics.rec.html#automatic-byte-offsets-and-alignment)说明：默认 `align=False` 会紧密排列字段；`align=True` 才按许多 C 编译器常用方式插入对齐填充，但仍不保证匹配任意 C 实现。

本次轻量布局复核得到：

| 结构 | ctypes 总大小 | NumPy itemsize | 已确认差异示例 |
|---|---:|---:|---|
| WTSTransStruct / NpTypeTrans | 112 | 104 | `index` 64 vs 60；`price` 80 vs 76；`askorder` 96 vs 88；`bidorder` 104 vs 96 |
| WTSOrdDtlStruct / NpTypeOrdDtl | 96 | 88 | `index` 64 vs 60；`price` 72 vs 68 |
| WTSOrdQueStruct / NpTypeOrdQue | 280 | 284 | `volumes` 80 vs 84；`qsize` 虽同为 offset 76，但 ctypes 为 `c_uint32`、NumPy 为 `int64` |

对应代码位置：

- WTSTransStruct 字段在 [WtCoreDefs.py:277–291](../../wtpy/WtCoreDefs.py#L277-L291)，dtype 在 [WtDataDefs.py:27–28](../../wtpy/WtDataDefs.py#L27-L28)，直接按该 dtype 解释原生缓冲区在 [WtDataDefs.py:233–240](../../wtpy/WtDataDefs.py#L233-L240)。
- WTSOrdDtlStruct 字段在 [WtCoreDefs.py:347–358](../../wtpy/WtCoreDefs.py#L347-L358)，dtype 在 [WtDataDefs.py:33–34](../../wtpy/WtDataDefs.py#L33-L34)，使用点在 [WtDataDefs.py:281–288](../../wtpy/WtDataDefs.py#L281-L288)。此外 ctypes 的 `index` 是 `c_uint64`，NumPy 是 `i8`， signedness 也应一致。
- WTSOrdQueStruct 字段在 [WtCoreDefs.py:315–326](../../wtpy/WtCoreDefs.py#L315-L326)，dtype 在 [WtDataDefs.py:30–31](../../wtpy/WtDataDefs.py#L30-L31)，使用点在 [WtDataDefs.py:329–336](../../wtpy/WtDataDefs.py#L329-L336)。除 `qsize` 宽度外，`side` 的 ctypes `c_int32` 与 NumPy `u4` 也不一致。

**建议修复方式**：不要仅猜 `align=True`。以经原生头文件确认的 ctypes 布局为准，为 NumPy dtype 显式给出 `names/formats/offsets/itemsize`，修正字段宽度与 signedness，并对所有结构断言：

- `np_dtype.itemsize == ctypes.sizeof(CStruct)`；
- 每个字段 `np_dtype.fields[name][1] == getattr(CStruct, name).offset`；
- 每个字段的类型宽度、字节序、signedness 与 C 声明一致；
- 用带独特哨兵值的缓冲区验证 `from_buffer`、`from_buffer_copy`、`np.frombuffer` 的逐字段读写结果。

该问题在 3.12 复核中已经存在，不能把它归因为 3.14；但升级到 NumPy 2.5.5 前必须修，否则“导入成功”仍可能产出错误的逐笔成交、委托明细和委托队列。

> **更新（2026-11-29）**：三个 dtype 已改为显式 `names/formats/offsets/itemsize`，`side`/`ttype`/`otype` 统一为 `uint32`，
> `OrdDtl.index` 为 `uint64`、Trans 的 `index/askorder/bidorder` 为 `int64`。四层一致性（C++ 头文件实测 / ctypes / NumPy / golden）现由
> `tests/integration/abi/` 与 `tests/integration/native/` 断言：512 / 88 / 280 / 96 / 112，逐字段偏移与有符号性全部匹配，
> 并用哨兵缓冲区做双向读写。该 ABI 结论只对 v0.9.9 头文件成立（见 validation 报告 §3）。

## 5. PushSvr：asyncio 跨线程/跨 loop —— 确定改造

### 5.1 代码事实

- [PushSvr.py:87–111](../../wtpy/monitor/PushSvr.py#L87-L111) 注册异步 WebSocket 路由，同时启动运行 `self.loop` 的后台线程。
- 后台线程在 [PushSvr.py:113–128](../../wtpy/monitor/PushSvr.py#L113-L128) 调用同步 `broadcast`。
- `broadcast` 在 [PushSvr.py:50–73](../../wtpy/monitor/PushSvr.py#L50-L73) 调用 `asyncio.get_event_loop()`；若没有 loop，就创建并设置一个新 loop，随后用 `ensure_future(ws.send_json(...))` 创建任务，在该 loop 上 `run_until_complete`，最后关闭它。
- WebSocket 的 `send_json` 是异步方法；FastAPI 官方[参考文档](https://fastapi.tiangolo.com/reference/websockets/)仍要求 await/在事件循环中执行。

Python 3.14 官方 [asyncio 移植说明](https://docs.python.org/3.14/whatsnew/3.14.html#asyncio)说明 `get_event_loop()` 不再隐式创建 loop、没有当前 loop 时抛出 `RuntimeError`。本代码的宽 `except` 会捕获它，所以不能误报为“3.14 一定在 get_event_loop 处未捕获崩溃”。真正的问题是：**临时创建的新 loop 不是 Uvicorn 正在运行、拥有这些 WebSocket 的 loop**；跨线程直接操作连接并在每次广播后关闭 loop，本来就存在错误和关闭后复用风险，3.14 只是让旧语义更严格。

### 5.2 必须实施的修复

1. 在 FastAPI lifespan/异步连接路径中，用 `asyncio.get_running_loop()` 捕获真正的服务 loop，并保存为不与现有 `loop()` 方法重名的字段。
2. 工作线程只负责取得消息快照；通过 `asyncio.run_coroutine_threadsafe(coro, server_loop)` 把发送协程提交回该 loop。Python 官方[跨线程调度文档](https://docs.python.org/3.14/library/asyncio-task.html#asyncio.run_coroutine_threadsafe)要求显式传入目标 loop。
3. 在服务器 loop 内异步执行连接快照与 `send_json`，处理断连和异常；删除每次广播创建/关闭 loop 的逻辑。
4. `active_connections` 当前在异步路由和后台线程间共享，[PushSvr.py:26–43](../../wtpy/monitor/PushSvr.py#L26-L43) 与 [PushSvr.py:63–68](../../wtpy/monitor/PushSvr.py#L63-L68) 的访问需要一致的同步/快照策略；现有 `threading.Lock` 也应使用 `try/finally`。
5. **不能简单改成 `asyncio.run(ws.send_json(...))`**：那仍是在另一个临时 loop 中操作服务器连接，没有解决所有权问题。

## 6. 三个优化器：Python 3.14 forkserver 风险 —— 条件改造

Python 3.14 官方[ multiprocessing 变更](https://docs.python.org/3.14/whatsnew/3.14.html#multiprocessing)说明：在除 macOS 外的 Unix 平台，默认启动方式由 `fork` 改为 `forkserver`；Windows/macOS 仍是 `spawn`。[启动方式文档](https://docs.python.org/3.14/library/multiprocessing.html#contexts-and-start-methods)还说明子进程不再继承全部父进程状态，spawn/forkserver 要求安全导入主模块、入口放在 `if __name__ == '__main__'` 中，并关注 pickle 能力。

| 模块与位置 | 当前行为 | 风险与改造条件 |
|---|---|---|
| [WtCtaOptimizer.py:441–464](../../wtpy/apps/WtCtaOptimizer.py#L441-L464) | 默认 `Manager().Value` 和默认 `Process`；target 是模块级 `start_task_group`，但参数含 `self.strategy_type` | target 本身有利于 pickle；策略类、`env_params`、Manager proxy 仍须可序列化。不能依赖 fork 后的内存继承 |
| [WtCtaGAOptimizer.py:102](../../wtpy/apps/WtCtaGAOptimizer.py#L102)、[WtCtaGAOptimizer.py:61–62](../../wtpy/apps/WtCtaGAOptimizer.py#L61-L62)、[WtCtaGAOptimizer.py:451–484](../../wtpy/apps/WtCtaGAOptimizer.py#L451-L484) | 构造时创建默认 Manager dict；模块导入时创建 DEAP 类型；默认 `Pool` 的 `map` 调用绑定方法 `self.evaluate_func` | 子进程重新导入时 DEAP 类型注册、绑定 optimizer 的 pickle、缓存代理共享和 pool 关闭都要实测 |
| [WtHftOptimizer.py:372–374](../../wtpy/apps/WtHftOptimizer.py#L372-L374)、[WtHftOptimizer.py:419–441](../../wtpy/apps/WtHftOptimizer.py#L419-L441) | 默认 Process 的 target 是绑定方法，间接携带整个 `self`；子任务读取 `strategy_type` 和 `env_params` | 自定义策略若定义在不可安全导入的脚本/交互会话中，forkserver/spawn 下会失败或行为不同 |

仓库示例已有主入口保护，例如 [demos/cta_optimizer/runOptmizer.py:115](../../demos/cta_optimizer/runOptmizer.py#L115)、[demos/cta_optimizer/runGAOptimizer.py:142](../../demos/cta_optimizer/runGAOptimizer.py#L142)、[demos/hft_optimizer/runOptmizer.py:36](../../demos/hft_optimizer/runOptmizer.py#L36)，这是必要条件，但不是完整 pickle/原生状态证明。

**建议：**

- 首选在库内局部使用 `ctx = multiprocessing.get_context('spawn')`，由同一个 ctx 创建 Manager、Process/Pool，形成 Windows/Linux 一致基线；`forkserver` 可作为 Linux 第二测试配置。不要在库导入时全局 `set_start_method`，避免改变宿主应用。
- 将策略类型、回调、配置等设计为可导入、可 pickle 的显式负载；避免传递已初始化的引擎、socket、文件句柄和依赖父进程内存的全局对象。原生库应在子进程内初始化并释放。
- 保留并显式关闭 Manager；GA 的 Pool 用上下文管理器或可靠 `close/join`，不要只依赖进程退出。
- 如果短期必须强制 `fork` 作为回退，应视为显式、临时且有线程风险的选择，而不是长期兼容方案。
- 3.14 文档还说明 forkserver 需要可写临时目录；较新的补丁文档描述了无此目录时回退 spawn 的行为，具体应以实际采用的 3.14 补丁版本为准。因此容器需以非 root 用户实测，不能假设各补丁行为完全相同。

之所以列为“条件改造”，是因为已有主入口保护、模块级 target 和可导入策略可能使部分路径直接工作；但“依赖隐式默认启动方式”本身必须在支持策略中消除，并补齐测试。

## 7. 数据分析代码：pandas 与 NumPy —— 确定改造

### 7.1 WtBtAnalyst / WtBtSnooper 的 pandas 重采样

pandas 官方 [2.2.0 迁移说明](https://pandas.pydata.org/docs/whatsnew/v2.2.0.html)弃用 `M/Q/Y`，推荐 `ME/QE/YE`；[3.0.0 迁移说明](https://pandas.pydata.org/docs/whatsnew/v3.0.0.html)进一步明确移除旧别名。因此 pandas 3.1.1 和备选 3.0.6 都需要修改。

在 wtpy 源目录共定位到四处：

| 文件 | 当前代码 | 修改 |
|---|---|---|
| [WtBtAnalyst.py:1761–1766](../../wtpy/apps/WtBtAnalyst.py#L1761-L1766) | 月度 `resample(rule='M', …, label='right', closed='right')` | `rule='ME'`，其余参数保持不变 |
| [WtBtAnalyst.py:1783–1788](../../wtpy/apps/WtBtAnalyst.py#L1783-L1788) | 年度 `rule='Y'` | `rule='YE'` |
| [WtBtSnooper.py:586–591](../../wtpy/monitor/WtBtSnooper.py#L586-L591) | 月度 `rule='M'` | `rule='ME'` |
| [WtBtSnooper.py:608–613](../../wtpy/monitor/WtBtSnooper.py#L608-L613) | 年度 `rule='Y'` | `rule='YE'` |

回归必须比较月度/年度分桶、右闭右标、收益累计、月末/年末时间输出和空数据，不只检查“不抛异常”。`build/lib` 中的同名副本是构建产物，应从 wtpy 源文件重新生成，不作为独立源文件手工维护。

### 7.2 WtHftOptimizer 使用已删除的 NumPy 别名

[WtHftOptimizer.py:275](../../wtpy/apps/WtHftOptimizer.py#L275) 当前为 `df_funds["closeprofit"].mean() * np.float(244)`。`np.float` 是早期内置 `float` 的别名，已从 NumPy 命名空间删除；目标 NumPy 2.5.5 下会在实际分析路径抛出 `AttributeError`。此处不需要 NumPy 标量，直接写成 `* 244` 或 `* float(244)` 即可。NumPy 官方[弃用/过期别名说明](https://numpy.org/doc/stable/release/1.24.0-notes.html#expired-deprecations)记录了该别名的移除。

除修复这一确定错误外，还应按 [NumPy 2.0 迁移指南](https://numpy.org/doc/stable/numpy_2_0_migration_guide.html)检查 NEP 50 类型提升对收益、波动率、夏普和回撤计算精度的影响，并与冻结基线做数值容差比较。

## 8. datahelper 可选依赖与 tqsdk 冲突 —— 条件改造

### 8.1 当前隔离点

[DHFactory.py:11–23](../../wtpy/apps/datahelper/DHFactory.py#L11-L23) 在 `createHelper` 分支内才导入具体实现；[DHTqSdk.py:1–5](../../wtpy/apps/datahelper/DHTqSdk.py#L1-L5) 才导入 tqsdk。因此不使用天勤的核心用户不应被它阻断。

同样采用外部 SDK 的还有 [DHBaostock.py:1–7](../../wtpy/apps/datahelper/DHBaostock.py#L1-L7)、[DHRqData.py:1–7](../../wtpy/apps/datahelper/DHRqData.py#L1-L7)、[DHTushare.py:1–6](../../wtpy/apps/datahelper/DHTushare.py#L1-L6)，MySQL helper 在 [MysqlHelper.py:1–4](../../wtpy/apps/datahelper/db/MysqlHelper.py#L1-L4) 导入 pymysql。它们应作为独立 extras/测试配置审查；rqdatac 等还应核对供应商当前 Python 3.14 支持，不以 PyPI 可安装代替服务验证。

### 8.2 硬冲突与可行轨道

[tqsdk 3.10.6 PyPI 元数据](https://pypi.org/pypi/tqsdk/3.10.6/json)明确列出 `pandas<3.1,>=1.1.0`；[pandas 3.1.1](https://pypi.org/pypi/pandas/3.1.1/json) 显然不满足该区间。依赖解析器无法在同一环境同时满足这两项，`pip check` 也不应被绕过。

| 方案 | 依赖组合 | 适用场景 | 限制 |
|---|---|---|---|
| 核心最新版 + 天勤隔离 | 核心 pandas 3.1.1；天勤独立 venv/镜像使用 pandas <3.1 | 推荐长期架构，核心可继续升级 | 跨进程数据交换和两套镜像需运维 |
| 单环境兼容轨道 | pandas **3.0.6** + tqsdk 3.10.6；NumPy 可选 2.5.5 | 必须同进程使用 DHFactory('tqsdk') | pandas 不是绝对最新版；仍需改 `ME/YE` 和做完整测试 |
| 核心不用天勤 | pandas 3.1.1，不安装 tqsdk | 最简单核心升级 | 应把可选依赖文档化，防止环境误装 |

[pandas 3.0.6 元数据](https://pypi.org/pypi/pandas/3.0.6/json)要求 Python ≥3.11，3.14 下 NumPy ≥2.3.3，并有 Linux x86-64 cp314 wheel；它与 tqsdk 的 `pandas<3.1` **消除了已识别的直接版本冲突**，但不等于天勤全部传递依赖、登录和下载已通过 3.14 测试。

建议在 setup extras 或独立 requirements/constraints 中表达这些互斥轨道，并在安装文档明确“不要在天勤兼容环境强制升级 pandas 3.1.1”。

## 9. 测试方案与验收门槛

### 9.1 当前覆盖缺口

按 `tests/**`、`test/**`、`test_*.py` 检索，仅发现 [demos/test_datafactory/test_datafact.py](../../demos/test_datafactory/test_datafact.py)，它在 [第 7–24 行](../../demos/test_datafactory/test_datafact.py#L7-L24) 直接认证并下载 Baostock 数据，不是离线、可重复的完整单元测试集。Docker verify_runtime 是有益补充，但覆盖边界见 3.3。

### 9.2 必做测试矩阵

至少覆盖：当前生产基线、标准 CPython 3.14；Linux x86-64 和实际支持的 Windows/macOS；Linux 同时测默认 forkserver 与显式 spawn。3.14t 只在原生线程安全得到证明后另加。

| 测试层 | 必做内容 | 通过标准 |
|---|---|---|
| 依赖/打包 | 干净环境、仅 wheel 安装、构建 wtpy wheel、`pip check`、记录完整 freeze；分别验证核心和 tqsdk 轨道 | 无解析冲突；cp314/abi3 制品匹配；原生资产未丢失 |
| 解释器兼容 | 以弃用告警为错误运行导入和核心路径；检查标准库及其他 pandas/NumPy 过期 API | 无新增异常/弃用阻断，结果与基线一致 |
| ABI | 所有 Structure 的 sizeof、逐字段 offset、宽度、signedness、字节序；哨兵缓冲区；回调和释放 | ctypes/NumPy/原生 C 三方一致，无越界、错位或悬垂回调 |
| 原生引擎 | 扩展现有 ldd/实例化自检；固定数据的 CTA/HFT 回测、tick/bar/逐笔数据读取 | 输出与已确认基线逐字段一致；引擎正常释放 |
| pandas | WtBtAnalyst 与 WtBtSnooper 共用 golden fixtures；覆盖月/年边界、空集、闰年、右闭右标 | `ME/YE` 结果与预期一致，收益及时间字段无回归 |
| PushSvr | 真 Uvicorn loop；后台线程推送、多客户端、group 过滤、断连、慢客户端、突发消息、关闭 | 无 cross-loop/event-loop-closed 错误；消息、分组与关闭行为正确 |
| Optimizer | 三个模块在 spawn/forkserver 下运行最小真实任务；自定义策略、Manager 计数、DEAP 缓存、失败清理 | 无递归启动/pickle 错误；结果完整，进程无泄漏，原生库在子进程正确初始化 |
| datahelper | 每个被支持 SDK 的独立安装、导入、认证、少量下载；天勤单独 `pip check` | 不污染核心依赖；实际服务路径成功或明确标注不支持 |
| Docker/Compose | build、verify_runtime、monitor healthcheck、trading profile 仿真、停止、备份恢复、回滚 | 镜像不可变、健康检查通过、卷可恢复、回滚可用 |

### 9.3 上线硬门槛

只有以下全部满足才可把状态改为“可上线”：

1. Python 3.14 的真实依赖解析、`pip check`、打包与原生加载通过；
2. ABI 断言及固定回测 golden 全部通过；
3. 三处优化器和 PushSvr 的真实 3.14 集成测试通过；
4. 核心/天勤轨道没有混合安装冲突；
5. Docker 监控、仿真、备份恢复和回滚演练通过；
6. 明确记录测试镜像 digest、依赖 lock、原生库版本、操作系统和 Python 补丁版本。

**这些条件在本次评估时尚未全部完成。**

## 10. 分阶段上线建议

1. **阶段 0：冻结基线**  
   保留当前 3.10 镜像和 lock；保存固定 tick/bar/逐笔数据、回测输出、月度/年度结果。记录 WonderTrader 原生库版本和 C/C++ ABI。
2. **阶段 1：离线兼容改造**  
   修 D1–D6；为 Optimizer 增加显式 context；为 datahelper 建立互斥依赖轨道。此阶段不接生产。
3. **阶段 2：CI 与原生验证**  
   先跑纯 Python/打包，再跑 ABI、原生回测、pandas、PushSvr、Optimizer。任何 ABI 或 golden 差异都停止推进，不用“平均值接近”替代字段级正确性。
4. **阶段 3：隔离 Docker 与监控灰度**  
   新镜像独立构建并运行 verify_runtime；先灰度 monitor，再运行无柜台回测/仿真。保持 [部署文档第 68–72 行](../../deploy/docker/README.md#L68-L72) 的不可变镜像、独立环境和备份原则。
5. **阶段 4：datakit/CTA 仿真，最后才考虑实盘**  
   先 datakit，再 CTA 仿真；真实交易通道必须单独审批。保持 CTA `restart: no`，避免未验证恢复导致重复报单。
6. **天勤并行轨道**  
   若采用隔离方案，独立发布天勤环境；若采用同环境 3.0.6，则把它标为兼容版本而非“pandas 最新版”。后续只有 tqsdk 官方放宽约束并完成测试后，才升级到 pandas ≥3.1。
7. **回滚**  
   不覆盖旧镜像和卷；发现错位数据、WebSocket 推送异常、子进程失败或收益差异时立即切回旧镜像，保留现场和新增数据以便比对。

## 11. 本次核验使用的一手来源

### Python 3.14 官方

- [What’s New in Python 3.14](https://docs.python.org/3.14/whatsnew/3.14.html)：asyncio `get_event_loop`、multiprocessing 默认 forkserver、ctypes 位域/free-threading。
- [multiprocessing：启动方式与主模块安全导入](https://docs.python.org/3.14/library/multiprocessing.html#contexts-and-start-methods)。
- [asyncio：事件循环](https://docs.python.org/3.14/library/asyncio-eventloop.html#asyncio.get_event_loop)。
- [asyncio：run_coroutine_threadsafe](https://docs.python.org/3.14/library/asyncio-task.html#asyncio.run_coroutine_threadsafe)。
- [ctypes：Structure、_pack_、_layout_、from_buffer](https://docs.python.org/3.14/library/ctypes.html)。

### 依赖官方文档

- [NumPy 2.5.0 release notes](https://numpy.org/doc/stable/release/2.5.0-notes.html)。
- [NumPy structured arrays：offsets/alignment](https://numpy.org/doc/stable/user/basics.rec.html#automatic-byte-offsets-and-alignment)。
- [NumPy 1.24：过期别名移除](https://numpy.org/doc/stable/release/1.24.0-notes.html#expired-deprecations)与[NumPy 2.0 迁移指南](https://numpy.org/doc/stable/numpy_2_0_migration_guide.html)。
- [pandas 2.2.0：弃用 M/Q/Y](https://pandas.pydata.org/docs/whatsnew/v2.2.0.html)。
- [pandas 3.0.0：移除旧别名](https://pandas.pydata.org/docs/whatsnew/v3.0.0.html)。
- [websockets changelog 与 asyncio 升级说明](https://websockets.readthedocs.io/en/stable/project/changelog.html)。
- [FastAPI WebSocket 参考](https://fastapi.tiangolo.com/reference/websockets/)。

### PyPI 包元数据

- 关键冲突与兼容轨道：[tqsdk 3.10.6](https://pypi.org/pypi/tqsdk/3.10.6/json)、[pandas 3.1.1](https://pypi.org/pypi/pandas/3.1.1/json)、[pandas 3.0.6](https://pypi.org/pypi/pandas/3.0.6/json)。
- 关键 3.14 制品与要求：[NumPy 2.5.5](https://pypi.org/pypi/numpy/2.5.5/json)、[FastAPI 0.165.0](https://pypi.org/pypi/fastapi/0.165.0/json)、[websockets 17.4](https://pypi.org/pypi/websockets/17.4/json)、[DEAP 1.4.4](https://pypi.org/pypi/deap/1.4.4/json)、[moocore 0.3.2](https://pypi.org/pypi/moocore/0.3.2/json)。
- 旧 pin 制品清单：[pandas 1.3.5](https://pypi.org/pypi/pandas/1.3.5/json)、[NumPy 1.23.5](https://pypi.org/pypi/numpy/1.23.5/json)、[websockets 10.4](https://pypi.org/pypi/websockets/10.4/json)。
- 其余直接依赖与构建工具的精确版本 JSON 已在 3.2、3.3 表内逐项链接。

---

**最终判断（2026-11-29）：Python 3.14 升级目标已达成** —— D1–D6 全部完成，C1/C3 收尾，C2 在标准 GIL 下完成；
本地 Windows 3.14.6 与 ryzen Linux 3.14.10 的整库验收均 EXIT=0，容器/Compose 最终 91/91 pass（0 fail/0 blocked）。
证据见 [validation 报告](python-3.14-upgrade-validation.md) §8.3/§8.4。

> **但这不等于生产上线批准，以下边界必须同时引用**：
> 1. 回滚演练基线是**上一轮验证镜像**，不是旧生产稳定版；
> 2. **未真实下单、未接真实行情**（交易阶段为固定数据模拟，`network=none`、`egress_blocked=true`）；
> 3. **未覆盖生产镜像与生产卷**（独立 project/端口/卷，生产 8099 未触碰）；
> 4. 仓库**不自带可运行 CTA 策略**，容器验收使用 `deploy/validation/mock` 策略 overlay；
> 5. 3.14t（free-threading）未测；真实账号数据下载未测；8 个随附库无版本信息仍属弱证据。
> 生产上线仍需单独审批与上述边界的补齐。
