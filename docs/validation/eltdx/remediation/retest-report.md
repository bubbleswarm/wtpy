# eltdx 修复轮复测报告（T11）

## 1. 环境与时点

- 宿主机：Windows（验收口径沿用 ryzen 受信内网环境，见 `docs/validation/eltdx/docker/T08-report.md`）；
- 解释器：`D:/code/wtpy/.venv/Scripts/python.exe`，CPython **3.14.6**，pytest **9.2.0**；
- 代码状态：工作区最新（HEAD `edd5591` + 各 owner 未提交交付；T11 未修改产品代码）；
- 时间：2026-12-01（Asia/Shanghai），全部离线（不访问行情主站、不构建镜像）。

## 2. 命令与真实计数

| # | 命令 | 结果 | 耗时 | 日志 |
| --- | --- | --- | --- | --- |
| 1 | `pytest` 六目录联合（parser/history/f10/end_to_end/unit-eltdx_common/docker_runtime，deselect D1） | **692 passed, 6 skipped, 1 deselected** | 20–25 s | `outputs/eltdx/remediation/logs/six-directory.log` |
| 2 | `pytest tests/integration -q -rA` | **343 passed, 1 skipped** | 21.59 s | `integration-all.log` |
| 3 | `pytest tests/abi -q -rA` | **137 passed** | 3.70 s | `abi.log` |
| 4 | `pytest tests/integration/offline -q -rA` | **4 passed** | 1.12 s | `integration-offline.log` |
| 5 | `pytest tests/datahelper -q -rA` | **124 passed, 1 skipped, 4 xfailed** | 2.94 s | `datahelper.log` |
| 6 | `pytest tests/monitor -q -rA` | **10 passed** | 33.60 s | `monitor.log` |
| 7 | `pytest …::test_ports_are_published_on_loopback_only -q` | **1 failed**（D1，接受） | 0.17 s | `d1-compose-guard.log` |
| 8 | `pytest tests --collect-only -q` | **1265 collected, 2 errors**（D3） | 3.54 s | `collection-errors.log` |

> 说明：日志由宿主捕获，单文件上限 64KB；#1 与 #8 的中间明细被截断，**末尾摘要行完整保留**，命令与退出码写在每个日志头部。

### 2.1 D1 失败原文（保留，不修不 skip）

```
FAILED tests/docker_runtime/test_compose_contract.py::test_ports_are_published_on_loopback_only
E  assert False
E   + where False = <built-in method startswith of str object at 0x...>('127.0.0.1:')
E   + where <built-in method startswith ...> = '${WTPY_MONITOR_HOST_PORT:-8099}:8080'.startswith
```

用户已确认：**ryzen 为受信内网、允许适当放松**；该 `compose.yaml` 配置**仅此环境接受，公网/生产不得套用**。因此 eltdx 验收以
`--deselect tests/docker_runtime/test_compose_contract.py::test_ports_are_published_on_loopback_only`
显式排除，而不是修改用例或 compose。

## 3. 与 T07 基线的差异

T07 复测为 676 collected / 669 passed / 6 skipped / 1 failed；本轮六目录为 **692 passed**（+23），来源：

1. T02 修复 `byref(tick)`、引擎订阅默认关闭后新增的原生安全/订阅用例；
2. T04 schema v2（`adj_factor_event`）、真实采集与 `load_final_his_bars` 用例；
3. **T11 新增 5 个集成钉桩**（`test_remediation_semantics_e2e.py`）：订阅 opt-in、空 codes 不建连、v1 老库 `legacy_single_factor`、锚点优先级、锚点 raw JSON 落库；`test_docs_and_config_contract.py` 增加 3 个文档 token。

`tests/integration` 全树由 T07 的 320 增至 343（新增 end_to_end 与 T04 v2 用例）。

## 4. 判定

- **无未决 P0/P1**：P1 共 5 项——D-1..D-4 已关闭并复核；D1 按用户决策接受且限定「仅 ryzen 内网」。
- P2/P3 全部写明接受理由或 workaround（见 `defect-ledger.md`）。
- eltdx 六目录 0 失败、0 未解释跳过；观测类问题（T09 15:00 续期快照、历史旧窗口分页、GBK 日志噪声）单列，不改真实数据、不改契约。
- **G3（无阻断/严重缺陷）判定：通过（带 D1 环境例外）**，可以 complete 并进入 T12。
