# eltdx 缺陷账本（T07–T10 + 修复轮合并）

## 0. 状态口径

- **关闭**：代码已修，且有测试或 T08/T09/T10 复核证据；
- **接受**：不修（既有/环境/用户决策），必须写明限制与 workaround；
- **观察**：记录数据或行为现象，不为消除噪声改产品行为。

## 1. 阻断级（P0/P1）

| ID | 来源 | 级别 | 状态 | 归属 | 关闭/接受理由与证据 |
| --- | --- | --- | --- | --- | --- |
| D1 | T07 两轮复现 | P1 | **接受（用户决策）** | deploy/docker（`compose.yaml`） | monitor 端口 `${WTPY_MONITOR_HOST_PORT:-8099}:8080` 未绑定 loopback，守卫用例失败。用户已确认 **ryzen 为受信内网、允许适当放松**；该配置**仅该环境接受，公网/生产不得套用**。用例保持失败（不修、不 skip），eltdx 验收以 `--deselect` 显式排除并留日志：`outputs/eltdx/remediation/logs/d1-compose-guard.log`。 |
| D-1 | T08 | P1 | 关闭 | eltdx-docker | 容器停止/健康检查缺陷；T08 §3.13/§3.14 ryzen 原生重建复核通过（默认关闭/启用/回滚/停止退出码分类）。 |
| D-2 | T08/T09 | P1 | 关闭 | eltdx-parser（T02） | `parser_push_quote` 按值传 `WTSTickStruct` 在任意线程 SIGSEGV（139）；改为 `byref(tick)`（`EltdxParser.py:750`）。T08 §3.14 + T09 R3/R4 复核；本 T11 以 `test_launcher_parser_e2e.py` 断言 `is_pointer=True`、`pointer_null=False` 钉桩。 |
| D-3 | T08 | P1 | 关闭 | eltdx-docker（T05） | 产品 compose/挂载缺陷；T08 §3.12 复核通过。 |
| D-4 | T08 | P1 | 关闭 | eltdx-parser（T02） | datakit 引擎驱动全量订阅（`stocks.json` 广播）导致订阅风暴；改为 `extras.accept_engine_subscriptions` 默认 **false**、广播安全忽略并计数、显式 opt-in。T08 §3.14 复核；本 T11 以 `test_remediation_semantics_e2e.py` 钉桩（含 codes 为空不建连）。 |

## 2. T07 结构性（P2/P3）

| ID | 级别 | 状态 | 归属 | 说明 |
| --- | --- | --- | --- | --- |
| D2 硬编码 skip | P2 | 接受（既有） | tests/docker_runtime | `test_container_verification.py` 4 个容器用例 `@pytest.mark.skip`，与环境无关；容器真实结论由 T08 的 ryzen 镜像验收覆盖，不再依赖这些桩。 |
| D3 全仓收集 | P2 | 接受（既有） | 测试基础设施 | `pytest tests` 收集 **1265 collected / 2 errors**：`tests/abi` 与 `tests/integration/abi` 同名 `test_ctypes_layout.py`；`tests/analytics` 在非顶层 conftest 定义 `pytest_plugins`。eltdx 验收按显式目录集合执行，日志见 `collection-errors.log`。 |
| D4 tqsdk skip | P3 | 接受（设计内） | tests/datahelper | 真实 SDK 用例按设计 skip（124 passed, 1 skipped, 4 xfailed）。 |
| D5 无编译器 | P3 | 接受（既有） | tests/abi | 无 C++ 编译器，static_assert 未编译（ABI 137 passed 仍绿）。 |
| D6 归档文档引用 | P3 | 接受（既有） | tests/docker_runtime | 模块 docstring 指向已归档的 `docs/python-3.14-docker-review.md`。 |
| D7 LP64 跳过 | P3 | 接受（既有） | tests/abi | Windows 上 LP64 断言 skip（posix-only）。 |
| D8 仓库根残留 | P3 | **关闭** | 修复轮执行者 | 上轮记录 `f10-att-*/` 残留；本轮复查仓库根已无该目录，未跟踪集合干净。 |

## 3. T10 历史（A–D）与 F10（D9/D10）

| ID | 状态 | 归属 | 说明与证据 |
| --- | --- | --- | --- |
| A 适配层调用不存在的 `full_code/start_date/end_date/page/page_size` | 关闭 | eltdx-history（T03） | T10 §2.1/§2.3 实测修正；真实 `bars.get` 形态与适配层一致（`history_real_adapter.json`）。 |
| B 真实 `KlineBar` 直接喂 `bar_to_wt_fields`（缺 `trade_date/bar_time/volume_hand`） | 关闭 | eltdx-history（T03） | T10 §2.4 真实上游 ↔ DSB 读回逐值一致。 |
| C `has_more` 兜底与 `source_version=eltdx:unknown` | 关闭 | eltdx-history（T03） | 改为 `oldest>=start_date` 判定、`source_version=3.3.7`（T10 §2.3）。 |
| D CLI 强制 `--source-factory` | 关闭 | eltdx-history（T03） | 真实 client 自动装配；T10 §2.3 CLI 实跑 exit=0、added=466。 |
| 历史旧窗口线性分页（D8） | 观察（P3） | eltdx-history | offset 分页无日期窗口，查 1990 年窗口需 18 页才判空；限速下代价线性增长。单列，不改契约。 |
| D9 v1-only 老库错误类型 | **关闭** | eltdx-f10（T04） | `_read_events` 先判 `adj_factor_event` 表；缺表按 legacy 行数报 `eltdx.adj / legacy_single_factor`（`detail.schema="v1"`、`legacy_rows`），不再误报 `eltdx.storage`。本 T11 以 `test_remediation_semantics_e2e.py::test_v1_legacy_database_maps_to_legacy_single_factor` 钉桩。 |
| D10 anchor/start provenance | **关闭** | eltdx-f10（T04） | 优先级 显式 > 上游响应 > null；raw JSON 始终带 `anchor_date/start_date/anchor_source/start_source/anchor_rule`，缺值 `null`、来源随 `content_hash` 入库。本 T11 钉桩：优先级与 raw JSON 落库两条用例。 |
| D6 多 `--input` + 单 `--dataset` 强加 | 接受（P3） | eltdx-f10（T04） | 仍会把该 dataset 施于所有输入；workaround：按数据集分批调用 `sync`（help 已说明「只处理一个数据集」）。不阻断验收。 |
| D7 GBK 日志解码噪声 | 观察（P3） | 平台（非 eltdx） | 原生 `WtDtHelper.on_log_output` 以 utf-8 解码 GBK 日志，产生 “Exception ignored … UnicodeDecodeError”，非致命。 |

## 4. T09 实时观察项（不修，记录源行为）

| ID | 状态 | 说明 |
| --- | --- | --- |
| 观察 1：15:00 后续期快照 | 观察（P2 影响，非缺陷） | 13:56–15:09 窗口内 `parser_close` 有 **75 条** action_time ≥ 15:00:00 的记录，其中 **68 条**与上一条同价、同累计量、同成交额，仅 `update_time_raw` 前进（续期快照）；去重指纹含时间戳，故会作为新 tick 下发并可能在 DSB 形成收盘后平价记录。**这是上游源行为**：T11 不擅自过滤真实数据；是否在下游按「内容相同只更新时间」折叠或收盘后静默，需 owner 决策（建议在 T12 明确为产品口径而不是测试补丁）。 |

## 5. T11 新增观察（非阻塞）

| ID | 级别 | 说明 |
| --- | --- | --- |
| T11-O1 | P3 | 诊断接口命名/形态不一致：`accept_engine_subscriptions` 是 property，而 `ignored_codes()`/`ignored_total()` 是方法。测试按方法调用；若统一为 property 属 T02 可选整理，不影响行为。 |
| T11-O2 | P3 | 锚点口径两条路径需区分：采集映射层 `affine_factor_records` 是「显式 > 上游 > null」；离线 `--input` 记录自带 `anchor_*` 时 `build_adj_factor_event` **record 优先**（幂等重导不覆盖 provenance），显式参数只在记录缺锚点时补位。已在 `docs/ELTDX.md` 6.2 写明，避免 T12 误判。 |

## 6. 关闭计数

- P0：0 项（从未出现）。
- P1：4 项（D-1..D-4）全部关闭；D1 1 项按用户决策**接受**并限定环境。
- P2：D2/D3 接受、观察 1 记录；P3：若干接受/观察，均已列理由。
- **未决需要修的缺陷：0（无 P0/P1 未决）**。
