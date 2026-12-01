# T14 最终结论：eltdx 2 只标的小范围灰度上线（通过，继续观察）

- Owner：`eltdx-release`，共享任务 task-14。
- 结论时间：2026-12-01 09:42 +08:00。
- **本目标范围**：仅「SSE.600000、SZSE.000001 两只标的的小范围灰度上线并通过验收」。**不是全量切换**；当前**继续观察**，不扩量。
- 结论：**有条件通过（小范围灰度上线成立）**；扩量/正式切换需用户另行批准并补充验证（见 §8）。

## 1. 上线对象与冻结身份

| 项 | 值 |
| --- | --- |
| 候选镜像 | `wtpy-eltdx:eltdx-rc-20261201T0258` = `sha256:e1cdbfa6902ea470ac1e311e8e0e24b7749f12bfc5d6734d9fa5b4e558eb0aa1` |
| 源码 | HEAD `edd559160d09f40f3405e4c1818688b03a7da2f5` + 工作区；源码包 `outputs/eltdx/release/wtpy-eltdx-t12-rc-src.tar.gz`（SHA-256 `932e20c4…`，868 entries） |
| 配置 | `dtcfg.eltdx.yaml` md5 `12d41214…`；`eltdx.yaml` md5 `e544866f…`（冻结时为 `enabled:false`、`codes:[]`） |
| 灰度实际配置 | 仅 `enabled: true`、`codes: ["SSE.600000","SZSE.000001"]`、`extras: {}`（引擎订阅 opt-in 未开启） |
| 冻结清单 | `docs/validation/eltdx/release/T12-candidate-manifest.md` |

## 2. 验收证据汇总

### 2.1 离线与镜像（T12）

| 项 | 结果 |
| --- | --- |
| 六目录联合 | **692 passed / 6 skipped / 1 deselected** |
| integration / abi / offline / datahelper / monitor / end_to_end | 343(+1 skip) / 137 / 4 / 124(+1 skip,4 xfail) / 10 / 31 |
| remediation + 文档契约语义测试 | 10/10 PASS（D-4 默认关闭、v1 legacy 口径、锚点 provenance 等） |
| verify_runtime | 基线 rc=0（无 eltdx 块）、候选 rc=0（3.3.7 / `_native.abi3.so` / pip check ok）；Python 3.14.10、uid 10001 |
| native / ABI / 无编译器 | `ldd` 无缺库；`wt_abi UNIX v0.9.9`；gcc/cargo/rustc 全 absent；`eltdx.http` 未装 |
| 默认关闭 / 配置错误 | `eltdx stays disabled` + `0 parsers started`；缺文档与裸六位代码均 exit 1 |

### 2.2 真实行情（T09 + T13 阶段 B）

| 项 | 结果 |
| --- | --- |
| T09（13:56–15:09，连续竞价尾段+收盘） | 字段与腾讯同秒对齐、收盘撮合正常、生命周期/重连/动态订阅/清空目标均通过 |
| T13 阶段 B（09:28–09:41，本候选） | SSE/SZSE 各累计 **200→240 条**真实 tick，稳定递增、无中断 |
| 公网对照（qt.gtimg.cn 09:40:04） | 600000 价差 **0.00**、量差 +877 手；000001 价差 **0.00**、量差 +2,403 手（与约 20 s 时差方向一致） |
| 健康 | `Traceback`/`EltdxCodeError` = 0、`restarts=0`、无全市场广播（仅启动 1 条「忽略引擎广播订阅」） |

### 2.3 存储与 DSB

| 项 | 结果 |
| --- | --- |
| 原生落盘 | `rt/ticks` 2 文件（各 1,280,024 B）、`rt/min1` 2 文件（21,144 B）、`rt/min5` 2 文件（4,248 B），盘中持续追加 |
| 读回 | 每只 **195 行**，必备字段缺失 0（含五档 20 字段）；`total_volume`/`action_time` 单调、in-session、`trading_date=20261201` |
| .dsb 往返 | 195/195 行、`store_ok=true`、逐字段差异 **0** |
| 历史 day 导入 | 2 只、2026-11-24..28：`fetched=8 added=8 duplicates=0 failed=0`，rc=0 |
| T09 15:00 观察 | 收盘后 68 条同价同量续期快照属源行为，**不擅自过滤**，列为运维观察项 |

### 2.4 F10 与仿射复权

| 项 | 结果 |
| --- | --- |
| 真实采集 | `sync --codes SSE.600000`：`added=466 duplicate=0 failed=0`，rc=0；数据集 profile/financial/theme/announcement/dividend/adj_factor_event |
| verify | rc=0：integrity ok、schema v2、raw `checked=439 missing=0`、`legacy_rows=0`、`adj_factor_event.values` ok |
| 复权口径 | 600000 27 条事件含非零 offset → `load_adj_factors` 正确报 `offset_not_representable`（不 scale-only），须走 `load_final_his_bars` 精确仿射 |
| 备份/恢复 | 在线 sqlite 备份（SHA-256 `061331ad…`）+ raw tar（`524330d2…`）；只恢复库 → verify rc=3 且 raw missing=439（文档化边界），补 raw 后 rc=0 |
| D9/D10 | 镜像内 `legacy_single_factor`/`adj_factor_event`/`anchor_source`/`anchor_rule` 均在；v1 老库报 `legacy_single_factor` 而非 storage 错误 |

### 2.5 Docker / 回滚

| 项 | 结果 |
| --- | --- |
| 部署形态 | 同候选镜像、既有正式卷（首次创建 `wtpy_{datakit-data,runtime-data,market-data}`）、`user 10001`、`ports={}`、`stop_grace_period 25s` |
| 停止 | 候选停止 0.51–0.64 s（远小于 25 s 宽限） |
| 回滚（已验证） | **`wtpy-base:eltdx-rc-20261201T0258` + `enabled: false`**：启动成功、`eltdx_module_present False`、`eltdx stays disabled`、`0 parsers started`、停止 505–537 ms |
| 回滚（禁止） | **`wtpy:0.9.9.3` 旧生产镜像不可用**：与生产 compose 组合启动失败（runc 无法在只读 `/etc/wtpy` 下创建 `common` 挂载点；旧镜像无 `/etc/wtpy`）。该既有挂载缺陷**尚未修复**，不得作为回滚目标 |
| monitor | `wtpy-monitor-1` 全程 healthy，未改动 |

## 3. 当前灰度状态（09:42 只读复核）

| 项 | 值 |
| --- | --- |
| 容器 | `wtpy-datakit-1`（`60ca0b0f5309…`）running、`restarts=0`、`exit=0`、无入站端口、uid 10001 |
| 订阅 | 2 只显式代码；`accept_engine_subscriptions` 未开启；启动后仅一条广播忽略记录 |
| 连接 | 2 条 7709 ESTABLISHED |
| 数据 | tick 持续增长（09:41:54 达 240 条/所）；rt/ 文件持续追加（09:41 更新） |
| 异常 | 全量日志 `Traceback`/`EltdxCodeError` 计数 0 |

## 4. 已知边界与不隐藏项

1. **监控端口全网段绑定**：`compose.yaml` 的 monitor 端口映射为全网段绑定（`8099:8080`，非 loopback），对应 D1 用例 `test_ports_are_published_on_loopback_only` **仍为失败**（不修不 skip）。用户已确认 **ryzen 为受信内网、允许适当放松**；该放行**仅限该环境**，公网/生产必须恢复 loopback 或前置 HTTPS+强认证+白名单+审计。
2. **porter 停止退出码 134/139**：容器停止时出现 134（`stop` 路径）与 `network=none` 下的 139，属既有原生退出行为（O-1），未在本次修复；不影响停止时限与数据完整性，但属已知噪声，**不得**宣传为"正常退出 0"。
3. **全仓 pytest 收集问题**：`pytest tests` 仍有 2 个既有收集错误（`tests/abi` 与 `tests/integration/abi` 同名 `test_ctypes_layout.py`；`tests/analytics` 在非顶层 conftest 定义 `pytest_plugins`）。验收使用显式目录集合，CI 需固化。
4. 覆盖边界：集合竞价、午休、盘后固定价格交易、完整交易日、百只规模、ARM64 wheel、`restart: unless-stopped` 在正常退出下的语义未验证；D6 多 `--input` + 单 `--dataset` 仍需分批 `sync`。
5. T09 15:00 后续期快照（75 条中 68 条同价同量）为源行为，已在报告与运行手册口径中记录；下游如需静默应在消费端按 (code, price, total_volume, total_turnover) 折叠。

## 5. 继续观察指标（当前灰度）

| 指标 | 期望/阈值 | 采集方式 |
| --- | --- | --- |
| 进程存活 | `running` 持续，`restarts=0` | `docker inspect` / compose ps |
| 解析器错误 | `EltdxCodeError`=0、`Traceback`=0 | `docker logs` 计数 |
| 推送节奏 | 两只每分钟均有 tick（实测 ~20 条/代码/分钟，随行情波动） | 日志 `ticks received` |
| 订阅面 | 仅 2 个目标；广播忽略计数不再增长 | 日志 + ignored 计数 |
| 落盘 | `rt/ticks|min1|min5` 按分钟推进并可读回 | 文件时间戳 + 读回探针 |
| DSB | 读回行数与 .dsb 往返差异 0 | 复用 T13 阶段 B 读回脚本 |
| 磁盘 | `market-data` 卷增长平稳（当前卷总量 2.2 GB） | `docker system df` / `du` |
| 监控 | monitor healthy，8099 可达 | `/hasbt` |

## 6. 告警与停止条件（触发即回滚）

1. `EltdxCodeError` 或 `Traceback` 出现并持续增长；连续 5 分钟无 tick 且重连失败。
2. `restarts` > 0，或容器非预期退出；停止耗时接近/超过 25 s。
3. 落盘异常：`rt/*.dmb` 停止增长、读回行数倒退、DSB 往返差异 > 0。
4. 数据异常：出现全市场广播（订阅数 > 2）、重复风暴、价格/单位错位、累计量非单调。
5. 资源：卷或内存持续异常增长，影响 monitor 或其他项目。
6. 任何 F10 `verify` 失败或 raw/附件缺失。

回滚动作（命令级）：`docker compose -p wtpy -f compose.eltdx.yaml stop datakit` → 以 `WTPY_ELTDX_IMAGE=wtpy-base:eltdx-rc-20261201T0258` 启动（配置 `enabled:false`）→ 校验 `eltdx stays disabled`、`0 parsers started`、monitor healthy、存量 SQLite/DSB 可读。**不得**用 `wtpy:0.9.9.3`（挂载缺陷未修复）。

## 7. 结论

- 目标范围（2 只标的小范围灰度）**已上线并通过验收**：实时字段、原生落盘、读回、DSB 往返、F10、复权口径、Docker 运行契约与回滚路径均有实测证据。
- 当前**继续观察、不扩量**；本次未做生产全量切换。
- 既有问题（D1 端口松弛、porter 134/139、全仓收集错误、旧镜像挂载缺陷）**照实记录、未隐藏、未修复**。

## 8. 未来扩量/正式切换需另行批准并补充验证

1. 用户明确批准扩量范围（>2 只、上限与品种）与正式切换窗口。
2. 百只规模与 10 只以上规模的真实行情、磁盘 IO、CPU/内存基准。
3. 集合竞价、午休、盘后固定价格交易、完整交易日与跨日行为。
4. 旧镜像回滚通道修复（`/etc/wtpy` 挂载缺陷）或正式废止旧镜像并更新回滚手册。
5. 生产环境 D1 恢复 loopback 或前置鉴权；发布说明保留"仅 ryzen 内网"限定。
6. CI 固化 eltdx 显式目录集合，消除全仓收集错误对发布信号的影响。
7. 若引入 ARM64 或升级 eltdx：重跑 wheel 摘要、`constraints-eltdx.txt`、`ELTDX_VERSION_PIN/COMMIT_PIN` 与接口契约。

## 9. 证据索引

| 路径 | 内容 |
| --- | --- |
| `docs/validation/eltdx/release/T12-acceptance-report.md` / `T12-candidate-manifest.md` | 候选冻结与独立验收 |
| `docs/validation/eltdx/release/T13-canary-phase-a-report.md` / `T13-canary-phase-b-report.md` | 灰度部署/回滚演练/盘中验收 |
| `outputs/eltdx/canary/evidence/t13-phase-a-evidence.md` / `t13-phase-b-evidence.md` / `t13-standby-check.md` | ryzen 原文摘录 |
| `outputs/eltdx/release/logs/*.log` | 离线回归（含 D1 失败原文） |
| ryzen `/home/ubuntu/wtpy-canary/{20261201T0340,20261201T0940}` | 备份、完整运行日志、文件清单/哈希、rt-verify 报告 |
| ryzen `/tmp/wtpy-eltdx-rc-20261201T0258/logs/` | T12 ryzen 验收完整日志 |
