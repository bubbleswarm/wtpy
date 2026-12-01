# Python 3.14 升级专项导航

## 目标与边界

评估日期 2026-11-29，目标为标准 CPython 3.14（优先 Linux x86-64）并评估依赖最新版；3.14t 单列，不纳入首期。评估文档明确写着：**它是升级评估，不是上线验收证明**。具体判定以验证/复审报告中的证据为准。

## 报告地图

| 阶段 | 文档 | 作用 |
| --- | --- | --- |
| 改造前评估 | [upgrade-assessment.md](python-3.14-upgrade-assessment.md) | 当时的风险清单、硬门槛与后续实施进展表 |
| 执行证据 | [upgrade-validation.md](python-3.14-upgrade-validation.md) | 版本匹配、ABI 四层一致、static_assert、离线集成、.so 加载与运行态验证 |
| 依赖 | [dependency-validation.md](python-3.14-dependency-validation.md) | 生产/测试锁文件是否为最新非 yanked 稳定版、Linux wheel 可用性 |
| 核心改动 | [core-review.md](python-3.14-core-review.md) | pandas 3 CoW、native ABI、pushsvr 异步的独立复审 |
| 优化器 | [cta-review.md](python-3.14-cta-review.md)、[ga-hft-review.md](python-3.14-ga-hft-review.md) | CTA 的 spawn 改造、GA/HFT 的进程 map 与清理逻辑 |
| 容器 | [docker-review.md](python-3.14-docker-review.md) | Dockerfile / Compose / 部署脚本的交叉核对与修复验证 |
| 部署验收 | [deploy/validation/README.md](../../deploy/validation/README.md) | ryzen 主机的隔离验收方案与脚本 |

## 已记录的结论（摘要，细则以一手报告为准）

- 依赖锁不是「接近最新」而是等于最新非 yanked 稳定版；`pytest-timeout==2.4.0` 看似过期但 2.5.0 已被 yank，保持锁定是正确的。
- WonderTrader 头文件与随附 `.so` 版本匹配；header / C++ / ctypes / NumPy 四层 ABI 一致；Linux 上 `.so` 双环境 dlopen 与哈希一致。
- 离线集成测试入口已交付；CTA / GA / HFT 优化器、核心改动的两项 P2 问题在多轮复审中标记为已关闭并附独立测试数字。
- Docker 侧在最后一轮审查中记录为本地放行：无缓存构建、镜像自检、约束闭包与 Compose 校验通过。

## 仍需注意

- 评估文档中列出的硬门槛（容器、Linux 运行时、整库验收）以最新验证/复审章节的结论为准，不要把旧章节当作当前状态。
- 独立复审列出的开放项（如 PushSvr 订阅鉴权与队列、run_new 既有缺陷）见 [refactoring-backlog.md](../plans/refactoring-backlog.md)。

返回：[计划索引](../plans/README.md) · [文档索引](../README.md)
