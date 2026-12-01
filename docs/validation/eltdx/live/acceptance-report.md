# T09 实时主站与交易日验收报告（独立 QA）

- 执行者：eltdx-qa-live（未参与实现）
- 样本日：2026-11-30（周一，交易日）
- 实测时段：**13:56:27–15:09:26**，覆盖连续竞价尾段 + 收盘（15:00:00）+ 收盘后推送；集合竞价、早盘、午休、盘后固定价格交易**未覆盖**
- 环境：Windows；仓库 D:\\code\\wtpy（工作区含 T01–T08 变更）；隔离 venv `outputs/eltdx/live/venv`（eltdx 3.3.7 cp310-abi3 wheel + numpy 2.5.5 + pyyaml 6.0.4），仓库 `.venv` 未安装/未修改，只读挂入 PYTHONPATH 提供 wtpy 依赖
- 主站：eltdx 内置公开默认 7709 列表；实测连通 124.71.187.122、180.153.18.170、122.51.120.217；119.147.212.81、218.108.98.244 超时
- 样本：5 只高流动性沪深证券 sh600000、sh600519、sz000001、sz000858、sh601318；扩量批次 100 只（50 sh + 50 sz）
- 原始证据：`outputs/eltdx/live/runs/<run-id>/`；汇总 `outputs/eltdx/live/summary.json`、`final_facts.json`；索引见 evidence-index.md

## 0. 被测修订（重要）

产品代码在本次验收期间被 T02 多次修改，**不同批次对应不同修订**，不得混用结论：

| 标记 | 版本 | 时间 | 覆盖批次 |
| --- | --- | --- | --- |
| R1 | 修复前（离线记录 sha256 e5d86a85…，本次长跑启动瞬间未取哈希） | 13:56 载入 | raw_close、parser_close、scale100_raw、scale100_parser、cross_* 、empty_targets、restart_a/b |
| R2 | `9fff9d51…`（新增 `_guard`，原生入口不抛异常；push 传实例） | 14:17:21 | 观察性代码审阅/短测过渡 |
| R3 | `4172c8df…` | 14:21 之后 | parser_rev6、pair2_parser/pair2_raw |
| **R4（当前）** | **`ed1a4ebf…`（T02 根因修复：`byref(tick)`）** | **14:56:22** | **r4_parser、r4_inject、r4_empty** |

最终结论以 **R4** 复核为准；R1 长跑用于覆盖收盘段与资源曲线，字段/生命周期结论均已由 R3/R4 短批复核。

## 1. 结论摘要

| T09 检查项 | 结果 | 关键证据 |
| --- | --- | --- |
| 真实 7709 连接与持续推送 | 通过（下午段） | raw_close 2561 条；parser_close 接收 6376 / 推送 6233 |
| 真实 QuoteRefreshRecord 字段 | 通过 | runs/*/records.jsonl（含五档、量额、时间、record_hex） |
| 价格/五档/累计量额/时间 vs 可信源 | 通过 | cross_aligned_1411：36 行对齐，价/五档/量全一致 |
| Parser WTSTickStruct 映射 | 通过 | parser_vs_raw.json：2404 条 join、24040 个五档字段、0 不一致；R4 再验 45 join/450 字段/0 不一致 |
| uProcFlag / 去重 / 乱序 / 缺数 | 通过 | proc_flag 全 1；time/volume 回退 0；重复率约 2.2% |
| 动态订阅/退订/清空目标 | 通过 | 退订后该代码 0 tick，重订恢复；清空后 connections=0 且无新增推送 |
| 客户端失效与恢复 | 通过（进程内注入） | raw：ConnectionClosedError 后新客户端 60s 收 39 条；Parser：reconnects=1 后继续推送 |
| 主站切换 | 通过 | 180.153.18.170 / 124.71.187.122 分别对照全一致；不可达主站 1.82s 回落 |
| 进程重启 | 通过 | restart_a 48 tick / restart_b 44 tick，各自独立健康 |
| 健康与停止指标 | 通过 | 首笔前 stale；异常后 degraded；停止后 failed；disconnect 0.021–0.203s、release ≤0.0s |
| 未收到有效行情不发“已就绪” | 通过 | smoke_parser：首笔前 status=stale、last_tick_wall_ts=0 |
| 100 只规模（60s） | 通过 | raw 1972 条；parser 2050 接收/2043 推送；RSS 66.2 / 133.1MB |
| 收盘行为 | 通过但有观察项 | 15:00 收盘撮合 tick 正常；15:00 后仍有 68 条“同价同量仅时间前进”的续期快照被推送（见观察 1） |
| **DSB 落盘读回** | **阻塞（环境）** | 无原生 `wtpy.wtcore`，WtDataHelper 不可用；evidence/dsb_blocked.txt |
| 原生引擎回调（DCE.pp2402 SIGSEGV） | **未覆盖** | 按 lead 指示暂停；本报告假引擎推送不能证明该缺陷已修复 |

## 2. 真实行情与字段对照

### 2.1 与腾讯行情同秒对齐（可信源）

方法：后台每 0.25s 抓一次 `get_depth`，主线程每 1.2s 抓一次腾讯 `qt.gtimg.cn`；**仅当 eltdx `update_time_raw`（HHMMSS）与腾讯服务器时间完全相同时**逐字段比较，避免时差造成假差异。

结果（`runs/cross_aligned_1411/aligned.json`）：

- 对齐 36 行、覆盖 5 只、腾讯抓取 8 次
- 最新价、昨收、今开、最高、最低：**全部一致**
- 买五/卖五 价格与数量（各 10 档）：**全部一致**
- 累计成交量（手）：**全部一致**
- 成交额：与腾讯“万元取整”值最大差 **4608 元**
- 服务器时间：**完全相同**（delta=0s）

反例说明：未做时间对齐的 `cross_1418/comparison.json` 出现 3 秒时差（买一量 1853 vs 3709、累计量差 1877 手），只用于说明对齐方法的必要性，不作为结论。

### 2.2 Parser 推送 vs raw 记录（同秒 join）

`compare_parser_vs_raw.py` 按（代码，HHMMSS）把 `ticks.jsonl` 与 `records.jsonl` 对齐，逐项核对：exchg/code、price、total_volume=total_hand×100、volume=current_hand×100、total_turnover=amount、action_time=update_time_raw×1000、买/卖五档价格与量（×100）、5–9 档必须为 0、uProcFlag=1。

| 批次 | 修订 | join 条数 | 五档字段检查 | 不一致 |
| --- | --- | --- | --- | --- |
| parser_close ↔ raw_close | R1 | 2404 | 24040 | 0 |
| pair2_parser ↔ pair2_raw | R3 | 98 | 980 | 0 |
| r4_parser ↔ r4_raw | **R4** | 45 | 450 | 0 |

R4 批次确认原生入口实参形态为 `CArgObject`（`byref(tick)`），假引擎按指针解引用后字段完全一致（`tick_arg_kind` 字段全为 CArgObject）。

## 3. 连续竞价与收盘行为

- 每代码推送约 20 条/分钟（上游约 3 秒一档）
- 15:00:01/15:00:03 收到收盘撮合记录：价格与累计量发生跳变（如 600000 收盘 10.23、累计 135,666,400 股），属正常收盘成交
- **观察 1（数据质量，须 owner 决策）**：15:00 之后仍有推送被映射为 tick 下发。parser_close 共 **75 条** action_time ≥ 15:00:00 的记录，其中 **68 条** 与上一条同价、同累计量、同成交额，仅 `update_time_raw` 前进（如 SZSE.000001 15:00:57 / 15:01:57 / 15:02:57 均为 12.22 / 170,112,400 股 / 2,077,842,944 元）。这些是订阅“续期快照”而非新成交；由于去重指纹包含 `update_time_raw`，它们不会被内容级去重拦截，会作为新 tick 推向下游，并在 DSB 侧形成收盘后的平价记录。本次运行到 15:07:15 仍在推送。

## 4. 生命周期、动态订阅与故障恢复

| 动作 | 观测（R1/R4） | 证据 |
| --- | --- | --- |
| connect | 只启动 `eltdx-parser-worker` 守护线程；首笔前 status=stale | smoke_parser、parser_close |
| 动态退订 | 14:06:27 退订 sh600000 后 14:07–14:10 该代码 0 tick，其余 4 只 ~20 条/分钟；rebuilds+1 | parser_close minute_buckets |
| 动态重订 | 14:11:27 重订后恢复推送，subscribed_codes=5 | parser_close |
| 清空目标 | 2→1→0 只：connections 1→1→0，5s 内推送 0 增长；重订后 connections=1 | empty_targets（R1）、r4_empty（R4） |
| 客户端失效 | raw：transport.close 注入后 on_error=ConnectionClosedError；新客户端 60s 收 39 条 | raw_recover |
| Parser 链路失效 | kill 客户端后 reconnects=1、connections=1、status=degraded（契约），随后继续推送 | parser_close（R1）、parser_rev6（R3）、r4_inject（R4，reconnects=1） |
| 进程重启 | 两个独立进程分别 48 / 44 tick，均 ok；dedupe 基线各自重建 | restart_a、restart_b |
| 停止 | disconnect 0.021–0.203s、release ≤0.000–0.202s；status=failed；worker_running=0、connections=0 | 各 meta.json |

状态机观测完整：`stale`（无 tick）→ `ok`（正常推送）→ `degraded`（重连/异常计数>0）→ `failed`（停止后）。

## 5. 资源与规模

| 批次 | 时长 | 记录/推送 | RSS 首→末（峰值） | 句柄首→末 | 线程 |
| --- | --- | --- | --- | --- | --- |
| raw_close | 13:56–15:09 | 2561 条 | 66.1MB | 143–148 | 1 |
| parser_close | 13:56–15:07 | 接收 6376 / 推送 6233 | 109.2→162.2MB（162.2） | 200→189 | 2 |
| scale100_raw | 60s | 1972 条 | 66.2MB | 148 | 1 |
| scale100_parser | 60s | 接收 2050 / 推送 2043 | 峰值 133.1MB | 200 | 2 |
| r4_parser | 120s | 45（收盘后续期） | — | — | 2 |

70 分钟内 RSS 从 109→162MB（约 +53MB），句柄无增长（200→189），线程恒为 2；未观察到失控重复（重复率 143/6376≈2.2%）。单进程 70 分钟不足以证明无慢泄漏，列为未决。

## 6. 100 只规模

- raw 60s：1972 条回调、0 错误、RSS 66.2MB、句柄 148
- Parser 60s：接收 2050 / 推送 2043 / 重复 7 / 0 错误；disconnect 0.029s、release 0.000s；1 条连接（100 只/连接上限内）
- 未做 >100 只或全市场

## 7. DSB 落盘读回：阻塞

本 checkout、PyPI 官方 `wtpy==0.9.9.3` wheel（`py3-none-any`）、T08 本地镜像 `wtpy-eltdx:eltdx-qa-20261130T132035` 内均**不存在** `wtpy.wtcore` 原生模块；`WtDataHelper`（ctypes 加载原生库）不可用，实时 tick 的 DSB 写入/读回无法在本机执行。命令与输出见 `outputs/eltdx/live/evidence/dsb_blocked.txt`。历史 DSB（EltdxHistory）同样依赖该原生模块，一并阻塞。**不得**以 T06 离线 mock（JsonDsbStore）作为真实 DSB 通过证据。

## 8. 未覆盖 / 未决（不得声称完整交易日通过）

1. 集合竞价 09:15–09:25、早盘 09:30–11:30、午休 11:30–13:00、盘后固定价格交易 15:05–15:30 未采样
2. 跨交易日滚动（`_roll_session` 跨日清基线）未真实触发（仅代码审阅 + 单测）
3. 原生引擎回调路径（含 DCE.pp2402 SIGSEGV）未触碰；本次 Parser 推送使用 python 假引擎
4. 物理断网/防火墙级故障未做（禁止改宿主网络）；仅做进程内客户端链路失效注入
5. 主站切换仅覆盖 2 个显式主站 + 1 个不可达主站回落，未做运行中主站漂移
6. >100 只、全市场、长于 70 分钟的资源趋势未测
7. DSB 实时落盘读回阻塞（第 7 节）

## 9. 复现方式

见 commands.md；脚本 `outputs/eltdx/live/scripts/`（live_sample.py、cross_source_aligned.py、compare_parser_vs_raw.py、analyze_live.py、parser_empty_targets.py、final_facts.py、summarize_runs.py）。
