# T07 离线回归缺陷清单（第 2 轮复核后）

分级：**P0** 数据损坏/无法启动；**P1** 安全暴露或功能不可用、阻断出口门；**P2** 有风险但有绕行或验收覆盖缺口；**P3** 文档/环境/卫生问题。
"既有"= 在 T01–T06 工作树之前就存在；"本轮新记录"= 本轮复核期间发现但非本 QA 产生。

复测前置：`cd D:/code/wtpy && P=.venv/Scripts/python.exe`

## 状态总览

| ID | 级别 | 状态 | 归属 | 一句话 |
| --- | --- | --- | --- | --- |
| D1 | P1 | **开放（两轮均复现）** | deploy/docker | monitor 端口脱离 loopback，守卫用例失败 |
| D2 | P2 | 开放（既有） | T08 / docker_runtime | 4 个容器用例硬编码 skip |
| D3 | P2 | 开放（既有） | 测试基础设施 | 全仓收集 2 个错误 |
| D4 | P3 | 既有（设计内） | datahelper | tqsdk 真实 SDK skip |
| D5 | P3 | 既有 | ABI | 无 C++ 编译器 |
| D6 | P3 | 既有 | docker_runtime | 引用已归档文档路径 |
| D7 | P3 | 既有 | ABI | LP64 断言 Windows 跳过 |
| D8 | P3 | **本轮新记录** | 修复轮执行者 | 仓库根残留 f10-att-* 数据根 |

---

## D1（P1，两轮复现）compose.yaml 的 monitor 端口脱离 loopback

```text
FAILED tests/docker_runtime/test_compose_contract.py::test_ports_are_published_on_loopback_only
AssertionError: monitor publishes '${WTPY_MONITOR_HOST_PORT:-8099}:8080' beyond loopback
```

**现状**：第 2 轮复核时 `compose.yaml:34` 仍为 `"${WTPY_MONITOR_HOST_PORT:-8099}:8080"`（0.0.0.0），`deploy/docker/README.md` 仍写"宿主机监听所有网卡"。修复轮**未处理**该项。

**影响**：monitor 控制台（含内置超管账号）对局域网可达；与仓库原有"仅 loopback + SSH 隧道"约定及既有守卫用例冲突。T07 不得通过屏蔽用例收场。

**复现/复测**：

```bash
$P -m pytest tests/docker_runtime/test_compose_contract.py -q -k loopback
# 本轮记录：1 failed, 15 deselected → outputs/eltdx/offline/evidence/round2/repro_loopback_failure.log
```

**处置（owner 决策，QA 不改）**：① 回退为 `"127.0.0.1:${WTPY_MONITOR_HOST_PORT:-8099}:8080"` 并回退 README；或 ② 若为有意，先完成安全评审（token/HTTPS 反代/IP 白名单），再由 owner 显式更新用例与文档并在 T12 登记接受的风险。任何情况下不得删除/跳过该用例。

---

## D2（P2，既有）4 个容器验收用例硬编码 skip

`tests/docker_runtime/test_container_verification.py` 的 4 个用例全部写死 `@pytest.mark.skip(reason=CONTAINER_REASON)`。第 1 轮该机 Docker daemon 29.8.2 **可达**、第 2 轮不可达，**两轮都 skip** —— 证明 skip 状态与 daemon 无关，而是硬编码。这 4 条容器内断言（新卷可写、默认命令自检、token 健康检查、构建上下文体积）在任何环境都不会执行，属 T07「是否跳过关键测试」的覆盖缺口。

**归属**：T08（`eltdx-qa-docker`）应改为真实执行或 `skipif` 依据 daemon 探测，并把理由与事实对齐。

## D3（P2，既有）全仓 `pytest tests` 无法一次性运行

```text
ERROR tests/analytics - Defining 'pytest_plugins' in a non-top-level conftest is no longer supported
ERROR tests/integration/abi/test_ctypes_layout.py - import file mismatch（与 tests/abi 同名）
1242 tests collected, 2 errors（第 1 轮 1128 collected）
```

**影响**：全仓回归只能退化为 `--ignore=tests/analytics --ignore=tests/integration/abi`（本轮 1197 passed / 1 failed / 11 skipped / 4 xfailed）。**归属**：测试基础设施 owner；修法同第 1 轮（根 conftest 收拢 pytest_plugins；两个同名文件之一改名或加 `__init__.py`）。

---

## D4（P3，既有，设计内）tqsdk 真实 SDK 用例 skip
需 `.venv-tqsdk314`（tqsdk 3.10.6 要求 pandas<3.1）且联网；离线范围外。

## D5（P3，既有）C++ ABI 静态断言未编译
`tests/integration/native/test_abi_static_assert_runs.py` skip："no C++ compiler available"；ctypes/NumPy 布局由 `tests/abi`（137 passed）覆盖。

## D6（P3，既有）容器验收模块引用已归档文档
`test_container_verification.py` docstring 指向 `docs/python-3.14-docker-review.md`，实际已移至 `docs/archive/`。

## D7（P3，既有）LP64 ctypes 断言仅在 posix 执行
`test_verify_runtime_logic.py::test_ctypes_layout_asserts_lp64_on_posix` 在 Windows skip。

---

## D8（P3，本轮新记录，非本 QA 产生）仓库根残留 f10-att-* 数据根目录

**现象**：仓库根存在 `f10-att-lh0cmdoa/`、`f10-att2-cp3m3kqu/`（mtime 2026-11-30 16:01），内含 `eltdx_f10.sqlite3`、`attachments/`、`raw/`、`state/`、`.writer.lock`；均未被 `.gitignore` 覆盖，`git status` 显示为未跟踪。

**判定不是测试产物**：本轮 pytest 开始/结束的未跟踪集合 diff 为 **rc=0**（无新增路径），说明现有测试会清理自己的临时目录；这两个目录来自修复轮的手工验证（在 16:01 生成）。

**影响**：仓库卫生/证据污染风险（F10 库文件误提交），并让 `git status` 噪声掩盖真实变更。

**建议**：由修复轮执行者删除并在 `.gitignore` 增加 `/f10-att*`（另：`/tmp*` 已被 `/tmp*` 规则覆盖，无需处理）。复测：`git status --porcelain=v1 | grep f10-att` 应为空。

---

## 已知既有 xfail（不计入缺陷）

| 用例 | 已知缺陷 |
| --- | --- |
| `test_dh_tushare.py::test_trans_code_futures_contract_is_not_inverted` | 期货分支保留品种码、丢合约月份 |
| `test_dh_tushare.py::test_trans_code_futures_lowercase_product` | 小写品种码被大写但月份丢失 |
| `test_dh_rqdata.py::test_dmp_bars_to_db_uses_ohlc_columns` 等 2 条 | high/low/close 全用 open 列填充 |

均既有、已显式 `xfail` 标记，与 eltdx 无关。
