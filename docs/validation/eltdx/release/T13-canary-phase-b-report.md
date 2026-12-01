# T13 阶段 B 报告：盘中实时 writer / DMB / DSB 验收（eltdx 2 只小灰度）

- 执行 owner：`eltdx-release`，task-13（本轮完成后 complete）。
- 时间窗口：2026-12-01 **09:28–09:40** +08:00（开盘后连续竞价；09:30 起有真实 tick）。
- 候选：`wtpy-eltdx:eltdx-rc-20261201T0258`（`sha256:e1cdbfa6902e…`），未替换、未重建。
- 灰度范围：2 只（`SSE.600000`、`SZSE.000001`），`accept_engine_subscriptions` 未开启，未扩量。
- 结论：**通过**（阶段 B 五项全部满足），可以结束本次灰度；生产全量切换仍不在本次授权内。

## 1. 只读前置确认（09:39:15）

| 项 | 值 |
| --- | --- |
| 容器 | `wtpy-datakit-1` running，`restarts=0`，`exit=0`，`ports={}`，uid 10001，容器 id `60ca0b0f5309…`，StartedAt 2026-11-30T19:43Z（=03:43+08，自阶段 A 未重启） |
| 配置 | `enabled: true`、`codes: ["SSE.600000", "SZSE.000001"]`、`extras: {}`（`accept_engine_subscriptions` 计数 0） |
| 7709 | 2 条 ESTABLISHED 到 124.71.187.72:7709（uid 10001） |
| monitor | `wtpy-monitor-1` running(healthy)，8099 探活正常；未改动 |

## 2. 真实 tick 与 Parser push

- 引擎日志（09:28 起窗口）：`200 ticks received from exchange SSE` / `200 ticks received from exchange SZSE`，每分钟稳定递增（80→100→120→140→160→180→200），无中断。
- 订阅面仍为 2 只：`registered: codes=2`、`1 parsers started`；启动时仅一条「忽略引擎广播订阅」，**无全市场广播**。
- `Traceback` / `EltdxCodeError` 计数 = **0**；`restarts=0`。

## 3. 原生 WtDataStorage 落盘（rt/）

| 文件 | 大小 | 修改时间（容器内） |
| --- | --- | --- |
| `rt/ticks/SSE/600000.dmb` | 1,280,024 B | 09:39:54 |
| `rt/ticks/SZSE/000001.dmb` | 1,280,024 B | 09:39:57 |
| `rt/min1/SSE/600000.dmb` | 21,144 B | 09:39:52 |
| `rt/min1/SZSE/000001.dmb` | 21,144 B | 09:39:51 |
| `rt/min5/SSE/600000.dmb` | 4,248 B | 09:39:52 |
| `rt/min5/SZSE/000001.dmb` | 4,248 B | 09:39:51 |

SHA-256：`8da89b7c…`（600000 ticks）、`fc563745…`（000001 ticks）、`328feeb7…/e0eff58f…`（min1）、`dc319b84…/bfed78f1…`（min5）。

## 4. WtDataHelper 读回与字段核对（容器内）

| 代码 | 行数 | 必备字段 | total_volume 单调 | action_time 单调/in-session | 价格>0 | 不同价格数 | 不同累计量数 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| SSE.600000 | 195 | 全部齐全（含 5 档 20 个字段） | 是 | 是（93001000–93939000） | 是 | 14 | 194 |
| SZSE.000001 | 195 | 全部齐全 | 是 | 是（93000000–93942000） | 是 | 13 | 195 |

- 首行/末行关键值：600000 首 10.12 / 累计 536,300 股 / 额 5,428,070 元 → 末 10.07 / 10,077,600 股 / 101,525,424 元；000001 首 12.18 / 928,600 股 → 末 12.12 / 17,809,200 股 / 215,812,656 元；`trading_date=action_date=20261201`。
- 五档：末行 bid/ask 各 5 档齐备（价格/数量），bid<ask、量非负。
- 分钟线：min1 各 10 行、min5 各 2 行；末根 600000 min1 10.07（10.06/10.07/10.06）、min5 10.07（10.05/10.10/10.03，量 3,780,100）；000001 min1 12.12、min5 12.12（12.09/12.14/12.09，量 4,392,000）。

## 5. 与可信公开源对照（qt.gtimg.cn，09:40:04）

| 代码 | 公网价 | DMB 末价 | 价差 | 公网累计(手) | DMB 累计(手) | 差 | 说明 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 600000 | 10.07 | 10.07 | **0.00** | 101,653 | 100,776 | 877 | DMB 末 tick 09:39:39，对照快照 09:40:00，约 21 s 时差 |
| 000001 | 12.12 | 12.12 | **0.00** | 180,495 | 178,092 | 2,403 | DMB 末 tick 09:39:42，约 18 s 时差 |

价格零差异；累计量差值方向与时间差一致（对照源更晚、量更大），未发现单位或口径错误。

## 6. DSB store/read 往返

| 代码 | .dsb 文件 | 行数 | store_ok | 字段差异 |
| --- | --- | --- | --- | --- |
| SSE.600000 | `rt-verify/SSE.600000.dsb` | 195 | true | **0** |
| SZSE.000001 | `rt-verify/SZSE.000001.dsb` | 195 | true | **0** |

逐字段比较（exchg/code/价格/量额/五档/日期/action_time 等 60+ 字段）差异 0，行数一致。

## 7. 判定

| 验收项 | 结果 |
| --- | --- |
| 1) 09:30 后真实 tick/Parser push | 通过（SSE/SZSE 各 200 条累计、持续递增） |
| 2) WtDataStorage 生成 rt/ticks、rt/min1、rt/min5 | 通过（6 文件、时间戳 09:39、大小合理） |
| 3) WtDataHelper 读回字段核对 | 通过（字段齐、单调、in-session、五档齐、与公网价 0 差） |
| 4) DSB 往返差异 0 | 通过（195/195 行、0 差异） |
| 5) 异常/重启/全市场广播/monitor | 通过（0 异常、restarts=0、仅 2 只、monitor healthy） |

**结论：阶段 B 通过，本次 2 只灰度可结束。** 未做生产全量切换，未扩量；后续是否扩量需用户另行批准（D1 端口松弛仍仅适用 ryzen 内网）。

## 8. 证据

- ryzen：`/home/ubuntu/wtpy-canary/20261201T0940/evidence/`（`rt-files.txt`、`rt-hashes.txt`、`rt-verify-report.json`、`datakit-pb-window.log`）；容器内报告 `/var/lib/wtpy/storage/rt-verify-report.json`、DSB 在 `/var/lib/wtpy/storage/rt-verify/`。
- Windows：`outputs/eltdx/canary/evidence/t13-phase-b-evidence.md`。
- 阶段 A 报告：`T13-canary-phase-a-report.md`（部署、备份、回滚演练、旧镜像回滚缺陷）。
