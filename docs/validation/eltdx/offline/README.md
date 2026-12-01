# eltdx 离线验收（T07，第 2 轮复核）

独立离线 QA 产出，owner `eltdx-qa-offline`（未参与 T01–T06 及修复轮实现）。

- 主报告：[acceptance-report.md](acceptance-report.md)（含第 1 轮 vs 第 2 轮对照）
- 缺陷清单：[defect-list.md](defect-list.md)（D1–D8）
- 命令原文：[commands.md](commands.md)
- 原始日志与环境：`outputs/eltdx/offline/evidence/round2/`（第 1 轮证据保留在 `round1/`）

**一句话结论**：修复轮新增 114 项测试后，六目录联合 **676 收集 / 669 通过 / 6 跳过 / 1 失败**；eltdx 模块自身 0 失败、0 跳过、无新增缺陷。唯一失败为**既有 D1**（`compose.yaml` monitor 端口脱离 loopback，P1，非 eltdx 模块，两轮均复现且未修复），故 G3 出口门**不通过**。报告完成不代表缺陷不存在。
