# T09 证据索引

原始数据根：`outputs/eltdx/live/runs/<run-id>/`；汇总：`outputs/eltdx/live/summary.json`、`outputs/eltdx/live/final_facts.json`。

| run-id | 时间 | 修订 | 内容 |
| --- | --- | --- | --- |
| smoke_raw | 13:54 | R1 | 2 只 raw 冒烟（26 条） |
| smoke_parser | 13:55 | R1 | Parser 冒烟：首笔前 `status=stale` 的证据 |
| raw_close | 13:56–15:09 | R1 | 5 只 raw 长跑；14:21:25 链路失效注入，收盘后恢复收 66 条 |
| parser_close | 13:56–15:07 | R1 | 5 只 Parser 长跑；14:06 退订 / 14:11 重订 / 14:26 kill；收盘段数据 |
| scale100_raw | 14:11 | R1 | 100 只 raw 60s（1972 条） |
| scale100_parser | 14:12 | R1 | 100 只 Parser 60s（2050 接收 / 2043 推送） |
| cross_aligned_1411 | 14:11 | R1 | 5 只 × 腾讯同秒对齐 36 行（价/五档/量全一致） |
| cross_host_sh / cross_host_hw | 14:11 | R1 | 显式主站 180.153.18.170 / 124.71.187.122 对照 |
| cross_1418 | 14:08 | R1 | 未对齐对照（含 3s 时差反例，仅说明方法） |
| empty_targets | 14:14 | R1 | 清空目标→关连接→重订→release |
| restart_a / restart_b | 14:16–14:18 | R1/R2 | 进程重启两次（48 / 44 tick） |
| raw_recover | 14:22–14:24 | R1 | 链路失效 + 新客户端恢复（39 tick / 60s） |
| parser_rev6 | 14:21–14:24 | R3 | rev6 生命周期复测：动态订阅、kill、reconnects=1、停止 0.203s |
| pair2_raw / pair2_parser | 14:29–14:30 | R3 | 同时段 raw+parser 配对，join 98 条 / 980 字段 / 0 不一致 |
| r4_raw / r4_parser | 15:11–15:13 | **R4** | byref 修订：45 tick（CArgObject）、join 45 / 450 字段 / 0 不一致 |
| r4_inject | 15:14 | **R4** | kill 注入：reconnects=1、disconnect 0.027s |
| r4_empty | 15:15 | **R4** | 清空目标/重订/release 复测（0.175s） |

每个 run 目录内：`records.jsonl`（raw 原始记录/资源快照）、`ticks.jsonl`（WTSTickStruct 全字段 + tick_arg_kind）、`health.jsonl`（health + 资源曲线）、`run.log`/`console.log`（时间线）、`meta.json`（起止/计数/停止耗时）、`analysis.json`（单调性/重复/五档序/分钟桶）、`parser_vs_raw.json`（配对核对）。

其他证据：

- `outputs/eltdx/live/evidence/dsb_blocked.txt`：原生核心缺失的 4 条命令与输出
- `outputs/eltdx/live/final_facts.json`：报告数字（含收盘平价 tick 统计）
- `outputs/eltdx/live/scripts/`：live_sample.py、cross_source_aligned.py、compare_parser_vs_raw.py、analyze_live.py、parser_empty_targets.py、final_facts.py、summarize_runs.py
- `outputs/eltdx/live/venv/`：隔离环境（eltdx 3.3.7）
- `outputs/eltdx/live/wheels/`：PyPI wtpy wheel 与清单（证明无 wtcore）
