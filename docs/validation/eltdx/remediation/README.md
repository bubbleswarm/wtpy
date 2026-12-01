# eltdx 修复轮复测与集成收尾（T11）

- **owner**：eltdx-integrator（task-11）
- **范围**：汇总 T07–T10 与修复轮缺陷账本、重跑回归、更新 `docs/ELTDX.md`、给出 T12 候选建议。
- **写范围**：`docs/validation/eltdx/remediation/`、`outputs/eltdx/remediation/`、`docs/ELTDX.md`、
  `tests/integration/eltdx_end_to_end/`。**未修改任何产品代码**。

## 产物

| 文件 | 内容 |
| --- | --- |
| `defect-ledger.md` | T07–T10 + 修复轮合并账本：级别、状态、归属、关闭/接受理由、证据 |
| `retest-report.md` | 本轮命令、真实计数、D1 失败原文、判定与口径 |
| `final-diff-review.md` | 本轮最终 diff 范围与自检结论 |
| `t12-recommendation.md` | 是否可进入 T12、附条件与最小复核集合 |
| `../../..` `outputs/eltdx/remediation/logs/` | 8 份测试日志（命令、退出码、pytest `-rA` 明细） |

## 环境

- Windows 宿主机（ryzen 受信内网验收环境口径见 `docs/validation/eltdx/docker/T08-report.md`）；
- 仓库 `.venv`：CPython 3.14.6，pytest 9.2.0；
- 全部离线 mock（不访问行情主站、不构建镜像）；Docker 真实镜像结论沿用 T08 的 ryzen 证据。

## 重跑（真实命令）

```bash
P=.venv/Scripts/python.exe
$P -m pytest tests/integration/eltdx_parser tests/integration/eltdx_history \
   tests/integration/eltdx_f10 tests/integration/eltdx_end_to_end \
   tests/unit/eltdx_common tests/docker_runtime -q \
   --deselect tests/docker_runtime/test_compose_contract.py::test_ports_are_published_on_loopback_only
$P -m pytest tests/integration -q -rA        # 343 passed, 1 skipped
$P -m pytest tests/abi -q -rA                # 137 passed
$P -m pytest tests/integration/offline -q    # 4 passed
$P -m pytest tests/datahelper -q             # 124 passed, 1 skipped, 4 xfailed
$P -m pytest tests/monitor -q                # 10 passed
```

## 结论摘要

六目录联合 **692 passed / 6 skipped / 1 deselected**；integration/ABI/offline/datahelper/monitor
全绿；唯一失败是被用户决策接受的 D1（`compose.yaml` monitor 端口脱离 loopback，仅 ryzen 内网
接受、公网不得套用）。**无未决 P0/P1**，可进入 T12。
