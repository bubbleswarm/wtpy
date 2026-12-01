# eltdx 发布验收（T12）索引

- `T12-acceptance-report.md`：独立验收报告（结论 **Conditional Go**，含需求→实现→测试→证据映射、实测计数、DSB 结果与边界、放行条件、上线检查单）。
- `T12-candidate-manifest.md`：冻结候选清单（HEAD、工作区 diff、源码 tar、镜像 ID/层 digest、配置/夹具/脚本哈希、失效条件）。
- 证据：`outputs/eltdx/release/evidence/t12-ryzen-evidence.md`（ryzen 原文摘录）、`outputs/eltdx/release/logs/`（Windows 离线回归与 D1 失败原文）、`outputs/eltdx/release/*.tar.gz` + `.sha256`（冻结源码包/QA 资产包）。
- `T13-canary-phase-a-report.md` / `T13-canary-phase-b-report.md`：灰度部署、回滚演练与盘中实时 writer/DMB/DSB 验收（**通过**）。
- `T14-final-report.md`：**最终结论**——2 只标的小范围灰度上线通过、继续观察不扩量；含观察指标、告警/停止条件、扩量前置条件与既有问题清单。
- 完整 ryzen 运行日志：`/tmp/wtpy-eltdx-rc-20261201t0258/logs/`（保留待复核）。

范围声明：本次验收未执行任何灰度或生产变更；T13 需用户另行明确批准。
