# T09 实时主站验收（独立 QA）

状态：**已完成可执行部分（2026-11-30 15:16）**。实测覆盖 **13:56–15:09 连续竞价尾段 + 收盘**；集合竞价、早盘、午休、盘后固定价格交易**未覆盖**；实时 DSB 落盘读回因本环境缺原生 `wtpy.wtcore` **阻塞**。

- 计划：docs/plans/eltdx-integration-implementation-plan.md「T09 — 实时主站与完整交易日验收」
- 契约：docs/plans/eltdx-interface-contract.md
- 运行手册：docs/ELTDX.md
- 环境：Windows，仓库 D:\\code\\wtpy；隔离 venv `outputs/eltdx/live/venv`（eltdx 3.3.7），仓库 .venv 未改动
- 被测修订：R1（T02 修复前长跑）/ R3 `4172c8df…` / **R4 `ed1a4ebf…`（byref 修复，最终复核）**，详见 acceptance-report.md 第 0 节
- 写范围：docs/validation/eltdx/live/、outputs/eltdx/live/

产物入口：

| 文件 | 内容 |
| --- | --- |
| acceptance-report.md | 验收结论、逐项证据、收盘观察项、未覆盖项 |
| commands.md | 执行命令与环境记录 |
| evidence-index.md | 原始采样/日志/数据文件索引 |
| defect-list.md | 观察项、未决与阻塞 |

原始数据：outputs/eltdx/live/runs/<run-id>/；汇总 outputs/eltdx/live/summary.json、final_facts.json；脚本在 outputs/eltdx/live/scripts/。
