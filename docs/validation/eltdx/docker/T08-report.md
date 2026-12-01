# T08 独立 Docker 验收报告（eltdx）

- 版本：**v1.4（最终候选 T1700：D-4 修复后重建并全量复核通过，含无需 prune 的 DSB 读回）**
- 最终环境：Tabby `ryzen`（真 Linux，Ubuntu 24.04.5 / docker 29.10.1）；Windows Docker Desktop 仅作历史复现证据
- 验收 owner：`eltdx-qa-docker`（未参与 T02–T06 实现）
- 执行时间：2026-11-30 13:16–15:2x（Asia/Shanghai）；复测轮 15:10–15:20
- 共享任务：task-8
- 写范围：仅 `docs/validation/eltdx/docker/`、`outputs/eltdx/docker/`；产品代码、Dockerfile、测试未修改

## 0. 结论

| # | 验收项 | 结论 | 关键证据 |
| --- | --- | --- | --- |
| 1 | 镜像构建（最终源码） | **通过** | ryzen 原生构建，`BASE_EXIT=0`/`ELTDX_EXIT=0` |
| 2 | Python 3.14 | **通过** | 3.14.10 / CPython |
| 3 | binary-only + hash 锁 | **通过** | 无 gcc/cc/cargo/rustc/maturin；`--require-hashes` 安装；extras 未装 |
| 4 | 导入 / native ldd / pip check | **通过** | 3.3.7；`_native.abi3.so` 全部 soname 解析；`No broken requirements found.` |
| 5 | WT ABI | **通过** | `get_version` = `UNIX v0.9.9`；自检 106 字段 + 四引擎 ok |
| 6 | 自检 JSON | **通过** | 基线 exit 0 无 eltdx 块；eltdx exit 0 带 eltdx 块 |
| 7 | 默认关闭 | **通过** | `enabled=false (no TdxClient is created)`、`0 parsers started` |
| 8 | 配置错误明确失败 | **通过（ryzen）** | 缺失文档 → `[eltdx.config]` exit 1；裸六位代码 → exit 1 |
| 9 | UID 10001 / 卷写入 | **通过** | uid/gid 10001；`/var/lib/wtpy/storage/eltdx` 写入并跨重启保留 |
| 10 | 7709 受控 egress | **通过** | TCP 42.6 ms、ping `pong`、单只代码快照 last 10.23 |
| 11 | network=none 离线 | **通过** | 导入 OK、存活、只报 7709 unreachable |
| 12 | **enabled=true 稳定性（D-2）** | **通过** | 90 s 内 9/9 采样 `running/0/restarts=0`，无崩溃、无 traceback |
| 13 | 25 s 停止 / 重启 / 回滚 | **通过** | 默认关闭 472 ms、启用 745 ms、离线 378 ms；重启后数据保留；回滚基线镜像可用 |
| 14 | DSB 落盘读回 | **通过（QA 重放 harness）** | 夹具 → EltdxParser → push → WtDataStorage：966 个 `rt/ticks/*.dmb`、6 个 bar 文件；读回逐字段 0 差异；`store_ticks`→`read_dsb_ticks` 往返 0 差异（§3.11） |
| 16 | 发布配置落盘可用性（D-3） | **通过（修复后复核）** | 产品 compose 实际挂载 `dtcfg.eltdx.yaml`（股票口径）；用其 basefiles 重跑 DSB replay：966 tick 文件、读回 0 差异（§3.12） |
| 15 | 停止退出码（O-1） | **单列：既有问题** | 基线镜像 + enabled 配置 `base_enabled_stop_exit=139`；启用但 `codes: []` 亦 139 |

**判定：T08 可关闭（条件通过）。** D-1、D-2 两个 P1 均已修复并由本任务独立复测确认；唯一未取得的证据是 DSB 落盘读回，受“收盘后无行情”客观限制，属于 T09 真实交易时段验收范围。

## 1. 环境

### 1.1 ryzen（最终）

| 项 | 值 |
| --- | --- |
| OS / 内核 | Ubuntu 24.04.5 LTS / Linux 6.8.0-151-generic x86_64 |
| Docker | client 29.10.1 / server 29.10.1（overlay2），Compose v5.8.1 |
| 身份/资源 | `ubuntu` uid 1000（docker 组，sudo 需密码未使用）；8 vCPU / 13 GB / 1.6 TB 可用 |
| 会话 | Tabby SSH `ryzen`，独立 sessionId（初轮 `52872cf0-…`，复测轮 `05a963bf-…`），未复用用户终端 |
| QA 目录 | `/tmp/wtpy-eltdx-qa-20261130t1420`（首轮）、`/tmp/wtpy-eltdx-qa-20261130t1510`（复测轮） |
| Compose 项目 | `wtpy-eltdx-qa-20261130t1420` / `wtpy-eltdx-qa-base-20261130t1420`；复测轮 `…t1510`（含 `-base-`） |
| 生产保护 | 未触碰既有 `wtpy:0.9.9.3*` 镜像、`wtpy-monitor-1`/`wtpy-val-*` 容器与卷；无 `down -v`；结束时 QA 容器/卷为 0 |

### 1.2 Windows Docker Desktop（历史，非验收）

29.8.2→29.9.3，WSL2 内核 6.6.87.2，overlayfs。用于 D-1 首次复现与网络异常记录；构建阶段两次因守护进程崩溃（`rpc error: code = Unavailable … EOF`）失败，最终镜像改在 ryzen 原生构建。

## 2. 最终镜像与源码一致性

| 项 | 值 |
| --- | --- |
| 源码 tar（复测轮） | `wtpy-eltdx-qa-20261130t1510-src.tar`，727,879,680 B，sha256 **`9f44dd6eed1133540bfecaea8a41b96c06f804f77b8b3dc874ccea51e06a0a8e`**（宿主生成与 ryzen 接收一致） |
| 源码身份 | HEAD `edd559160d09f40f3405e4c1818688b03a7da2f5`；`git diff` sha256 `7d1666b80b1db84288c2d9d486b7b1e65a65cf8cc84b937188c79561c2ce78d8`；修复点核实：`EltdxParser.py:750 engine.push_quote_from_extended_parser(self.id(), byref(tick), DEFAULT_PROC_FLAG)` |
| 首轮（有 D-2 崩溃） | tar sha256 `ea29c5fe81f372f4e0c693800b86f61a4a1a03fd7e1c8eabca63f57bf3b5a19b`（**不再作为候选**） |
| 基线镜像 | `wtpy-base:eltdx-qa-20261130T1510-ryzen` → `sha256:8a40380ba8bd…`，1.88 GB |
| eltdx 镜像 | `wtpy-eltdx:eltdx-qa-20261130T1510-ryzen` → `sha256:d6d187b0ef7e…`，1.89 GB |
| 基础镜像 | `python:3.14-slim-bookworm@sha256:e60ad028afdcdd14772a3d46decf0eaf616720f9102aeb4397a2045ff6718c3d` |
| 构建 | 仓库自带 `Dockerfile` / `Dockerfile.eltdx`，`BASE_IMAGE` 显式指向本轮 QA 基线 tag；构建期 native 自检通过 |

## 3. ryzen 复测证据（最终）

全文：`outputs/eltdx/docker/ryzen/t08-retest.log`，构建日志 `ryzen/1510-build-{base,eltdx}.log`，自检 JSON `json/ryzen1510-{base,eltdx}-selfcheck.json`。

### 3.1 自检（P1）

```
base_rc=0   base ok 3.14.10 uid 10001 has_eltdx False
eltdx_rc=0  eltdx ok 3.14.10 uid 10001
eltdx {"version":"3.3.7","version_pin":"3.3.7","module":"/usr/local/lib/python3.14/site-packages/eltdx","native_libraries":["_native.abi3.so"],"pip_check":"ok"}
```

### 3.2 镜像细节（P2）

```
3.14.10 (main, Nov 24 2026, 05:00:53) [GCC 12.2.0]   uid 10001 gid 10001
ldd: libgcc_s / librt / libpthread / libm / libdl / libc / ld-linux（无 not found）
pip check: No broken requirements found.   wt_abi b'UNIX v0.9.9 Build@Dec 31 2023 22:48:20'
gcc=absent cc=absent cargo=absent rustc=absent maturin=absent
import eltdx.http -> ModuleNotFoundError（extras 未启用）
User=10001:10001 Entrypoint=["python"] Cmd=[verify_runtime.py] ExposedPorts=null
```

### 3.3 默认关闭（P3）

```
[datakit] eltdx stays disabled: /etc/wtpy/datakit/eltdx.yaml sets enabled=false (no TdxClient is created)
[11.30 15:14:40 - info ] 0 parsers started
uid=10001 ; /var/lib/wtpy/storage/eltdx/probe.txt -> ryzen-write-ok
DEFAULT_OFF_STOP_MS=472   default_off_exit=134
restart -> running ; probe.txt 保留 ; down（未用 -v）后卷仍在
```

### 3.4 配置错误（P4，ryzen）

```
[datakit] datakit failed to start: WTPY_ELTDX_ENABLED=1 but the eltdx config document /etc/wtpy/datakit/missing.yaml does not exist [eltdx.config]
missing_doc_exit=1
[datakit] datakit failed to start: codes 中存在非法合约：'600000'
bad_code_exit=1
```

### 3.5 enabled=true + DCE 广播 + 真实 7709（P5）— D-2 修复确认

```
enabled t=10s..90s running/exit/restarts = true/0/0        （9/9 全部稳定）
ENABLED_STABLE_SAMPLES=9/9
eltdx 忽略 subscribe 的非法输入 'DCE.pp2401'…（22 条，全部优雅忽略）
EltdxCodeError count: 0
[11.30 15:15:12 - info ] Extended parser eltdx created
[datakit] eltdx parser 'eltdx' registered: codes=1 pool_size=2 sec_type=stock
[11.30 15:15:12 - info ] 1 parsers started
ENABLED_STOP_MS=745  enabled_exit=134
[datakit] received signal 15; stopping datakit
[datakit] eltdx parser released in 0.20 s
[datakit] datakit stopped
terminate called without an active exception      （与基线相同的既有退栈行为）
```
重启（启用配置）后进入 running，`/var/lib/wtpy/storage/eltdx` 数据保留。

### 3.6 DSB 落盘（P5 内）— 未取得

```
storage: .keep(0) / eltdx/probe.txt(15) / cache.dmb(20)   ；du 16K
dsb_files 0
```
原因：运行窗口为 15:15（A 股 15:00 收盘），datakit 日志显示 `SD0930 … stopped receiving data`，无 tick 进入 DSB。
**该项转 T09（真实交易时段）**；本轮已证明解析器注册成功、进程稳定、写入根目录可写。

### 3.7 network=none（P6）

```
IMPORT_OK 3.3.7 ; offline running=true exit=0 net=none
eltdx 建立订阅失败：7709 TCP connect failed: Network is unreachable (os error 101)  ×N
OFFLINE_STOP_MS=378
```

### 3.8 7709 受控 egress smoke（P7）

```
tcp_connect_ms 42.6 ; client ping 'pong'
600000 -> QuoteSnapshot(last_price=10.23, pre_close=10.55, open=10.48, high=10.55, low=10.1, total_hand=1356664, amount=1392568704.0)
```

### 3.9 回滚（P8）与停止退出码分类（P9）

```
rollback: wtpy-base:…T1510-ryzen running ; eltdx stays disabled ; 0 parsers started ; rollback_exit=134
P9(a) 基线镜像 + enabled 配置（未装 eltdx）: base_enabled_stop_exit=139
P9(b) eltdx 镜像 + enabled 但 codes: []      : nocodes_stop_exit=139
```
即：**停止退出码 139 在完全没有 eltdx 的基线镜像上同样出现**，属既有 porter 退栈问题（O-1），与 eltdx push 修复无关。

### 3.10 清理（P10）

```
qa containers: none      qa volumes: none
```

### 3.11 QA-only DSB 重放 harness（补齐 DSB 缺口）

工具：`outputs/eltdx/docker/harness/dsb_replay_harness.py`（v4，QA-only，未进入产品镜像、未改产品代码）。

```
produce: tests/fixtures/eltdx/quote_refresh_sample.json (sha256 80fcdda6…, 5 条记录, 3 只代码)
         -> EltdxParser._handle_record（正式上游回调路径）
         -> WtDtEngine.push_quote_from_extended_parser(byref(tick), DEFAULT_PROC_FLAG)
         -> 原生 WtDataStorage writer；另补 21 条夹具派生、跨分钟 tick 触发刷盘
read:    WtDataHelper.read_dmb_ticks / read_dmb_bars 读回 -> 核心字段逐项比对
         -> WtDataHelper.store_ticks 写 .dsb -> read_dsb_ticks 读回做格式往返
```

结果（`outputs/eltdx/docker/harness/dsb_replay_report.json`）：

| 代码 | writer 产出行 | 命中比对 | 字段差异 | 量差一致性 | DSB 往返 | .dsb 大小 |
| --- | ---: | ---: | ---: | --- | --- | ---: |
| sh600000 | 3 | 1 | **0** | 一致 | 3 行 0 差异 | 489 B |
| sh600004 | 23 | 22 | **0** | 一致 | 23 行 0 差异 | 485 B |
| sz000001 | 23 | 22 | **0** | 一致 | 23 行 0 差异 | 576 B |

- writer 产出：**966 个 `rt/ticks/*.dmb`**（每只 1,280,024 B，含 62 字段）＋ 6 个 `rt/min1|min5/*.dmb` bar 文件 ＋ `cache.dmb` 516,020 B；
- 比对字段：价格/开高低/昨收/累计量(×100)/成交额/action_time(HHMMSS×1000)/action_date/trading_date/五档价量；
- 两点原生语义已在报告中单列，不计为差异：
  1. writer 同一秒只保留首笔（sh600000 三条同一秒记录 → 1 行）；
  2. 逐笔 `volume` 由累计量差分推导（`all_consistent=true`），不是 `current_hand×100`；
- 样本与配置哈希：fixture `80fcdda6…`、harness datakit 配置 `5dd87b94…`、enabled fixture `a67992f2…`（完整 sha256 见报告 JSON）。

**关键发现 D-3**：同一 harness 若使用仓库自带的 `deploy/docker/config/datakit/dtcfg.yaml`（basefiles 为期货口径：commodities/contracts/sessions），writer **不产生任何 tick/bar 文件**（只有 20 B 的 `cache.dmb`）；换成股票口径（`stk_comms.json` + `stocks.json` + `stk_sessions.json`，即 `demos/datakit_stk/dtcfg.yaml` 的口径）后立刻产生上述文件。QA 侧配置变体：`harness/dtcfg-stk-open.yaml`（另含 QA-only `statemonitor-open.yaml` 把 SD0930 窗口延到 23:59，仅为了让非盘中时段也能进入会话状态，未改产品文件）。

### 3.12 D-3 修复复核（ryzen，产品 compose/挂载）

T05 修复内容（仓库，未改动基线 `dtcfg.yaml`）：

- 新增 `deploy/docker/config/datakit/dtcfg.eltdx.yaml`：`basefiles` 为股票口径（`stk_comms.json` + `stocks.json` + `stk_sessions.json`），其余段落与 `dtcfg.yaml` 一致；
- `compose.eltdx.yaml` 选择它：`WTPY_DATAKIT_CONFIG: /etc/wtpy/datakit/dtcfg.eltdx.yaml`；
- 配套静态测试（`eltdx_datakit_config_test.py`、`eltdx_compose_contract_test.py`）断言该选择。

ryzen 复核（产品 compose 直接运行，未改产品代码）：

```
cd /tmp/wtpy-eltdx-qa-20261130t1510/src
WTPY_ELTDX_IMAGE=wtpy-eltdx:eltdx-qa-20261130T1510-ryzen \
  docker compose -f compose.eltdx.yaml -p wtpy-eltdx-qa-d3verify up -d

容器环境：WTPY_DATAKIT_CONFIG=/etc/wtpy/datakit/dtcfg.eltdx.yaml
容器内配置：basefiles.commodity = /etc/wtpy/common/stk_comms.json
           basefiles.contract  = /etc/wtpy/common/stocks.json
md5: dtcfg.eltdx.yaml=12d412140f86fe4014bf008d932193d4  dtcfg.yaml=73a3c001eb620ad7f18d9fb3de8f3e76（基线未被改）
启动日志：Commodities configuration file /etc/wtpy/common/stk_comms.json loaded
         Contracts configuration file /etc/wtpy/common/stocks.json loaded, 2 exchanges
         [datakit] eltdx stays disabled … enabled=false（默认关闭仍生效）
停止：d3verify_exit=134（既有 O-1 行为），项目已 down（未用 -v）
```

DSB replay 复核（两次，隔离卷 `qa-dsb-store`）：

| 场景 | 配置 | 结果 |
| --- | --- | --- |
| (a) 产品配置原样，非盘中（15:5x） | `/etc/wtpy/datakit/dtcfg.eltdx.yaml` | store 仅 `cache.dmb` 20 B —— 原生 writer 需要会话处于交易状态（**非 D-3**，T09 应在盘中跑） |
| (b) 产品 basefiles + QA 仅替换 statemonitor 窗口 | `harness/dtcfg-eltdx-open.yaml`（与产品文件逐字一致，仅 `statemonitor` 指向 QA 窗口） | **966 个 tick 文件；sh600000 3 行/命中 1、sh600004 22 行/命中 22、sz000001 22 行/命中 22，字段差异 0；DSB 往返 3/22/22 行 0 差异 → verdict=pass** |

结论：D-3 修复有效——**用产品配置的 basefiles** 即可落盘并逐字段读回；非盘中不落盘是既有原生时序行为，属 T09 观察范围。

### 3.13 最终候选复核（2026-11-30T16:32 工作区，ryzen 原生重建）

源码与镜像（全新 tag，未复用旧镜像）：

| 项 | 值 |
| --- | --- |
| 源码 tar | sha256 `260143b5418af827171be25d67c05beba7f242f1d25894f79406354aa03dd4cd`，728,115,200 B（含历史真实 API、F10 schema v2/collector/loader 等最新源码；HEAD `edd5591…`，工作区 diff 含全部未跟踪新文件） |
| 基线镜像 | `wtpy-base:eltdx-qa-20261130T1632-ryzen` = `sha256:dcdb2a71af914234f0c42f6024be634244246ddbb819831adf5bfb5b4182ebb5`，1.88 GB，created 16:37:23+08:00 |
| eltdx 镜像 | `wtpy-eltdx:eltdx-qa-20261130T1632-ryzen` = `sha256:e1cba26cf1a4e493e30c1b639ec62994f611160a0c2f0686444ba3c77179fc90`，1.89 GB，created 16:37:50+08:00 |
| 构建 | `BASE_EXIT=0` / `ELTDX_EXIT=0`（构建日志 `outputs/eltdx/docker/ryzen/1632-build-*.log`） |

复核结果（`outputs/eltdx/docker/ryzen/t08-final-1632.log`）：

| 项 | 结果 |
| --- | --- |
| verify_runtime | 基线 rc=0 且无 eltdx 块；eltdx rc=0 且带块（3.3.7 / `_native.abi3.so` / pip check ok）；Python 3.14.10、uid 10001 |
| 默认关闭（产品 `dtcfg.eltdx.yaml`） | 日志 `stk_comms.json loaded` + `stocks.json loaded, 2 exchanges`，`eltdx stays disabled`，`0 parsers started`；卷写入 ok；停止 471 ms / exit 134；重启数据保留 |
| 配置错误 | 缺失文档 → `[eltdx.config]` exit 1；裸六位代码 → `codes 中存在非法合约` exit 1 |
| enabled=true + 真实 7709（90 s） | **9/9 采样 running/exit0/restarts=0**，`1 parsers started`，`EltdxCodeError` 计数 0；停止 723 ms / exit 134；重启 normal |
| network=none | 导入 OK 3.3.7、进程存活、仅 `7709 TCP connect failed: Network is unreachable` |
| 7709 smoke | TCP 42.8 ms、ping `pong`、单只快照 last 10.23 |
| 回滚 | 基线镜像 running、股票 basefiles 加载、`eltdx stays disabled`、exit 134 |
| 清理 | QA 容器/卷 0（`T08_FINAL_DONE`） |

**DSB replay 补充（harness 设计修正后通过，但仍依赖 QA prune）**：给 parser 注入「禁用实时客户端」的 QA 桩（`live_client_disabled=true`）后再回放：3 个 tick 文件、sh600000 2 行/命中 1、sh600004 22/22、sz000001 22/22，字段差异 0；DSB 往返 2/22/22 行 0 差异 → **verdict=pass**（`outputs/eltdx/docker/harness/1632-dsb_replay_report.json`）。该通过**仍建立在 prune 4,098→3 之上**，D-4 修复后必须做到「无需 prune」才算产品通过。

**DSB replay（首轮，被新 P1 阻塞）**：产品 `dtcfg.eltdx.yaml` 的股票 basefiles 里有 4,098 只标的，datakit 启动后通过 `on_parser_sub` 把它们**全部**推给 parser（等于全市场采集）。QA harness 只能先 prune 回夹具 3 只再回放：prune 4,098 → 3；随后回放仅得到每只 2 行、且 `action_time` 与夹具不对应（writer 已被盘中实时 tick 占据，夹具 09:30 的 tick 被判为时间倒退而丢弃）。该结果**不作为产品通过**，仅作阻塞证据保留。

## 3.14 最终候选 T1700 复核（D-4 修复后，ryzen 原生重建）— 全部通过

T02 修复 D-4 后，用**当前完整工作区**重新打包并在 ryzen 原生重建（全新 tag，未复用任何旧镜像）：

| 项 | 值 |
| --- | --- |
| 源码 tar | sha256 `262444c8e4fa80634713b85a990741b816fbf038f8306783f57e07bd0b315788`，728,125,440 B；源码含 `accept_engine_subscriptions`（13 处引用） |
| 基线镜像 | `wtpy-base:eltdx-qa-20261130T1700-ryzen` = `sha256:5f21d8341f21b1e782efa36645c5a0e6d903117e55f0d6d7ec7c72b3fbf5483e`，1.88 GB，created 17:01:07+08:00 |
| eltdx 镜像 | `wtpy-eltdx:eltdx-qa-20261130T1700-ryzen` = `sha256:275a1d4120b5865fcda2d3e3311335c2f3c5e3601d0fbd75added3e3d76ac4e1`，1.89 GB，created 17:01:35+08:00 |
| 构建 | `BASE_EXIT=0` / `ELTDX_EXIT=0` |

验收结果（`outputs/eltdx/docker/ryzen/t08-final-1700.log`）：

| 项 | 结果 |
| --- | --- |
| verify_runtime | 基线 rc=0（无 eltdx 块）、eltdx rc=0（3.3.7 块）；Python 3.14.10、uid 10001 |
| 默认关闭（产品 `dtcfg.eltdx.yaml`） | `stk_comms.json loaded` + `stocks.json loaded, 2 exchanges`、`eltdx stays disabled`、`0 parsers started`、卷写入 ok、stop **484 ms** / exit 134 |
| 配置错误 | 缺失文档 `[eltdx.config]` exit 1；裸六位代码 exit 1 |
| enabled + 真实 7709（90 s） | **9/9 采样 running/0/restarts=0**、`1 parsers started`、`EltdxCodeError=0`、stop **699 ms** / exit 134、重启正常 |
| network=none | 导入 OK、进程存活、仅 7709 unreachable、stop 387 ms（exit 139 = 既有 O-1） |
| 7709 smoke | TCP 42.6 ms、ping `pong` |
| 回滚 | 基线镜像 running、股票 basefiles、eltdx disabled、exit 134 |
| 清理 | QA 容器/卷 0（`T08_FINAL_DONE`） |

**DSB replay（D-4 修复后，无需 prune）**：QA fixture 只列夹具 3 只代码，parser 默认只订阅显式 codes：

```
PRUNED 0   TARGETS ['sh600000','sh600004','sz000001']   LIVE_CLIENT disabled
TICKS 3 个 rt/ticks/*.dmb
sh600000 2 行/命中 1、sh600004 22/22、sz000001 22/22  字段差异 0
DSB 往返 2/22/22 行 0 差异                              VERDICT pass
```

即：**目标数受限（仅 3 只，无引擎全量广播）、无需 QA prune、离线回放通过**，D-4 修复验证成立。

## 4. 缺陷与观察

### D-1（P1，已修复并复测确认）

非法代码（`DCE.pp2401` 等）在 `on_parser_sub → subscribe → _normalize` 抛 `EltdxCodeError`，从 ctypes 回调冒出后进程 SIGSEGV（Windows 首轮 3 次 exit 139）。
修复后（ryzen 复测）：`eltdx 忽略 subscribe 的非法输入 'DCE.pp2401'：完整代码格式非法`、`EltdxCodeError` 计数 0，不再崩溃。**关闭。**

### D-2（P1，已修复并复测确认）

首轮根因证据（`outputs/eltdx/docker/ryzen/faulthandler-dump.log`，`PYTHONFAULTHANDLER=1`）：

```
Fatal Python error: Segmentation fault
Current thread … [eltdx-parser-wo]:
  WtDtWrapper.py:64 push_quote_from_exetended_parser
  WtDtEngine.py:63 push_quote_from_extended_parser
  EltdxParser.py:746 _process_record → 713 _handle_record → 669 _dispatch_page → 603 _open_round → 529 _run_worker
C stack: libffi ffi_call → _ctypes → libWtDtPorter.so +0x729fa   [SIGSEGV]
exit=139 started 06:49:10.114Z finished 06:49:13.207Z
```

根因：`parser_push_quote` 需要 `byref(tick)`，按值传递在任意线程都会 139。T02 修复为 `byref`（源码 `EltdxParser.py:750`）。
复测（本轮）：90 s 内 9/9 采样稳定、无 traceback、`restart` 计数 0、退出码与基线一致（134）。**关闭。**

### D-4（P1，已由 T02 修复并复核通过，见 §3.14）：datakit 引擎驱动全量订阅

产品配置（股票 basefiles 4,098 只）下，datakit 会通过 `on_parser_sub` 把 base 数据里的全部标的推给 eltdx parser；等价于**启用即全市场采集**，与「默认只订阅显式 codes」的契约和 T08「不启动全市场采集」约束冲突。
T08 侧只能 prune 到夹具代码才能继续（`pruned_subscriptions=4098` 已记入报告），但 prune 是 QA 手段，**不构成产品通过**。
退回 T02 的方案（已确认）：默认只订阅配置里的显式 `codes`；仅当 `extras.accept_engine_subscriptions=true` 才允许引擎驱动订阅。修复后需复核：无需 prune、目标数与上游连接受限、DSB replay 在不接实时盘的条件下通过。

QA harness 已为此改造：`live_client_disabled`（禁用实时客户端，避免实时 tick 与回放竞争）+ `pruned_subscriptions`（当前 4,098，D-4 修复后应为 0）。

### D-3（P1，已由 T05 修复并复核通过，见 §3.12）

仓库自带的 `deploy/docker/config/datakit/dtcfg.yaml` 的 `basefiles` 是期货口径（commodities/contracts/sessions），而 eltdx 接入的是沪深股票。用该配置跑 DSB 重放：`WtDataStorage` 不落任何 tick/bar 文件（`store` 内仅 20 B `cache.dmb`）。改用股票口径（stk_comms/stocks/stk_sessions）后同一 harness 立即产出 966 个 tick 文件并读回通过。
影响：按现发布配置启用 eltdx，**实时行情不会被持久化**（DSB/落盘链路空转），T09/T10 依赖的落盘数据也不会产生。
建议：由 T05（Docker/配置）+ T06（集成）修 `deploy/docker/config/datakit/dtcfg.yaml`（或按市场选择 basefiles），并补一条基线条目；QA 侧已保留股票口径配置与对照证据（`harness/dtcfg-stk-open.yaml`、`harness/dsb_replay_report.json`）。

### O-1（既有问题，单列）

容器 stop 后退出码非 0：基线镜像 `134`（`terminate called without an active exception`）；在“enabled 配置但未装 eltdx”的基线镜像与“enabled 但 codes: []”的 eltdx 镜像上均为 `139`。停止时长均 < 25 s（472 / 745 / 378 ms）。**与 eltdx push 修复无关**，建议由 porter 归属方单独跟踪。

### O-2（Windows 历史，非阻塞）

主机侧 `pytest tests/docker_runtime`：207 passed / 1 failed / 6 skipped；失败项 `test_ports_are_published_on_loopback_only` 由工作区既有 `compose.yaml` 改动造成，与 eltdx 无关，不在 T08 写范围。

## 5. Windows 历史证据（不作为验收）

1. D-1 首轮复现 3 次 exit 139（`outputs/eltdx/docker/logs/crash-reproduction.log`、`egress-crash-investigation.log`）；
2. 网络异常：Docker VM 到 `deb.debian.org` Fastly IPv4 大文件不可用（6 min 23 s 仅 632 kB，apt exit 100），宿主机 IPv6 同一 URL 1.78 s/12,084,798 B；曾用宿主机白名单转发代理（`127.0.0.1/32`+`192.168.65.0/24`，LAN 访问 403）完成构建，**代理已停止，8899 监听=0**，镜像 `Config.Env` 无 proxy 键；ryzen 无此现象；
3. Windows 侧自检/ABI/卷/配置错误/默认关闭/停止/重启/回滚结论与 ryzen 一致，明细见 `outputs/eltdx/docker/logs/`、`json/`。

## 6. 未测 / 限制

1. ~~DSB 落盘读回~~ → 已由 §3.11 QA 重放 harness 覆盖（真实交易时段的端到端仍由 T09 观察）；
1a. ~~D-3 修复后的发布配置复验~~ → 已复核通过（§3.12）；非盘中不落盘属原生时序，留待 T09 盘中观察；
2. 完整交易日、集合竞价/午休/收盘、100 只规模与下游就绪信号（T09）；
3. 真实 tick 逐项对照、五档与量额一致性（T09）；
4. F10/SQLite 业务数据（T10）；
5. `restart: unless-stopped` 在正常退出下的自动重启语义；
6. ARM64 wheel（`constraints-eltdx.txt` 明确不锁）。

## 7. 复现

```bash
# ryzen，最终镜像
QA=/tmp/wtpy-eltdx-qa-20261130t1510
bash $QA/run_t08_ryzen_v3.sh wtpy-base:eltdx-qa-20261130T1510-ryzen wtpy-eltdx:eltdx-qa-20261130T1510-ryzen 20261130t1510

# 单点复现 enabled 稳定性（90 s）
docker run -d --name qa-enabled --env-file $QA/fixtures/env-one-code.env \
  --mount "type=bind,source=$QA/config-datakit,target=/etc/wtpy/datakit,readonly" \
  --mount "type=bind,source=$QA/fixtures,target=/qa-fixtures,readonly" \
  --mount "type=bind,source=$QA/demos-common,target=/etc/wtpy/common,readonly" \
  wtpy-eltdx:eltdx-qa-20261130T1510-ryzen deploy/docker/run_datakit.py
```

## 8. 清理与残留

- ryzen：QA 容器/卷 = 0；保留最终两个 QA 镜像（`…T1510-ryzen`）与首轮镜像（`…T1423-ryzen`，仅历史）；QA 目录 `/tmp/wtpy-eltdx-qa-20261130t{1420,1510}` 待 T09/结项后清理；
- 既有 `wtpy:0.9.9.3*` 镜像、`wtpy-monitor-1`/`wtpy-val-*` 容器与卷未改动；
- Windows：代理已停止（8899=0），无残留 QA 容器/卷。

## 9. 产物清单

| 路径 | 内容 |
| --- | --- |
| `docs/validation/eltdx/docker/T08-report.md` | 本报告 |
| `outputs/eltdx/docker/ryzen/t08-retest.log` | 复测全文（P0–P10，最终） |
| `outputs/eltdx/docker/ryzen/t08-run.log` | 首轮全文（含 D-2 崩溃） |
| `outputs/eltdx/docker/ryzen/faulthandler-dump.log` | D-2 根因取证（829 行） |
| `outputs/eltdx/docker/ryzen/1510-build-{base,eltdx}.log` | 最终构建日志 |
| `outputs/eltdx/docker/json/ryzen1510-{base,eltdx}-selfcheck.json` | 最终自检 JSON |
| `outputs/eltdx/docker/ryzen/run_t08_ryzen_v3.sh`、`compose.qa.1510.yaml` | 复测脚本与隔离 compose |
| `outputs/eltdx/docker/harness/dsb_replay_harness.py` | QA-only DSB 重放 harness（produce/read 两阶段） |
| `outputs/eltdx/docker/harness/dtcfg-stk-open.yaml`、`statemonitor-open.yaml` | 股票口径 + QA 会话窗口配置（对照 D-3） |
| `outputs/eltdx/docker/harness/dsb_replay_report.json`、`dsb/*.dsb` | 读回报告（含 sha256）与 3 个 DSB 文件 |
| `outputs/eltdx/docker/harness/d3_verify_report.json`、`d3-prod-config-nofiles.log` | D-3 修复复核报告（产品 basefiles）与非盘中对照日志 |
| `outputs/eltdx/docker/harness/dtcfg-eltdx-open.yaml` | 与产品 `dtcfg.eltdx.yaml` 逐字一致、仅替换 statemonitor 窗口的 QA 变体 |
| `outputs/eltdx/docker/logs/*`、`json/*` | Windows 历史证据 |
