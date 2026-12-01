# T12 独立发布验收报告（eltdx 候选冻结）

- 验收 owner：`eltdx-release`（未参与任何实现），共享任务 task-12。
- 验收时间：2026-12-01 02:50–03:30 +08:00。
- 验收对象：HEAD `edd559160d09f40f3405e4c1818688b03a7da2f5` + 当前工作区（含全部未跟踪新文件）。
- 环境：Windows 开发机（离线回归）+ ryzen 主机（独立 Docker QA，受信内网）。
- 结论：**Conditional Go（有条件通过）**。P0=0，P1 未决=0；候选源码/镜像/配置已冻结；放行条件见第 7 节。未获用户另行批准不得执行 T13 灰度或生产变更。

## 1. 方法与独立资源

| 项 | 内容 |
| --- | --- |
| 离线回归 | 工作区 `.venv/Scripts/python.exe`（Python 3.14.6、pytest 9.2.0），显式目录集合；未改任何产品代码/测试/既有文档 |
| 日志 | `outputs/eltdx/release/logs/t12-*.log`（含 D1 失败原文） |
| ryzen QA 目录 | `/tmp/wtpy-eltdx-rc-20261201t0258`，全新目录/全新 tag/独立 compose project 与命名卷；未复用 T1700 或更早镜像 |
| 传输 | ryzen 的 SFTP 子系统不可用（`Could not open SFTP session`），改用内网 HTTP 临时服务：仅绑定 `192.168.2.6`，仅提供 `src.tar.gz` 与 `qa-assets.tar.gz`，端口 8899/8898/8897/8896/8895/8894 用完即停且确认关闭；两端 SHA-256 双向一致 |
| 镜像 | ryzen 原生重建：`wtpy-base:eltdx-rc-20261201T0258`、`wtpy-eltdx:eltdx-rc-20261201T0258` |
| 干净性 | 未触碰既有 `wtpy:0.9.9.3` 与 `wtpy-monitor-1`；QA 容器/卷收尾为 0 |

## 2. 需求 → 实现 → 测试 → 证据映射

| 需求 | 实现 | 测试 | 本次证据 |
| --- | --- | --- | --- |
| 实时字段/五档/时间戳 | `EltdxParser.py` + `EltdxCommon` 映射 | `tests/integration/eltdx_parser`、`eltdx_end_to_end` | 离线全绿；T09 13:56–15:09 真实主站对照 |
| uProcFlag=1、byref 推送 | `EltdxParser.py:836 push_quote_from_extended_parser(..., byref(tick), DEFAULT_PROC_FLAG)` | `test_launcher_parser_e2e.py` 指针断言 | 代码核对 + P8a `ticks_pushed=1` |
| 引擎订阅默认关闭（D-4） | `extras.accept_engine_subscriptions` 默认 false、广播安全忽略并计数 | `test_remediation_semantics_e2e.py` 两条用例 | 10/10 PASS；ryzen 日志出现「忽略引擎广播订阅」；`targets=3, pruned=0` |
| 显式 codes、裸六位拒绝 | `EltdxConfig` 校验 | 单测 + 容器 P4 | 裸六位代码 → exit 1 |
| 默认关闭 | `deploy/docker/config/datakit/eltdx.yaml`、`run_datakit.py` | `test_launcher_parser_e2e`、`test_docs_and_config_contract` | P3：`eltdx stays disabled`、`0 parsers started`、无发布端口、卷可写、重启保留 |
| 历史 DSB 回补 A–D | `wtpy/apps/EltdxHistory.py` | `tests/integration/eltdx_history` | 离线全绿；T10 §2 逐值一致 |
| F10 schema v2/raw/附件 | `wtpy/apps/eltdx_f10/*` | `tests/integration/eltdx_f10` | 离线全绿；T10 §9 生产采集 added=466/duplicate=0 |
| D9 v1 legacy 口径 | `verify.py:289 legacy_single_factor`、`store.py adj_factor_event` | `test_v1_legacy_database_maps_to_legacy_single_factor` | PASS；镜像内 `D9_legacy_marker/D9_v2_table=True` |
| D10 锚点 provenance | `mapping.py`/`models.py` 写 `anchor_source/start_source/anchor_rule` | 两条 anchor 用例 | PASS；镜像内 `D10_anchor_source/rule=True`；`docs/ELTDX.md` 6.2 口径一致 |
| 仿射复权 | `load_adj_factors`（仅全 offset=0）/ `load_final_his_bars`（逐根仿射） | `eltdx_f10` 用例 + T10 §9.3 | 离线全绿；文档 6.2 与实现一致 |
| Docker/自检 | `Dockerfile`、`Dockerfile.eltdx`、`run_datakit.py`、`verify_runtime.py`、`constraints-eltdx.txt` | `tests/docker_runtime` | 六目录合集 + ryzen P1–P10 |
| 回滚 | `enabled:false`、compose 二选一、基线镜像 | `test_docs_cover_start_stop_backup_and_rollback` | P3（关功能）+ P9（回基线）+ P10 清理 |

写范围自查：本次只写 `docs/validation/eltdx/release/` 与 `outputs/eltdx/release/`；`git status --porcelain` 验收前后逐字节一致（46 行，均为交付内容）。工作区中 `compose.yaml`/`deploy/docker/README.md` 的改动与 `docs/python-3.14-*.md` → `docs/archive` 的搬迁属**用户既有改动**，不计入 eltdx 产品口径。

## 3. 独立离线验收（2026-12-01 02:53–02:56，实测）

| 命令 | 结果 |
| --- | --- |
| 六目录联合（parser/history/f10/end_to_end/unit-common/docker_runtime，deselect D1） | **692 passed, 6 skipped, 1 deselected**（18.49 s） |
| `tests/integration` | 343 passed, 1 skipped |
| `tests/abi` | 137 passed |
| `tests/integration/offline` | 4 passed |
| `tests/datahelper` | 124 passed, 1 skipped, 4 xfailed |
| `tests/monitor` | 10 passed |
| `tests/integration/eltdx_end_to_end` | 31 passed；其中 remediation 语义 + 文档契约 10 passed |
| D1 `test_ports_are_published_on_loopback_only` | **1 failed（保留，不修不 skip）**：`'${WTPY_MONITOR_HOST_PORT:-8099}:8080'.startswith('127.0.0.1:')` 断言失败 |

D1 适用范围：用户已明确 ryzen 为受信内网、允许适当放松；该失败仅在该验收环境接受，**公网/生产不得套用**，上线前必须恢复 loopback 或前置鉴权（第 7 节）。

## 4. 最终候选镜像（全新 rc tag，ryzen 原生重建）

| 项 | 值 |
| --- | --- |
| 源码 tar | `wtpy-eltdx-t12-rc-src.tar.gz`，68,882,485 B，868 entries，SHA-256 `932e20c437c29baec6ab47cc653c5a9da5083fe4bce9a22696a5822190579a76` |
| 排除项 | `.git`/`.venv*`/`.pylibs*`/`.wheels`/`__pycache__`/`.pytest_cache`/`pytest-of-*`/`outputs`/`deploy/validation`（版本库、虚拟环境与既有 QA 产物，非源码）；源码完整性另由 HEAD+工作区 diff 与镜像内文件哈希证明 |
| QA 资产包 | `t12-qa-assets.tar.gz`，135,301 B，SHA-256 `8cdb29c2e38f75d132d2312a60b9443a13ff614ee32112e9b411a50d0662def2` |
| 基线镜像 | `wtpy-base:eltdx-rc-20261201T0258` = `sha256:84b38e095a3c5684318c23dc2a2fef951c83ddfee6b469050e8368c8fca7fcf1`，832,098,674 B，created 2026-12-01T03:03:13+08:00 |
| eltdx 镜像 | `wtpy-eltdx:eltdx-rc-20261201T0258` = `sha256:e1cdbfa6902ea470ac1e311e8e0e24b7749f12bfc5d6734d9fa5b4e558eb0aa1`，840,184,737 B，created 2026-12-01T03:03:40+08:00 |
| 构建 | `BASE_EXIT=0`（73 s）/ `ELTDX_EXIT=0`（24 s）；基线使用 `Dockerfile` 默认 pin `python:3.14-slim-bookworm@sha256:e60ad028…`；构建期断言 `eltdx native check ok: ['.../_native.abi3.so']` |
| 配置 | `dtcfg.eltdx.yaml` md5 `12d412140f86fe4014bf008d932193d4`；`eltdx.yaml` md5 `e544866f69937e588c3b1f73730961e1`（`enabled: false`） |
| 源码一致性 | 镜像内 `eltdx_f10/{cli,mapping,models}.py` 与 `EltdxParser.py` 的 SHA-256 与 Windows 工作区逐一相同（见候选 manifest） |

## 5. 最终镜像运行时检查（ryzen，实测）

| 检查 | 结果 |
| --- | --- |
| verify_runtime | 基线 `rc=0` 且无 eltdx 块；候选 `rc=0`，`{"version":"3.3.7","native_libraries":["_native.abi3.so"],"pip_check":"ok"}`；两者 Python 3.14.10、uid 10001 |
| native/pip/ABI | `ldd` 无缺库；`pip check rc=0`；`dist eltdx 3.3.7`；`wt_abi b'UNIX v0.9.9'`；`gcc/cc/cargo/rustc/maturin` 全 absent；`eltdx.http` 未安装（extras 关闭，符合契约） |
| F10 D9/D10 在镜像内 | `D9_legacy_marker/D9_v2_table/D10_anchor_source/D10_anchor_rule=True`；`F10Store.ingest_adj_factor_events/adj_factor_events` 存在；`cli --help` 正常；空库 `verify --root` 以 `no_database` 退出码 3（失败语义正确） |
| 默认关闭（产品配置） | `eltdx stays disabled: ... sets enabled=false (no TdxClient is created)`、`0 parsers started`、无 published ports、`market-data` 卷可写；停止 485 ms、exit 134；重启后 probe 文件仍在 |
| 配置错误 | 缺文档 → `[eltdx.config]` exit 1；裸六位代码 → `codes 中存在非法合约` exit 1 |
| enabled + 真实 7709（90 s） | **9/9 采样 running/exit 0/restarts 0**；`1 parsers started`；`EltdxCodeError` 计数 0；停止 514 ms、exit 134；重启后再次 `1 parsers started` |
| network=none | `IMPORT_OK 3.3.7`、进程存活、仅 `7709 TCP connect failed: Network is unreachable`；停止 381 ms、exit 139（既有 O-1） |
| 7709 egress smoke | `tcp_connect_ms=42.1`、`ping='pong'`、`600000` 快照 last_price=10.23（收盘态）、`egress_rc=0` |
| 回滚到基线镜像 | 基线容器 running、股票 basefiles 载入、`import eltdx` 失败（模块不存在）、`eltdx stays disabled`、停止 517 ms、exit 134 |
| 清理 | QA 容器 0、QA 卷 0，仅保留两个候选镜像；`wtpy-monitor-1`（`wtpy:0.9.9.3`）未受影响 |

## 6. DSB 与实时：实测结果与边界（不隐瞒）

| 项 | 结果 |
| --- | --- |
| DSB 读回（最终镜像） | 对 T08 已落盘 store（`qa-dsb-store`，2026-11-30 17:08 写入）只读复制后读回：`rt/ticks/SZSE/000001.dmb` 22 行、`SSE/600000.dmb` 2 行、`SSE/600004.dmb` 22 行；`rt/min1` 4/1/4 行 |
| DSB 往返（.dsb store→read） | 3 个代码 `store_ok=true`，行数 22/2/22 一致，**字段差异 0** |
| 无需 prune（D-4） | P8a：`TARGETS ['sh600000','sh600004','sz000001']`、`ticks_pushed=1`、`ticks_dropped_invalid=0`、`pruned=0`；日志出现「忽略引擎广播订阅」 |
| DSB **写入**回放（produce） | **未取得**：03:0x–03:2x 开盘前，QA harness 与产品 datakit（P5 enabled+真实 7709）均未产生 `rt/ticks/*.dmb`（仅 `.keep` 与 20 B `cache.dmb`）。已排除：prune=0、invalid=0、卷权限（uid 10001 可写）、目录缺失（预建 `rt/{ticks,min1,min5}` 后仍不落盘）、时间戳未来（fixture 固定 20261130 仍不落盘）。判定为 WtDataStorage 只在引擎认定的当日交易时段/真实成交推送下落盘的**环境时序限制**，需盘中复验（T13 首日必测） |
| 真实实时 | T09 覆盖 13:56–15:09 连续竞价尾段+收盘；本次 03:2x 仅验证连接/订阅/稳定性，不构成实时字段结论 |

T09 观察 1（15:00 后续期快照）**产品口径**：不擅自过滤真实记录。上游在 15:00 后仍推送 68 条「同价同量、仅 `update_time_raw` 前进」的续期快照（`parser_close` 共 75 条 action_time ≥ 15:00:00），去重指纹含时间戳故不会拦截；这是源行为，不用改代码/测试补丁掩盖。作为运维观察项：下游若需收盘后静默，应在消费端按 `(code, price, total_volume, total_turnover)` 折叠，或在 T13 观察期统计发生率；不阻塞当前发布范围。

## 7. 结论与放行条件

**Conditional Go**：在「ryzen 受信内网 + eltdx 默认关闭 + 小规模试运行」范围内可进入 T13 灰度准备；以下条件不满足前不得扩量、不得对外生产：

1. **D1 端口例外**：仅在 ryzen 内网接受；公网/生产必须恢复 `127.0.0.1:` 绑定或前置 HTTPS 反向代理+强认证+IP 白名单+审计；发布说明显式写出，避免被复制。
2. **盘中 DSB 写入复验（阻塞扩量）**：T13 首个交易日必须在真实成交时段重跑 produce/read（无需 prune），确认 `rt/ticks|min1|min5` 落盘与读回、`.dsb` 往返 0 差异；未通过不得扩量。
3. **T09 观察项**：按第 6 节口径写入运行手册（不过滤、下游可选折叠），T13 观察期统计发生率。
4. **D3 收集错误**：`pytest tests` 仍有 2 个既有收集错误（同名 `test_ctypes_layout.py`、`tests/analytics` 的 `pytest_plugins`），验收按显式目录集合执行，CI 需固化。
5. **D6 运维口径**：多数据集分批 `sync`（`--dataset` 会施于该次全部 `--input`）。
6. **不承诺项**：ARM64 wheel 未纳入；百只以上规模、集合竞价/午休/盘后固定价格交易、完整交易日、`restart: unless-stopped` 在正常退出下的语义均未在本次复测范围内。

## 8. 上线前检查单（T13 前置）

- [ ] 用户明确批准 T13 灰度（本次仅冻结候选，未执行任何环境变更）。
- [ ] 备份：配置、F10 SQLite（`backup`）、`raw/`+`attachments/`（同一 tar）、DSB、`market-data`/`runtime-data`/`datakit-data` 命名卷。
- [ ] 部署顺序：停 CTA → 部署默认关闭候选 datakit → verify_runtime 自检 → 仅对 3–5 只代码开启。
- [ ] 开启后检查：`1 parsers started`、`EltdxCodeError=0`、无重启、订阅数等于显式 codes。
- [ ] 盘中 DSB：落盘 + 读回 + .dsb 往返 0 差异。
- [ ] F10：`verify --root /var/lib/wtpy/storage/eltdx --require-attachment-files` 通过；v1 老库报 `legacy_single_factor`。
- [ ] 回滚预案：`enabled:false` → 回基线 compose/镜像 → 确认存量 SQLite/DSB 可读；回退触发线：数据错位、单位错误、持续断流、重复风暴、DSB/SQLite 损坏、资源超限、无法按时停止。
- [ ] 停止时间：`compose stop` 在 25 s `stop_grace_period` 内（本轮 0.38–0.52 s）。

## 9. 证据索引

| 路径 | 内容 |
| --- | --- |
| `docs/validation/eltdx/release/T12-candidate-manifest.md` | 冻结候选（源码/镜像/配置/夹具/脚本哈希） |
| `docs/validation/eltdx/release/T12-acceptance-report.md` | 本报告 |
| `outputs/eltdx/release/evidence/t12-ryzen-evidence.md` | ryzen 关键命令原文摘录 |
| `outputs/eltdx/release/logs/*.log` | Windows 离线回归日志（含 D1 失败原文） |
| `outputs/eltdx/release/{wtpy-eltdx-t12-rc-src.tar.gz,t12-qa-assets.tar.gz}` | 冻结源码包与 QA 资产包（含 `.sha256`） |
| ryzen `/tmp/wtpy-eltdx-rc-20261201t0258/logs/` | 完整运行日志，保留待复核 |
