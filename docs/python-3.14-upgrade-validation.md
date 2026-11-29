# wtpy Python 3.14 升级 —— 原生 ABI 与离线集成验证报告

> 编写：linux-integration 代理（2026-11-29）
> 本文是 `docs/python-3.14-upgrade-assessment.md`（改造前评估，保留为历史快照）之后的**执行态证据记录**。
> 判定口径：只有本文件里写明"已验证"并附可复现命令/输出的事实才算证据；其余一律标注为未验证。

## 1. 结论摘要

| 项目 | 状态 | 证据位置 |
| --- | --- | --- |
| WonderTrader 版本匹配（头文件 ↔ 随附 `.so`） | **已验证** | §3、`tests/integration/libs/` |
| ABI 布局（header / C++ / ctypes / NumPy 四层一致） | **已验证** | §4、`tests/integration/abi/`、`native/` |
| C++ `static_assert` 编译验证 | **已验证**（g++ 13.3.0, WSL Ubuntu 24.04） | §3.5 |
| 依赖锁定与离线解析 | **已完成**（34 生产锁 + 7 测试锁与 PyPI 最新非 yanked 稳定版一致；3.14 Linux x86-64 全 wheel；`pip check` 与 Linux dry-run 通过） | `docs/python-3.14-dependency-validation.md` |
| 离线集成测试入口 | **已交付**（84 passed / 1 skipped，跑在 3.14.6 上） | §5 |
| 随附 `.so` 的 Linux 加载核验 | **已验证**（WSL 3.12.3 + ryzen **3.14.10** 双环境 13/13 dlopen；ldd 全满足、glibc ≤2.17、5 库自报 v0.9.9、两宿主 size 与 **sha256 前 16 位**一致——不是全摘要） | §3.6、§3.6.1 |
| tqsdk 隔离轨（3.14.6 + tqsdk 3.10.6 + pandas 3.0.6） | **已验证（无真实下载）**：全 wheel、`pip check`、真实 SDK 导入、私有 API 签名核对；隔离环境 datahelper 114 passed + 7 xfail | §6、§7.10 |
| Linux 运行态：`import wtpy` / 原生引擎 | **已验证**：3.14.10 进程内 `import wtpy`、优化器子进程内原生引擎、容器内 `verify_runtime status=ok`（四引擎独立 PID）均通过；仅宿主非容器自检受 `/var/lib/wtpy/cta` 需 root 限制（环境） | §8.3、§8.4、§7.16 |
| Docker 镜像构建/容器运行 | **已通过（最终）**：无缓存 build 成功、镜像自检 PASS（`verify_runtime status=ok`、四引擎各自独立 PID）、`run_all` **91/91 pass，0 fail / 0 blocked，EXIT=0**。镜像 Id `sha256:ba650b0a…52e741e`，`RepoDigests=[]`（本地 build 未 push）；回滚基线 `e20a346d…` 是另一镜像，不可互替 | §7.9、§8.4 |
| docker_runtime 测试套件 | **已全绿，docker-review 最终复核通过**（**131 passed / 5 daemon-skip / 0 failed**；35 锁 / 14 直接 pin / 元数据一致） | §7.8、§7.9 |
| monitor_auth 测试套件 | **已落地并纳入必需目录**（**65 passed**；结构/过期校验 + 16 字节默认 key + 离线签发→解密→check_auth 全链路） | §7.8 |
| 本地验收（docker+auth+monitor 合计） | **206 passed / 5 skip / 0 failed**（131+65+10），可放行到**容器阶段**（不等于容器已验证） | §7.9 |
| GA/HFT Linux 挂死修复 | **修复已交付、最终独立复审中**：根因是原生 `WtBtEngine` 同进程二次构造 SIGSEGV(exit 11) + Pool 第二次 map 丢任务反复重建 worker；改为"一评估一进程"显式 process map。Windows 42 passed + 2 skip（×3 次）、ryzen **44 passed**、review **36 passed**，GA/HFT forkserver 聚焦通过 | §6、§8.2 |
| 本地整库验收（Windows 3.14.6） | **已通过（最终一跑）**：11 套件 + C++ 门，**EXIT=0，350 s，732 passed / 10 skipped / 4 xfailed**（日志 `evidence/final_local_acceptance.txt`） | §8.0 |
| **Linux 整库验收（ryzen 3.14.10）** | **已通过**：11 套件 + C++ 门，**EXIT=0，125 s，728 passed / 14 skipped / 4 xfailed**（日志 `evidence/final_linux_acceptance.txt`） | §8.3 |

本阶段的目标是"先把证据闭环和入口准备好"，这个目标已达成；**尚未**宣称 wtpy 在 Linux 上整体可用。

## 2. 环境

| 组件 | 版本 | 说明 |
| --- | --- | --- |
| CPython | 3.14.6（MSC v.1944, 64-bit） | 仅用 `D:/code/wtpy/.venv/Scripts/python.exe`，全程未 pip |
| 隔离 CPython | 3.14.6 | `.venv-tqsdk314`：tqsdk 3.10.6 + pandas 3.0.6，仅用于天勤隔离轨（主环境未装 tqsdk） |
| numpy | 2.5.5 | |
| pandas | 3.1.1 | M→ME、Y→YE 相关改造由 pandas-analytics 代理负责 |
| pytest | 9.2.0 | |
| C++ 编译器（本机） | 无 | `g++`/`clang++`/`cl`/`gcc` 均不在 PATH |
| C++ 编译器（WSL2） | g++ 13.3.0（Ubuntu 24.04, x86-64） | 与随附 ELF64 库同为 LP64 目标 ABI |
| 参考源码 | `D:/code/wondertrader`（只读） | HEAD `1e7c9193`，`git describe` = `v0.9.9-28-g1e7c9193` |
| 随附原生库 | `wtpy/wrapper/linux/*.so`（13 个） | 另有 `wrapper/x64`、`wrapper/x86` 的 13 个 DLL |

`README` 里的 Docker 基座已被 docker-runtime 代理从 Python 3.10 升到
`python:3.14-slim-bookworm`（digest `e60ad028afdcdd14772a3d46decf0eaf616720f9102aeb4397a2045ff6718c3d`，
对应 3.14.10；镜像 tag `wtpy:0.9.9.3-py314`）。

**补丁版本口径（重要）**：本机 `.venv` 是 **3.14.6**，Docker 基座是 **3.14.10**，两者不相等，本文统一写作
**3.14.x**；任何"通过"只对其实际跑过的补丁版本成立——本目录的测试跑在 3.14.6 上，镜像内结论要等镜像内实跑，
不宣称补丁级一致。评估文档第 3 节仍写着 3.10 基座，该段已过时（本轮已在其 §0 与 §3.3 添加更新注记）。

## 3. 原生版本匹配证据链

单一证据都不够：头文件文本、二进制版本串、Python 镜像三者必须能互相咬合。下面五条构成本阶段使用的闭环。

### 3.1 上游标签与提交被固定

```
tag  v0.9.9  ->  bac153c64fa6cf8c7f5d13d8a439ccf98f403274
```

`tests/integration/libs/test_abi_provenance.py` 直接比对 `git rev-parse v0.9.9^{commit}` 与该常量，标签被重打即失败。

### 3.2 参考头文件与标签逐字节一致

```
git diff v0.9.9 HEAD -- src/Includes/WTSStruct.h        # 空
git diff v0.9.9 HEAD -- src/Includes/WTSTypes.h          # 空
git diff v0.9.9 HEAD -- src/Includes/WTSMarcos.h         # 空
```

因此本机读到的头文件布局就是 `v0.9.9` 的布局，不含本地修改。测试同时检查工作区干净（未被就地改动）。

### 3.3 随附二进制的身份

13 个 `.so` 全部为 `ELF64`、little-endian、`e_machine=62 (EM_X86_64)`、`e_type=3 (ET_DYN)`，
且都不是 `cpython-`/`abi3` 命名的扩展模块（纯 C ABI 动态库，与解释器版本无关）。

版本串 `WT_v0.9.9` 只出现在其中两个库里：

| 库 | 字节数 | `WT_v0.9.9` |
| --- | ---: | :---: |
| libWtPorter.so | 2,904,224 | ✅ |
| libWtExecMon.so | 2,139,936 | ✅ |
| libWtBtPorter.so | 2,235,640 | — |
| libWtDataStorage.so | 1,547,704 | — |
| libWtDtPorter.so | 1,425,920 | — |
| libWtDtServo.so | 1,276,952 | — |
| libTraderDumper.so | 903,736 | — |
| libCTPLoader.so | 842,224 | — |
| libCTPOptLoader.so | 797,168 | — |
| libWtDtHelper.so | 778,984 | — |
| libWtMsgQue.so | 487,432 | — |
| libWtDataStorageAD.so | 438,896 | — |
| libWtRiskMonFact.so | 80,800 | — |

结论口径要准确：**用 `grep` 找字符串只能命中 2 个库，但主动调用 `get_version()` 可以拿到 5 个库自报的完整版本**
（`UNIX v0.9.9 Build@Dec 31 2023 …`，见 §3.6）。其余 8 个库没有任何版本信息，其归属靠
"同批次目录集合 + 构建时间戳接近 + 版本串不矛盾"推断，属于**弱证据**，不能单独作为匹配证明（见 §7）。

ryzen 上 `/home/ubuntu/wt-linux-verify/wondertrader` **不能**作为来源：它是更旧的副本且带本地修改，
与这里的 tag/commit 对不上，用它反推随附库版本会得出错误结论。

### 3.6 Linux 侧补充核验（WSL2，可复现，非最终门槛）

`tests/integration/libs/probe_linux_native.sh` 在 WSL2 Ubuntu 24.04（glibc 2.39, x86_64）里对 13 个库做只读探测，
原始输出存档于 `tests/integration/evidence/linux_native_probe_wsl2.txt`，并由
`tests/integration/libs/test_linux_probe_evidence.py` 逐项断言（防止存档被手改或与库清单脱节）：

| 检查 | 结果 |
| --- | --- |
| `ldd` 未满足依赖 | **0 个**（13/13 全满足） |
| 所需最高 glibc 符号版本 | **2.17**（bookworm 2.36、Ubuntu 24.04 2.39 均满足） |
| 导出动态符号数 | 21（RiskMonFact）～ 4239（WtPorter），全部非零 |
| Linux 进程 `dlopen` | **13/13 成功**（`LD_LIBRARY_PATH=wrapper/linux`） |
| `get_version()` | 5 个 porter 家族库自报 **`UNIX v0.9.9`**，构建时间为 `Dec 31 2023 22:42:33`–`22:48:20`（同一批次） |
| 未混淆 C 入口 | `create_cta_context` / `create_hft_context` / `create_ext_parser` / `initialize` / `start` / `write_log` / `register_parser_callbacks` 等 |

这比 §3.3 只靠 grep 版本串更强：**5 个库能主动报出 `v0.9.9`**，且时间戳集中在同一分钟级批次；
仍无版本信息的 8 个库（CTP 装载器、TraderDumper、WtDataStorage/AD、WtDtHelper、WtMsgQue、WtRiskMonFact）
按"弱证据/同批次推断"处理，不升级措辞。

两条必须写明的限制：

1. 该环境里的 Python 是 **3.12.3**，不是 3.14。这些库是纯 C ABI（非 `cp314` 扩展），dlopen 成功证明的是
   ELF 依赖与 glibc 兼容性，**不证明 3.14 解释器下的调用行为**；3.14 进程内加载仍以 ryzen 为最终门槛。
2. 引擎没有真正启动（没有配置、策略工厂与柜台/数据插件）。"能 dlopen" 与 "能跑一次回测" 是两件事。

#### 3.6.1 ryzen 真实 3.14 进程内核验（PASS，字节一致）

ryzen-deployment 在 ryzen 上用 **conda-forge CPython 3.14.10**（`~/wt-validation/py314`，binutils 装在隔离前缀里）
对 `/home/ubuntu/wtpy/wtpy/wrapper/linux` 的 13 个库做了只读探测（目录未复制、未修改）：

| 判据 | 结果 |
| --- | --- |
| `ldd` 缺失依赖 | 0 |
| 最高 GLIBC 符号 | 2.17（≤ 目标 2.36） |
| `nm -D` 导出数 | 21～4239，全非零 |
| `ctypes.CDLL`（**Python 3.14.10 进程内**） | **13/13 成功** |
| `get_version()` | 5 个 porter 家族库返回 `UNIX v0.9.9 Build@Dec 31 2023 22:42:33`–`22:48:20` |

**字节一致性**：两宿主分别记录的 size 与 sha256（WSL 为完整摘要、ryzen 为 16 位前缀）经
`tests/integration/libs/test_ryzen_probe_crosscheck.py` 逐库比对，**13/13 完全一致**，
因此"ryzen 上的 PASS"确实针对仓库里这套文件，而不是另一份构建。存档：
`evidence/linux_native_probe_ryzen_py314.txt`（对端报告，标注来源）。

这让"3.14 进程内能否加载随附 .so"从"未验证"变为"已验证"。仍未覆盖：`import wtpy`、引擎实例化、回测输出——
这部分需要 Docker daemon（当前被权限阻断）或进一步隔离运行。

附注：`libWtPorter.so` **不导出** `get_last_error`，只导出 `get_version`；无条件调用 `get_last_error` 的探针会
`AttributeError`（对端第一版即如此），本仓库探针只调 `get_version`。

### 3.4 头文件语义

* `src/Includes/WTSStruct.h`：行 22 起 `#pragma pack(push,1)` 只包住旧版 `WTSBarStructOld`/`WTSTickStructOld`；
  **行 90 起 `#pragma pack(push,8)`** 才包住 `WTSBarStruct`/`WTSTickStruct`/`WTSOrdQueStruct`/`WTSOrdDtlStruct`/`WTSTransStruct`。
* `src/WtDataStorage/DataDefine.h` 的 `pack(push,1)` 只影响存储记录，**不是** ctypes 镜像的来源（易误判点）。
* `MAX_EXCHANGE_LENGTH=16`、`MAX_INSTRUMENT_LENGTH=32`（`WTSMarcos.h`）。
* `WTSBSDirectType`/`WTSTransType`/`WTSOrdDetailType` 均为 `uint32_t`（`WTSTypes.h:351/361/369`）。
* `CtxHandler` 是 `typedef unsigned long`（`WtPorter/PorterDefs.h:25`），**不是** `void*`；
  所以 Python 侧用 `c_ulong` 承载句柄在 Windows(4B) 与 Linux(8B) 上都是对的，不要"改成 c_void_p"。

### 3.5 编译器验证（关键补齐项）

`tests/integration/native/abi_static_assert.cpp` 直接 `#include "WTSStruct.h"` 并对全部尺寸、`alignof`
和字段偏移做 `static_assert`。在本机经 WSL Ubuntu 24.04 的 **g++ 13.3.0（x86-64, LP64）** 实测：

```
$ bash tests/integration/native/run_abi_static_assert.sh
native compiler absent; using WSL distro 'Ubuntu' (x86-64 Linux target ABI)
headers:  D:/code/wondertrader/src/Includes
g++ (Ubuntu 13.3.0-6ubuntu2~24.04.1) 13.3.0
WTSTickStruct   size=512
WTSBarStruct    size=88
WTSOrdQueStruct size=280 volumes@80 qsize@76
WTSOrdDtlStruct size=96 index@64 price@72
WTSTransStruct  size=112 index@64 price@80 askorder@96 bidorder@104
ABI static_assert suite: OK
$ echo $?
0
```

这条输出是"Python 侧偏移量 = C++ 编译器对真实头文件产生的偏移量"的唯一直接证明。两个 `-W` 警告
（`WTSBarStruct` 构造函数里的 `memset`、`PERIOD_NAME` 未使用）来自上游头文件本身，与本次改造无关。

脚本在找不到编译器时**退出码 3（BLOCKED）**并明确打印"NOT compiler-verified"，不会把"没测"伪装成"通过"。
本机 Windows 上没有原生 C++ 工具链，脚本自动回退到 WSL；pytest 侧
（`tests/integration/native/test_abi_static_assert_runs.py`）在本机会跳过，原因见 §7.4。

## 4. ABI 四层一致性

| 结构 | header（C++ 实测） | ctypes | NumPy dtype | 关键字段 |
| --- | ---: | ---: | ---: | --- |
| WTSTickStruct | 512 | 512 | 512 | 全字段断言 |
| WTSBarStruct | 88 | 88 | 88 | **12 个成员逐字段**（含匿名联合别名 hold/bid@72、add/ask@80） |
| WTSOrdQueStruct | 280 | 280 | 280 | `volumes = uint32_t[50] @ 80`、`qsize @ 76` |
| WTSOrdDtlStruct | 96 | 96 | 96 | `index = uint64 @ 64`、`price @ 72` |
| WTSTransStruct | 112 | 112 | 112 | `index = int64 @ 64`、`ttype @ 72`、`side @ 76`、`price @ 80`、`volume @ 88`、`askorder @ 96`、`bidorder @ 104` |

三个目标结构与你给出的验收值完全一致（280/80、96/64、112/64/80/96/104）。

### 4.1 有符号性

`side`/`ttype`/`otype` 一律 `uint32_t`（wxs 无符号），`WTSOrdDtlStruct.index` 是 `uint64_t`，
`WTSTransStruct.index/askorder/bidorder` 是 `int64_t`。ctypes 侧已全部使用定宽类型；
NumPy 侧用显式 `offsets`+`itemsize` 定义，不再依赖隐式对齐。

### 4.2 两个必须写进说明的差异

1. **WTSBarStruct 的匿名联合（现已全字段闭合）**：头文件 12 个成员依次是
   `date@0(reserve_@4, time@8)`、`open@16/high@24/low@32/close@40/settle@48`、`money@56`、`vol@64`、
   匿名联合 `{hold|bid}@72`、匿名联合 `{add|ask}@80`。**12 个成员的 offset 与宽度全部有 C++ `static_assert`，
   golden 里逐条记录，Python 侧逐字段断言，两个 field-level skip 已消除。**
   ctypes/NumPy 对其中 4 个成员换了名字（`reserve_`→`reserve`、`money`→NumPy `turnover`、
   `vol`→NumPy `volume`、`hold`→NumPy `open_interest`、`add`→`diff`），
   该映射写在 golden 的 `ctypes_name`/`numpy_name` 字段里，并有专门测试按映射断言——
   **不再用"跳过"回避命名差异，也不会把重命名当成合法变更放过**。
   仍需注意：按名字互相读（`arr["turnover"]` vs `bar.money`）是调用方约定，测试只保证映射与字节。
2. **NumPy 与 ctypes 的字段顺序必须按位置比较**：`np.frombuffer` 按字节偏移绑定记录，
   名字对不上不影响解码，但会影响 `arr["turnover"]` 这类按名取值。测试用"位置 + 名字映射"双重断言，
   Bar 也走同一套，不再豁免。

## 5. 已交付的测试资产（`tests/integration/`，全部新增）

```
tests/integration/
├── conftest.py                     # sys.path 注入、marker 注册、repo_root/golden/wondertrader_src fixture
├── collect_evidence.py             # 只读取证：环境、golden、四层布局差异、ELF 身份、上游 tag 一致性
├── run_offline.sh                  # 离线入口（自动选择 .venv/Scripts/python.exe 或 .venv/bin/python）
├── README.md                       # 结构、命令、marker、边界与"golden 只能随原生重建一起改"的规则
├── evidence/
│   └── wondertrader_v0.9.9_abi_evidence.json   # 本次取证快照（机器可读）
├── abi/
│   ├── golden_abi_wondertrader_v0_9_9.json     # 权威布局 + provenance（tag/commit/头文件/pack/长度常量）
│   ├── test_ctypes_layout.py                   # 尺寸/偏移/宽度/有符号性 vs golden；三个目标布局显式钉住
│   ├── test_numpy_dtype_parity.py              # itemsize、字段数/顺序、逐字段偏移与宽度 vs ctypes
│   ├── test_abi_roundtrip.py                   # 哨兵值双向读写（ctypes 写→np 读、np 写→ctypes 读）+ 短缓冲拒绝
│   └── test_mirror_types_are_fixed_width.py    # AST 守卫：禁止 c_ulong/c_long 等平台相关类型、校验 _pack_ 顺序
├── libs/
│   ├── test_bundled_libraries.py               # 13 个库的集合、ELF64/EM_X86_64/ET_DYN、非解释器扩展、版本串一致
│   └── test_abi_provenance.py                  # tag→commit、头文件 diff 为空、pack(8) 范围、宏、typedef、
│                                               #   以及"头文件声明顺序/类型 == golden"的解析断言
├── native/
│   ├── abi_static_assert.cpp                   # 真正的 C++ static_assert（尺寸/alignof/全部偏移）
│   ├── run_abi_static_assert.sh                # 原生编译→运行；无编译器则 exit 3 (BLOCKED)
│   ├── wsl_build.sh                            # WSL 内部编译助手（wsl.exe 会丢嵌套引号，故独立成文件）
│   ├── test_abi_static_assert_runs.py          # pytest 门：编译器输出必须含实测尺寸/偏移，BLOCKED 时 skip
│   └── README.md                               # 复现方式、环境变量、失败含义
└── offline/
    └── test_offline_smoke.py                   # 断网（socket 打桩）导入 wtpy 与各 wrapper、getModule 路径、
                                                #   并扫描集成测试树禁止出现联网库导入
```

marker：`abi` / `libs` / `provenance` / `offline` / `native`。默认入口只跑这五类，不触发任何网络或原生引擎。

### 5.1 运行方式与本次结果

```bash
# 全库验收（本地曾通过但已撤回为发布依据，见 §8；Linux 复跑见 tests/integration/linux_rerun_matrix.md）
bash tests/integration/run_repo_acceptance.sh
bash tests/integration/run_repo_acceptance.sh --list          # 列出套件
SUITES="abi integration" bash tests/integration/run_repo_acceptance.sh

# 全量离线（推荐入口）
bash tests/integration/run_offline.sh

# 等价的手工命令
.venv/Scripts/python.exe -m pytest tests/integration -q

# 单类
.venv/Scripts/python.exe -m pytest tests/integration -m abi -q
bash tests/integration/native/run_abi_static_assert.sh     # C++ 断言，0=通过 3=BLOCKED

# 取证快照
.venv/Scripts/python.exe tests/integration/collect_evidence.py --json
```

本次结果：

* `python -m pytest tests/integration -q`：**84 passed, 1 skipped**（唯一 skip = native 门：本机 Python 子进程无法启动 WSL，
原因见 §7.4；Bar 的 2 个字段级 skip 已随全字段断言消除）。
* `bash run_offline.sh`（默认 deselect `native`）：**84 passed, 0 skipped, 1 deselected**。

### 5.2 这些测试能挡住什么

* 有人把头文件换成别的 tag：`test_abi_provenance` 立刻红（tag→commit + diff 为空）。
* 有人把 `_pack_ = 8` 写到 `_fields_` 之后：AST 守卫直接红（CPython 会静默忽略，尺寸可能碰巧不变——这正是 native-abi 代理指出的坑）。
* 有人把 `c_uint32` 换成 `c_ulong`：Windows 上 `sizeof` 仍然是 4，测试若不查源码就会放过；AST 守卫在 Windows 上也能抓住（LP64 上会变成 8 字节）。
* NumPy dtype 与 ctypes 不一致：itemsize/偏移/有符号性/往返哨兵值四类断言同时覆盖。
* 把联网依赖塞进集成测试：`test_no_network_imports_in_integration_tree` 扫描源码导入。
* 随附库被替换成 32 位或非 x86-64：ELF 头断言直接红。

## 6. 其他代理交付的证据（按其报告记录，本代理未复跑）

| 代理 | 报告结果 | 纳入方式 |
| --- | --- | --- |
| dependency-audit | 34 项生产锁 + 7 项测试锁与评估日 PyPI 最新非 yanked 稳定版差异为零；普通 CPython 3.14 Linux x86-64 全 wheel 可行；`pip check` 与 Linux dry-run 通过；`h11==0.16.0` 即最新、`pytest-timeout 2.5.0` 已 yank 故 `2.4.0` 正确、`pytz`/`itsdangerous` 确为 monitor 所需、移除 `six` 合理 | 报告：`docs/python-3.14-dependency-validation.md` |
| native-abi | `tests/abi` **137 项全绿**（含 `_layout_='ms'` 双属性 + fresh 解释器 warning-as-error + AST 守卫）；Bar88/Tick512/Trans112/OrdQue280/OrdDtl96；显式 dtype offsets 与 signedness 已修；`_pack_` 顺序用 AST 守卫 | 与本文 §4 的独立测试互为交叉验证 |
| pandas-analytics | 仅 4 处 M/Y→ME/YE；`tests/analytics` 在 3.14/3.1.1 全绿（交付时 21 项，**本代理 2026-11-29 独立复跑为 24 passed**）；另用 pandas 2.3.3 旧版 golden 双向等效 | 整库集成时复跑；数字按当前快照记录 |
| pushsvr-async | 捕获 Uvicorn running loop、`run_coroutine_threadsafe`、移除临时 loop、5s 发送超时；**groupid 类型接缝已完成**（int→str；None/bool/float/空串等无效订阅被忽略且保持原状态），新增真实 4 客户端 × numeric/string/未订阅/无效值 回归；`tests/monitor` 最新**连续两次 10 passed**，本代理独立复跑 **10 passed** | 组授权与"未订阅也收全量"是**明确既有产品策略**，不改；集成时仍需审查"单 server_loop"假设与共享 ASGI send 并发语义；**monitor-auth 缺陷当前仍是红**（见 §7.8） |
| datahelper-compat | **4 红已双平台修复**：六处 JSON 写入改为显式 UTF-8 并做字节级读回；`module_import_clean` 改为按告警来源归因并新增子进程取证。主环境 **124 passed / 1 optional skip / 4 xfail**、隔离 tqsdk **129 passed + 4 xfail**、ryzen Linux **124 / 1 / 4**（原 4 红 + 新增取证 5 项全过） | xfail 由 **7 降到 4**，剩余 4 条为迁移前既有缺陷；1 个 skip 是 `real_sdk` 条件集成；**真实账号下载仍未验** |
| ga-hft-optimizer + ga-hft-review | GA/HFT 第二轮修复已交付：**1/4 MiB 管道**边界、**fail-fast**、**Manager** 生命周期、**手续费**口径、
   **pandas 警告**处理；新增**真实 `ET_HFT` tick 成交与绩效回放**（明确不是用 `ET_CTA` 冒充）。生产 `tests/optimizer_ga_hft` **Windows 42 passed + 2 skip**、ryzen **44 passed** | **Linux 挂死已定位并修复**：原生 `WtBtEngine` 同进程二次构造 → SIGSEGV(exit 11)，Pool 第二次 map 丢任务并反复重建 worker；改为"一评估一进程"显式 process map。HFT 清理 `wait` 异常已修；独立复审 **36 passed**，正做**最终复审（新实现）**，
   复审已收尾：reviewer 更新 6 条旧断言后 **36 passed**，生产 36 passed，无新回归 |
| cta-optimizer + cta-review | **Linux 已闭环**（根因：无模板时 `'{}'` → Linux 原生 root logger null → SIGABRT；补合法默认 `root/info/sinks=[]` 与回退测试，默认不落盘）。显式 spawn、纯配置 payload、模块级 worker、子进程内原生引擎 init/finally 释放、父进程 join + `Manager.shutdown` + 异常传播。**双平台数字**：Windows 生产 35 + 独立复审 34 全绿；**ryzen spawn 35、forkserver 35、review 34 全绿**，原 `exitcode=6`（SIGABRT）消失、无残留。两个 P2 已第二轮复审关闭（8 worker/2 组仅 2 子进程 `[1,1]`、`worker_num<=0` 抛 `ValueError` 无副作用、fail-fast sibling <15s 清理）。默认 `sinks=[]` **不落盘**，远程验证只在隔离目录进行 | **仍保留的限制**：P3 级限制见 `docs/python-3.14-cta-review.md`；局部/`__main__` 策略类不支持是 spawn 固有明确限制；**Linux forkserver 已实测绿；GA/HFT 的 forkserver 挂死已随"一评估一进程"修复**（见 §8.2，等最终复审） |
| core-review | v2 确认 CoW 与 PushSvr 分组两个 P2 已关闭；独立复跑 **163 项核心测试 + C++ `static_assert`** 通过；PushSvr groupid 接缝复核通过（`tests/monitor` 10 passed ×2） | 与 §3.5/§4 的 ABI 结论相互印证；核心运行态仍以 Linux 为准；**monitor-auth 是独立未关红项**（§7.8），不属 core-review 范围 |
| docker-runtime / ryzen-deployment | **已完成**：基座 digest `sha256:e60ad028…6718c3d`（`3.14.10-slim-bookworm`）经 registry API 复核；ryzen 无缓存 build 成功、镜像自检 `verify_runtime status=ok`、容器全链路 **91/91 pass / 0 fail / 0 blocked / EXIT=0**，含 monitor/WS、VAL-17 token、trading 16、VAL-16 卷、停止清理、备份恢复 19、回滚 6 | 计入 §7.9、§8.4；边界（回滚基线、未真实下单、mock 策略）见 §8.4 |
| docker-runtime | 基座 3.14-slim-bookworm（digest 见 §2）、tag `wtpy:0.9.9.3-py314`、`verify_runtime` 本地平台无关检查全过（34 锁、13 直接元数据、5 结构 106 字段） | Linux 内 porter/ldd/引擎仍未实测 |

**限制要如实写**：以上数字来自各代理自报，本文不复述为"我已验证"；且 pandas-analytics 记录了一个
**迁移前就存在**的真实缺陷——空 `closes.csv` 路径在进入 resample 前因 `closetime` 是 object dtype 抛 `TypeError`，
不能算到 M/Y 别名改造头上，应作为已知限制单独跟踪。

## 7. 未验证项与限制（不得当成通过）

1. **随附 `.so` 已在真实 3.14.10 进程内 dlopen 成功（13/13），但仍未"跑起来"**：WSL 3.12.3 与 ryzen 3.14.10
   两处独立核验、字节一致（§3.6/§3.6.1）。**后续已补验**：`import wtpy`（3.14.10）、优化器子进程内原生引擎实际运行、
   容器内四引擎独立 PID 自检均通过（§8.3/§8.4）；未覆盖的只剩真实行情/真实下单场景。
2. **8 个库没有任何版本信息**（CTPLoader/CTPOptLoader/TraderDumper/WtDataStorage/WtDataStorageAD/WtDtHelper/WtMsgQue/WtRiskMonFact），
   只能算同批次推断；5 个 porter 家族库已由 `get_version()` 自报 `v0.9.9`（§3.6）。
3. ~~Docker 镜像未 build、compose 未起~~ **已解决**：无缓存 build 成功、镜像自检 OK、容器全链路 91/91（§8.4）。
4. **pytest 的 C++ 门在本机会 skip**：WSL 拒绝由 Python 子进程发起的 `wsl.exe`（`Wsl/E_ACCESSDENIED`），
   而 shell 入口可以跑通（§3.5）。因此证据来自 `run_abi_static_assert.sh` 的实测输出，不是 pytest 的绿灯；
   在 Linux CI 上该门会原生编译并通过。
5. **tqsdk 的结论已更正为"可隔离共存"**：隔离 CPython 3.14 + tqsdk 3.10.6 + pandas 3.0.6 有可用 wheel，
   但主环境的 pandas 3.1.1 无法与其共存；datahelper-compat 正在隔离环境实测。
   此前"3.14 无解"的说法作废，最终报告不得沿用。
6. 无凭据的真实数据下载未测（datahelper 只做了离线/桩测试）。
7. ~~整库集成验收未执行~~ **本地曾通过，但已撤回为发布依据**（§8）：Windows/3.14.6 下 11 套件 + C++ 门 EXIT=0（691/7/7），
   而 ryzen Linux 仍有 4 套件红（§8.2），本地结果不得外推。
   GA/HFT 修复与复审均已收尾（36/36），docker-review 最终复核通过，PushSvr groupid 与 monitor-auth 均收尾。
8. **docker_runtime / monitor-auth 两条历史红均已消除（保留过程记录）**：
   本代理在 **3.14.6 主环境**最新实测 **131 passed / 5 skipped / 0 failed**（5 个 skip 均为
   "requires a Docker daemon"，属条件集成）。
   - **已解决（环境）**：`test_installed_wtpy_metadata_matches_setup_py` 先前因"已安装元数据 13 vs setup.py 14"失败。
     根因不是声明缺失，而是**仓库根的旧 `wtpy.egg-info` 抢占 sys.path**；dependency-audit 用 editable reinstall +
     重新生成 `egg_info` 修复后，同一解释器在仓库根与非仓库 cwd 都读到 **14** 个直接 pin
     （第 14 个是 `pycryptodome==4.6.0`），本代理复核 `importlib.metadata` 确为 14，相关测试转绿。
   - **已修复（产品，monitor-auth）**：`check_auth` 现在先 `json.loads` 再取 `expiretime`，并补了结构与过期校验；
     新增 `tests/monitor_auth`（**65 passed**，本代理独立复跑确认），`tests/docker_runtime` 随之 **131 passed / 5 skipped / 0 failed**。
     **seckey 缺陷已关闭**：默认 seckey 改 **16 字节**，加入显式 key 校验，并补了"签发→解密→`check_auth`"的完整离线测试。
     **明确未覆盖**：认证的 HTTP 全链路、DataMgr 全链路仍未验；**容器内 token 链路已由 VAL-17 覆盖**（16B/15B/32B 签发校验、日志不泄密）；既有 session/CBC 信任模型未改（这不等于安全加固）。
   docker-review 早前报告 125 passed / 5 daemon-only skipped，是 `pycryptodome` pin 与 monitor 扫描之前的快照；
   数字差异按各自时点记录，不互相覆盖。
9. **容器全链路最终通过（91/91，EXIT=0）**：产品缺陷修复后，ryzen 上 `run_all.sh --skip-build` 全绿：
   `latest-per-case {"pass": 91}`、**0 fail、0 blocked**；构建与镜像自检在同一轮的上一跑通过
   （`--no-cache --pull`，镜像 `wtpy:0.9.9.3-py314-val-20261129t1050z`，容器内 Python 3.14.10）。
   自检要点：`python -VV` 3.14.10、ctypes LP64、`pip check` clean、**`verify_runtime status=ok`**、
   **四个引擎各自独立子解释器（PID 互不相同：288/297/306/314）**。
   阶段级结果：00 环境隔离 10、15 compose 离线断言 4、50 monitor/WS 10、55 VAL-17 token 12、
   60 trading（datakit+cta running、`exchange.membin` 非空、`network=none`、固定数据两遍 `trades_sha256` 一致、
   `egress_blocked=true`）16、65 VAL-16 卷属主 8、70 停止清理 6、80 备份恢复 19、90 回滚演练 6。
   **边界（都写进 §8.4）**：回滚基线只是"上一轮验证镜像"(`sha256:e20a346d2ed1…`)，不是旧生产稳定版；
   未真实下单/接行情；未覆盖生产镜像与生产卷；仓库不自带可运行 CTA 策略，验收用 `deploy/validation/mock` overlay。
10. **Docker 权限已不再阻断（B1 解除）**：ryzen 上已完成 build 与容器全链路实跑（镜像 Id `sha256:ba650b0a…52e741e`）。
   基座 digest 仍可作参照：`sha256:e60ad028…6718c3d` 的 amd64 子清单标注
   `org.opencontainers.image.version=3.14.10-slim-bookworm`、config `ENV PYTHON_VERSION=3.14.10`。
   该基座 digest 证明"基座是 3.14.10"；构建产物以其 **Image Id `sha256:ba650b0a…52e741e`** 标识（本地未 push，`RepoDigests=[]`），
   与基座 digest 属不同对象。
11. **外部前置项：B0 与 B1 均已解除**：
   - **B0（远程通道）— 已通过直连 MCP 解除，不再阻塞**：DSH 原生 mcp-client(tabby) 仍 disconnected，但
     Tabby 桌面 MCP（`http://127.0.0.1:3001`）在线；ryzen-deployment 用 `deploy/validation/tools/tabby_mcp.py`、
     `tabby_exec.py` 直连 JSON-RPC，**枚举到 36 个工具**并取得新 SSH 会话
     `cefff3a3-2c3c-4e28-a0ec-34bbd443d76f`（`sshConnected=true`）。ryzen 本身未重启，
     `~/wt-validation/py314`（3.14.10）与既有证据完好。**不需要为原生工具重启宿主**。
     仍要如实写：§3.6.1 的 ryzen 数字仍是"该次执行"的证据，本代理尚未在新会话里重跑一遍。
   - **B1（Docker daemon）— 已解除**：ryzen 上已完成 `docker build` 与容器全链路运行（见 §7.9）。
     回滚演练 6 项已通过，但基线是**上一轮验证镜像**而非旧生产稳定版，边界见 §8.4。
   两者均已解除；Linux 运行态与容器/Docker 验收均已完成（§8.3、§8.4）。
12. **ryzen 上有一个既有、非本任务创建的 checkout** `/home/ubuntu/wtpy`（HEAD `45afe76`，未跟踪 `deploy/` 等）：
   13 个 `.so` 就在其中。任何人不得改动该目录；ryzen 侧验证一律在隔离副本 `~/wt-validation/` 内进行。
13. **没有任何真实账号下载**：datahelper 全套（含隔离轨的 114 项）都是离线/桩测试，**没有**用真实凭据登录天勤、
   Baostock、Tushare、RqData 并下载数据。私有 API 签名核对证明"接口形状对得上"，不证明"服务端能返回数据"。
   因此"tqsdk 隔离轨已验证"的准确含义是：依赖可共存 + 导入可用 + 签名匹配 + 离线套件全绿，**不含真实下载**。
14. **CTA 已双平台闭环**（见 §6/§8.2）：Windows 35 + review 34；ryzen spawn 35、forkserver 35、review 34 全绿，
    原 SIGABRT（exitcode=6）消失、无残留，默认 `sinks=[]` 不落盘。**GA/HFT 的 Linux 挂死已修复、等 GA 最终复审**，与 CTA 无关。
15. ~~Linux 真实运行态仍红 2 套件~~ **已修复并在最终验收中通过**（§8.3，EXIT=0）：GA 挂死根因定位为原生 `WtBtEngine` 同进程二次构造 SIGSEGV(exit 11)
    + Pool 第二次 map 丢任务重建 worker，改为"一评估一进程"显式 process map（Windows 42+2skip×3、ryzen 44、review 36 绿）；
    datahelper（124/1/4）、CTA（35/35/34）此前已转绿。**复审通过后必须按当前完整树重跑本地 11 套件 + ryzen 11 套件 + C++ 门**。
    本地 691 passed **不得外推**；整库验收已撤回为发布依据，**不得标可上线**。
16. ~~`verify_runtime` 两条受限~~ **已解除**：容器内自检 `status=ok`、四个引擎各自独立子解释器（PID 288/297/306/314），
    多引擎 root logger 冲突已修复；卷属主以 uid 10001 在容器内验证（VAL-16 通过）。
    **仅剩环境限制**：宿主非容器自检因引擎硬编码 `/var/lib/wtpy/cta` 需 root，属环境而非产品缺陷。
17. ~~全新 venv 安装未证明~~ **已闭环**：dependency-audit 在 ryzen 从零 venv + 同一锁安装 **35 包成功**，
    `pip check` 与 import 均通过，证明不依赖预装包。根因是 **8.26 MB 的 pydantic-core simple 页面在 40 s 内多次截断**；
    pip 26.2.2 / 26.3 均可解析，cp314 manylinux wheel 未被 yanked，**锁未改**；
    以 `--timeout 180 --retries 10` 实测改善。因此 `ResolutionImpossible` **不再算源码/依赖阻塞**。
    **容器内 clean install 已随镜像构建成功**（35 包安装完毕）；超时/重试参数已写入构建脚本，
    B1 已解除，后续只需在缺陷修复后的重跑中复核。
18. ~~`_layout_='ms'` 缺失~~ **已修复**：五个结构现在 `_layout_ = "ms"` 与 `_pack_ = 8` 双属性、且都在 `_fields_` 之前；
    新增 fresh 解释器 warning-as-error 测试与 AST 守卫，`tests/abi` 由 130 → **137**（Windows 与 ryzen 3.14.10 隔离副本均 137 绿）；
    Linux 上旧包 5 条布局警告在新源码下降为 0，sizeof/dtype 不变。
    **尚未在 3.19 验证**：非 Windows 的 `_layout_='ms'` 选择计划在 3.19 移除，届时需改由平台默认布局；
    C++ `static_assert` 证据（§3.5）仍是布局正确性的独立依据，不能只依赖 Python 侧警告消失。

## 8. 整库验收记录（本地 + Linux 均通过）

> **状态**：2026-11-29 最终双平台整库验收**均通过**。
> Windows 3.14.6：11 套件 + C++ 门，EXIT=0，350 s，**732 passed / 10 skipped / 4 xfailed**。
> ryzen 3.14.10：同一脚本、同一 11 套件 + C++ 门，EXIT=0，125 s，**728 passed / 14 skipped / 4 xfailed**（§8.3）。
> 历史记录（撤回期与修复过程）保留在 §8.2，不再作为当前状态。
> 容器/Compose：**91/91 pass，0 fail / 0 blocked，EXIT=0**，镜像自检 `verify_runtime status=ok`（§8.4）。
> 其边界（回滚基线非生产稳定版、未真实下单/行情、未覆盖生产镜像与卷、CTA 用 mock 策略 overlay）见 §8.4。

### 8.0 本地记录（Windows / 3.14.6，最终一跑）

命令：`bash tests/integration/run_repo_acceptance.sh`（主 `.venv`；未修改、未删除任何断言）。
原始日志：`tests/integration/evidence/local_acceptance_run1.txt`。

| 套件 | 结果 |
| --- | --- |
| abi | 130 passed（快照；`_layout_='ms'` 修复后为 137） |
| analytics | 24 passed |
| datahelper | 109 passed, 1 skipped, 7 xfailed（快照；修补后为 124/1/4） |
| integration | 84 passed, 1 skipped |
| monitor | 10 passed |
| monitor_auth | 65 passed |
| optimizer_cta | 32 passed |
| optimizer_ga_hft | 36 passed（快照；新实现后 Windows 42+2skip、ryzen 44） |
| optimizer_ga_hft_review | 36 passed |
| docker_runtime | 131 passed, 5 skipped |
| optimizer_cta_review | 34 passed |
| native-static-assert（C++ 门） | **ok**，g++ 13.3.0（Ubuntu 24.04 / WSL2） |

**最终一跑：732 passed / 10 skipped / 4 xfailed，EXIT=0，耗时 350 s**（日志 `evidence/final_local_acceptance.txt`）。
10 个 skip 全部是条件集成：docker_runtime 5（无 daemon）、datahelper 1（无 tqsdk 的 real_sdk 条件）、
integration 1（pytest 内 C++ 门因 Python 子进程无法启动 WSL；该门在脚本层已单独执行并通过）、
optimizer_ga_hft 2、optimizer_ga_hft_review 1；4 个 xfail 是 datahelper 迁移前既有缺陷。

7 个 skip 全是条件集成，不是失败被吞：
- `docker_runtime` 5 个："requires a Docker daemon"；
- `datahelper` 1 个：主环境未装 tqsdk 的 `real_sdk` 可选条件；
- `integration` 1 个：pytest 内的 C++ 门（Python 子进程无法启动 WSL）——该门在脚本层**已单独执行并通过**，
  所以这个 skip 不代表 ABI 未验证。

**边界**：这一节只记录**本地 Windows / CPython 3.14.6** 的整库通过；Linux 侧已在 §8.3 单独整库通过
（含真实 CTA/HFT 优化与 ET_HFT tick 回放）。两者都**不等于 Docker/容器通过**——容器已实跑但为
容器/Compose **91/91 pass、0 fail/0 blocked、EXIT=0**（§8.4），边界见 §8.4。

### 8.1 ryzen 运行态验收所需的最终输入（已执行，结果见 §8.3）

1. **冻结源码包**：把当前工作树（含 `tests/`——它仍是未跟踪文件，必须显式打包）以目录拷贝或 `git archive` 交给
   ryzen，落到 `~/wt-validation/src-<run>`；不得在 `/home/ubuntu/wtpy` 原地跑。
2. **3.14.10 解释器与依赖**：沿用 `~/wt-validation/py314`，按锁安装 `pytest`/`numpy`/`pandas`/`psutil`/
   `XlsxWriter`/`PyYAML`/`chardet`/`fastapi`/`uvicorn`/`websockets`/`pycryptodome` 等；
   `.pylibs`/`.wheels` 里的 cp314 制品可离线安装。
3. **C++ 门**：ryzen 宿主无 g++，需在 conda 前缀安装 `gxx_linux-64`（无需 sudo）或换有 g++ 的宿主；
   否则 `run_abi_static_assert.sh` 会如实 exit 3 (BLOCKED)。
4. **运行顺序**：`bash tests/integration/native/run_abi_static_assert.sh` →
   `.venv/bin/python -m pytest tests/ -q`（或逐必需套件）→ `deploy/docker/verify_runtime.py` 的非容器分支
   （`import wtpy` + `ctypes` 加载 + 引擎实例化）。
5. **引擎冒烟资产**：WonderTrader 配置、最小固定行情（tick/bar 各一份）、策略工厂与柜台/数据插件，
   以及一份**基线回测输出**用于逐字段 golden 比较（无基线就无法判定"一致"）。
6. **forkserver 显式验证**：Linux 3.14 下用 `multiprocessing.get_context('forkserver')` 跑一次
   `tests/optimizer_cta`/`tests/optimizer_ga_hft` 的最小任务，确认子进程内原生引擎 init/finally 与无残留进程。
7. ~~权限前提~~ **已满足**：B0 直连 MCP 通道可用、B1（docker 权限）已解除；容器 5 项已全部执行并通过（§8.4）。

### 8.2 ryzen Linux 矩阵（历史：从 7 绿/4 红到全绿的修复过程，2026-11-29）

主机 ryzen / Ubuntu 24.04.5 / kernel 6.8.0-151 / x86_64 / 8 核；解释器 `~/wt-validation/venv-0621z`；
冻结源码 `~/wt-validation/src-20261129t0621z`；C++ 用 conda-forge `gxx_linux-64`（g++ 16.2.0，无 sudo）。
原始证据：`deploy/validation/evidence/linux-native-run-20261129.md`，日志在 `~/wt-validation/logs/`。

**11 绿**（GA 修复后并入；最终独立复审未完成，暂不放行）：

| 项 | 结果 |
| --- | --- |
| C++ ABI static_assert | 编译+运行 OK（g++ 16.2.0） |
| tests/abi（`_layout_='ms'` 修复后） | **137 passed**（Windows 与 ryzen 3.14.10 隔离副本均绿；旧包 5 条 warning → 新源码 0 条；sizeof/dtype 不变） |
| tests/analytics | 24 passed |
| tests/integration | 75 passed, 10 skipped |
| tests/monitor | 10 passed |
| tests/monitor_auth | 65 passed |
| tests/docker_runtime | 124 passed, 12 skipped |
| tests/datahelper（修复后） | **124 passed, 1 skipped, 4 xfailed**（六处 JSON 写入显式 UTF-8 + 字节级读回；`module_import_clean` 按告警来源归因并加子进程取证） |

另有两条 Linux 侧通过：13 个 shipped `.so` 在 3.14 进程内 **13/13 dlopen**（GLIBC≤2.17、5 库自报 v0.9.9）；
**forkserver 子进程探针 PASS**（normal/exception/fail-fast 三例、无残留）。

**原 2 红（GA 挂死、GA-HFT-review 1 failed）均已修复，等最终复审**：

| 套件 | 现象 | 责任模块 |
| --- | --- | --- |
| tests/optimizer_ga_hft（修复后） | **Windows 42 passed + 2 skip（×3 次；本代理复跑 42+2skip/83 s）、ryzen 44 passed**；GA/HFT forkserver 聚焦通过。根因：原生 `WtBtEngine` 同进程二次构造 SIGSEGV(exit 11)、Pool 第二次 map 丢任务重建 worker；改为"一评估一进程"显式 process map | — |
| tests/optimizer_cta（修复后） | **Windows 35 passed；ryzen spawn 35 passed、forkserver 35 passed** | — |
| tests/optimizer_cta_review（修复后） | **Windows 34 passed；ryzen 34 passed**，原 `exitcode=6`（SIGABRT）消失、无残留 | — |
| tests/optimizer_ga_hft_review（修复后） | **36 passed**（本代理复跑 36/129 s；HFT 清理 `wait` 异常已修）；**新实现的最终独立复审仍在进行**，未出结论前不计为放行 | ga-hft review |

要点：**forkserver 基本探针通过 ≠ GA 在 forkserver 下可用**——真实 GA 用例在 forkserver 下同样挂死。
**CTA 的 Linux SIGABRT 根因**：无模板时传入 `'{}'` 使 Linux 原生 root logger 为 null，进而 SIGABRT（Windows 容忍）。
修复方式：提供合法默认 `root/info/sinks=[]` 并补回退测试。**默认 `sinks=[]` 不落盘、不写任何日志文件**，
远程验证在隔离目录内进行（不触碰 `~/wtpy` 与共享运行目录，无残留进程）。
datahelper 的 4 红已在双平台修复：主环境 `124 passed / 1 skipped / 4 xfailed`（xfail 由 7 降到 4）、
隔离 tqsdk `129 passed + 4 xfail`、ryzen Linux `124 passed / 1 skipped / 4 xfailed`（原 4 红 + 新增取证 5 项通过）。
**真实账号下载仍未验证**，xfail 剩余 4 条为迁移前既有缺陷。
清理只按自有 PID 执行（`pkill -TERM` 后子进程与 pytest 归零，无残留）。

**宿主无法覆盖**：`verify_runtime` 非容器路径受限——C++ 引擎硬编码 `/var/lib/wtpy/cta`，无 root 时
`boost::filesystem::create_directories: Permission denied` → `Aborted (core dumped)`；本机 uid≠10001，
卷属主语义无法在宿主验证。容器内自检、卷属主、token、WebSocket、trading profile 仍需 B1 解除。

**clean-install 已闭环（原记录保留）**：早前全新 venv 曾在 40 s 内报 `ResolutionImpossible`；
dependency-audit 复核后确认这是**网络侧分页截断**（8.26 MB 的 `pydantic-core` simple 页面），
不是依赖无解。在 ryzen 从零 venv + **同一锁**安装 **35 包成功**，`pip check` 与 import 通过；
`--timeout 180 --retries 10` 可稳定复现该结果，**锁未改**。docker-runtime 正在把超时/重试写入 Docker 构建。

复跑清单见 `tests/integration/linux_rerun_matrix.md`（每个套件的命令、基线、责任模块、判定规则）。

### 8.3 ryzen 最终 Linux 整库验收（2026-11-29，EXIT=0）

环境：ryzen / Ubuntu 24.04.5 / x86_64 / **CPython 3.14.10**（conda 前缀，复用既有 venv，未重复安装依赖）；
源码树 `~/wt-validation/final-20261129T0852Z/tree`；C++ 门用 conda-forge **g++ 16.2.0**。

| 套件 | 结果 |
| --- | --- |
| abi | 137 passed |
| analytics | 24 passed |
| datahelper | 124 passed, 1 skipped, 4 xfailed |
| integration | 85 passed（native gate 测试在 Linux 上真实编译并通过，故无 skip） |
| monitor | 10 passed |
| monitor_auth | 65 passed |
| optimizer_cta | 35 passed（含真实最小 CTA 优化） |
| optimizer_ga_hft | 44 passed（含真实 ET_HFT tick 成交与绩效回放） |
| optimizer_ga_hft_review | 44 passed |
| docker_runtime | 126 passed, 13 skipped（daemon 相关条件） |
| optimizer_cta_review | 34 passed |
| native-static-assert | ok，g++ 16.2.0（conda-forge） |

**合计 728 passed / 14 skipped / 4 xfailed，EXIT=0，耗时 125 s**（日志 `evidence/final_linux_acceptance.txt`）。
与本地 732/10/4 的差异仅为平台条件集成（Linux 多出 daemon 相关 skip，integration 的 C++ 门测试在 Linux 真实执行）。

**远程源码树的来源与校验**（不是"就地跑仓库"）：
- 归档 `tree.txz` sha256 `28e7bc2bb0dd801f…6186a77`（本地构包、远程解码校验一致）；
- `demos/` 从 `src-20261129t0621z` 复制，**179/179 文件 sha256 与本地清单一致**；
- `wtpy/wrapper` Python 模块单独上传，sha256 `eba69fe6…374e1` 一致；13 个 `linux/*.so` 与本地 sha256 一致；
- 补齐 `.dockerignore`/`.gitignore`/`MANIFEST.in`/`README.md`/`LICENSE`，逐文件 sha256 与本地一致；
- 参考 WonderTrader 用**上游 clone 的 v0.9.9**（tag 对象 `bac153c64…`、commit `f2a84ed4`），头文件 git blob 与本地参考一致（`WTSStruct.h ca9bd6a4…`）。
  **限制**：远程 HEAD == tag，所以"HEAD(1e7c9193) 也与 tag 逐字节一致"这条仍是本地结论（§3.2）。
- 未执行 Docker；未下载真实行情；未连接柜台。

### 8.4 ryzen 容器/Compose 最终验收（2026-11-29，91/91，EXIT=0）

证据：`deploy/validation/evidence/docker-fix-acceptance-20261129.md`、
`deploy/validation/evidence/docker-run-20261129/steps-final.jsonl`（**91 行全部 pass**）；
ryzen 原始日志 `~/wt-validation/run-20261129t1050z/{report,logs}`。

对象与隔离：树 `~/wt-validation/docker-fix-20261129t1050z/tree`（cp 自已校验 final 树，覆盖最新 Dockerfile/compose/deploy 与
`tests/docker_runtime`；722 文件 / 132 MB / 11 套件，`demos.sha256` 179 条全 OK）；project `wtpy-val-20261129t1050z`、
端口局域 `127.0.0.1:18099`、7 个独立卷；**生产 8099 与 `~/wtpy` 未被触碰**；权限用 `sg docker -c`（未 sudo）。
镜像 `wtpy:0.9.9.3-py314-val-20261129t1050z`（`--no-cache --pull`），容器内 **Python 3.14.10**。
**镜像身份（只读核实）**：
- tag：`wtpy:0.9.9.3-py314-val-20261129t1050z`
- **Image Id**：`sha256:ba650b0af0a519b69f0c6ded3ce97df0b1961f26a366f9991d2ada0d952e741e`
- `RepoDigests=[]`：本地 build、未 push，因此没有 registry digest 可记；**唯一不可变标识就是上面的 Id**。
- Size `835455383`，Created `2026-11-29T19:20:59.871373489+08:00`
- **回滚基线是另一个镜像** `sha256:e20a346d2ed1…`（上一轮验证镜像），与本镜像**不可互替**。
- 证据：`deploy/validation/evidence/docker-fix-acceptance-20261129.md`。

| 阶段 | 结果 |
| --- | --- |
| 20 无缓存构建 | 构建成功（上一轮快照 BLOCKED：无运行中旧镜像可快照，属预期） |
| 30 镜像自检 | PASS 4 / FAIL 0：`python -VV` 3.14.10、ctypes LP64、`pip check` clean、**`verify_runtime status=ok`** |
| 00 环境/隔离 | 10 pass |
| 15 compose 离线断言 | 4 pass |
| 50 monitor `/hasbt` + 真实 WS | 10 pass |
| 55 VAL-17 token | 12 pass |
| 60 trading | **16 pass**：datakit/cta running、`exchange.membin` 非空、`network=none`、固定数据两遍 `trades_sha256=fe6cdb7e…` 完全一致、`egress_blocked=true`、日志无 Traceback、无柜台交互标记 |
| 65 VAL-16 卷属主 | 8 pass（6 个生产卷，uid 10001 非 root 写） |
| 70 停止/子进程清理 | 6 pass |
| 80 卷备份/恢复 | 19 pass（sha256 一致） |
| 90 回滚演练 | 6 pass |

**native engines（四个独立子解释器，PID 互不相同）**：`live_engine` 288、`backtest_engine` 297、
`datakit_engine` 306、`data_servo` 314，全部 `status=ok`——证明「每引擎独立子解释器」修复生效
（原多引擎同进程 root logger 冲突已消除）。

**必须随结果一起写的边界**：
1. 回滚基线 `wtpy:prod-snapshot-20261129t1050z` 是**上一轮验证镜像**（`sha256:e20a346d2ed1…`），
   **不是旧生产稳定版**；不得当作生产回滚证明。
2. **未真实下单、未接真实行情**；交易阶段是固定数据模拟（`network=none`、`egress_blocked=true`）。
3. **未覆盖生产镜像与生产卷**：本轮用独立 project/端口/卷，生产 `8099` 未触碰。
4. **仓库不自带可运行 CTA 策略**：cta 默认启动必然 `FileNotFoundError`，验收使用
   `deploy/validation/mock/strategy/` + 只读 overlay；这是验收夹具，不是仓库能力。
5. 本镜像 Id `sha256:ba650b0a…52e741e`（`RepoDigests=[]`：本地构建未 push，Id 即唯一不可变标识）；
   回滚基线 `e20a346d…` 是另一镜像，不可与本镜像互替；基座 digest 仍是 `e60ad028…`。

## 9. 复现与后续输入

复现最小闭环：

```bash
bash tests/integration/native/run_abi_static_assert.sh                 # 0
.venv/Scripts/python.exe -m pytest tests/integration -q               # 84 passed, 1 skipped
.venv/Scripts/python.exe tests/integration/collect_evidence.py --json  # 机器可读证据
```

全库验收入口已固定为 `tests/integration/run_repo_acceptance.sh`：**11 个必需套件**
（abi / analytics / datahelper / integration / monitor / monitor_auth / optimizer_cta / optimizer_ga_hft /
**optimizer_ga_hft_review** / docker_runtime / optimizer_cta_review）
+ **必需 C++ 门**（直接执行脚本、exit 3 = BLOCKED = 失败，不可用 skip 通过）。
目录缺失或 `no tests ran` 一律失败。本地整库已于 2026-11-29 通过（§8）；后续如需复跑，应在源码冻结状态下执行，
否则测到的是移动靶。

放行清单（缺一不可）：

1. ~~元数据刷新~~ **已完成**：editable reinstall + `egg_info` 重建后 14 个直接 pin（含 `pycryptodome==4.6.0`）
   在仓库根与非仓库 cwd 均生效，本代理复核 `importlib.metadata` 为 14。
2. ~~monitor-auth 修复~~ **已完成**：`check_auth` 先 `json.loads(AES_Decrypt(...))` 再取 `expiretime`，补结构与过期校验；
   `tests/monitor_auth` 65 passed、`tests/docker_runtime` **134 passed / 5 daemon-skip / 0 failed**（3.14.6 复跑；ryzen 126/13）。
   **已关闭**：默认 seckey 改 16 字节 + 显式 key 校验 + 离线签发/解密/`check_auth` 全链路测试（`tests/monitor_auth` 65 passed）。
   **遗留**：认证 HTTP/DataMgr 全链路未验（容器内 token 链路已由 VAL-17 通过）；session/CBC 信任模型未改。
3. ~~活跃改动收敛~~ **已完成**：docker-runtime env/README、docker-review 复核、GA/HFT 修复与复审均已收尾
   （`tests/monitor` 10 passed ×2；GA 生产 42+2skip、review 43+1skip；ryzen 44/44）。
4. ~~测试集合确认~~ **已完成**：必需目录 **11 个**（含 `monitor_auth` 与 `optimizer_ga_hft_review`），
   两平台整库验收均按 11 套件执行。
5. ~~Linux 运行态~~ **已完成**：ryzen 3.14.10 整库 728/14/4 通过（§8.3），容器内引擎自检与交易模拟通过（§8.4）。
6. ~~GA/HFT 复审收敛~~ **已完成**：reviewer 更新 6 条旧断言后 `tests/optimizer_ga_hft_review` **36 passed**，
   生产 `tests/optimizer_ga_hft` 36 passed；该目录作为第 11 个必需套件在本次整库验收中通过（§8）。
7. ~~容器缺口修复~~ **已完成**：`verify_runtime` 改为每引擎独立子解释器（PID 288/297/306/314）、
   `/etc/wtpy` 挂载点问题已修；最终 `run_all` **91/91 pass、0 fail、0 blocked、EXIT=0**（§8.4）。
   回滚演练 6 项通过，但基线只是"上一轮验证镜像"，非旧生产稳定版（边界见 §8.4）。
8. **随附库的来源提交**：若有构建这套 `.so` 的 CI 记录或 commit 请给出；否则 8 个无版本信息库
   将长期停留在弱证据（5 个 porter 家族库已由 `get_version()` 自报，见 §3.6.1）。
9. ~~是否由本代理更新 `docs/python-3.14-upgrade-assessment.md`~~ **已获授权并完成**：该文档新增 §0「实施进展」状态表
   （D1–D6/C1–C3/R1–R3 逐项现状 + 证据），并在 §3.3、§4.2、§4.3 与最终判断处补了"更新（2026-11-29）"注记，
   保留 Docker/ryzen 未完成的事实，未改判为可上线。
