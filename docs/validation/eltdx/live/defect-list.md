# T09 缺陷与未决项

## 缺陷

截至 2026-11-30 15:16，**未发现 P0/P1 级产品缺陷**。下列为需要 owner 决策的观察项。

## 观察项

1. **收盘后仍推送“同价同量、仅时间前进”的续期快照，并被映射为 tick 下发（P2 候选，需 owner 决策）**
   - 事实：parser_close 共 75 条 action_time ≥ 15:00:00 的 tick，其中 68 条与上一条价格、累计量、成交额完全相同，只有 `update_time_raw` 前进（SZSE.000001 在 15:00:57 / 15:01:57 / 15:02:57 均为 12.22 元、170,112,400 股、2,077,842,944 元）。
   - 成因：这些是订阅“7 秒续期”返回的当前快照；去重指纹含 `update_time_raw`（这是为了重连后不丢真实 tick 的刻意设计），因此内容级去重不会拦截。
   - 影响：下游会收到收盘后的平价 tick，DSB 侧形成收盘后记录；契约的白盘窗口是 [09:00:00, 16:00:00]，所以**不违反契约**，但数据语义需要明确（是否应在 15:00 后按“价格/累计量/成交额均未变”过滤，或由下游按会话时段处理）。
   - 证据：`outputs/eltdx/live/final_facts.json` 的 `close` 段；`runs/parser_close/ticks.jsonl`。
2. **动态退订会整条重建连接**：`unsubscribe` 一个代码即按新目标集合重建订阅（`subscribe_rebuilds`+1、`snapshots_resynced`+1），其余代码有约 1 个推送周期的空档（14:06:27 退订后其他 4 只当分钟 19 条 vs 平时 20 条）。与契约“去抖后整体重建”一致，高频动态订阅的抖动成本需 owner 评估。
3. **重连后可能重发一条与历史完全相同的 tick**：基线在重连时清空（防止丢新 tick），R3 复测的 233 条推送中出现 2 个代码各 1 条与重连前完全相同的记录（`exact_duplicates`）。属设计取舍，下游需容忍。
4. **非法 subscribe 参数被静默忽略**：R2 起原生入口（init/connect/disconnect/release/subscribe/unsubscribe）经 `_guard` 捕获异常并 warning 日志，不再向原生回调抛出；显式配置校验（构造参数 `codes`）仍抛 `EltdxCodeError`/`EltdxMarketError`（R4 复测确认）。这是 T08 SIGSEGV 的刻意修复，但运维视角下“拼错代码只打日志”需要知晓。
5. `release()` 后 `health().status` 为 `failed`（worker_running=0 的契约结果），不要当成故障。

## 未决 / 阻塞

1. **DSB 落盘读回阻塞（环境）**：无原生 `wtpy.wtcore`（仓库、PyPI wheel、T08 镜像均无），`WtDataHelper` 不可用；见 `outputs/eltdx/live/evidence/dsb_blocked.txt`。需在有原生核心的构建环境执行（lead 已说明由 ryzen Docker QA 覆盖）。
2. **原生引擎回调未验证**：按 lead 指示暂停；本报告假引擎推送不能作为 DCE.pp2402 SIGSEGV 已修复的证据。
3. **时段覆盖不完整**：仅 13:56–15:09，集合竞价/早盘/午休/盘后固定价格未覆盖。
4. **跨交易日滚动**未真实触发（仅代码审阅 + 单测）。
5. **物理断网**未做（禁止改宿主网络）；仅做进程内客户端链路失效注入。
6. **资源趋势**：70 分钟 RSS 109→162MB、句柄稳定，不足以证明长时间无慢泄漏；>100 只未测。
