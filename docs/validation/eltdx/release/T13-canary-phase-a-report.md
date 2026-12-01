# T13 阶段 A 报告：灰度部署、数据演练与回滚演练（eltdx）

- 执行 owner：`eltdx-release`，共享任务 task-13（rev3 in_progress，**未 complete**）。
- 授权：用户明确批准“内网灰度（推荐）”；仅限 ryzen 内网与本 datakit/CTA 直接相关的运行环境。
- 候选（不得替换）：`wtpy-eltdx:eltdx-rc-20261201T0258` = `sha256:e1cdbfa6902e…`；基线回滚 `wtpy-base:eltdx-rc-20261201T0258` = `sha256:84b38e09…`；manifest 见 `T12-candidate-manifest.md`。
- 执行时点：2026-12-01 03:35–03:44 +08:00（**盘前**，阶段 B 需盘中）。
- 当前状态：候选以 2 只代码（`SSE.600000`、`SZSE.000001`）小灰度**保持运行**，等待盘中实时 writer 复验；未扩量、未完成 task-13、未做公网/生产全量切换。

## 1. 只读盘点（变更前）

| 项 | 事实 |
| --- | --- |
| 生产 compose 项目 | `wtpy`，`/home/ubuntu/wtpy/compose.yaml`，git HEAD `45afe76c…` |
| 运行服务 | 仅 `wtpy-monitor-1`（`wtpy:0.9.9.3`，healthy，0.0.0.0:8099） |
| CTA / datakit | **均未创建、未运行**（compose.yaml 中两者在 `profiles: ["trading"]`；无容器可停，已记录） |
| 命名卷 | 仅 `wtpy_monitor-data` / `wtpy_monitor-deploy`；不存在 datakit-data / market-data / runtime-data |
| 镜像 | 生产 `wtpy:0.9.9.3`=`8775ac57…`；候选与基线 rc 镜像均在本地；另有 T08 历史 QA 镜像 4 组 |
| 无关项目 | 1Panel 各服务、`ham-operation-verification` 等未触碰 |

## 2. 备份与恢复性验证

- 目录：`/home/ubuntu/wtpy-canary/20261201T0340/`（`backup/`、`logs/`、`evidence/`）。
- `prod-config-20261201T0340.tar.gz`（2,184 B）含 `compose.yaml`、`compose.yaml.bak-20261130`、`.env`、`deploy/docker/config/datakit/{dtcfg,logcfgdt,mdparsers,statemonitor}.yaml`；SHA-256 `9f62205213029b8232eeb3185a280b6be332fefbe1041423e8cb88f857ed2b0a`。
- 可恢复性：`tar -tzf` 列表完整、解包到临时目录后与现场 config 目录 `diff -r` 干净（`CONFIG_BACK_TO_PRODUCTION_CLEAN`）。
- 另存：变更前容器/镜像/卷清单、卷 inspect、旧镜像 `wtpy:0.9.9.3` id、候选镜像 id；`eltdx.yaml.disabled-before-enable`。
- 停机窗口：CTA/datakit 本未运行，**实际业务停机为 0**；部署窗口 03:36:48–03:37:05（约 17 s）。

## 3. 阶段 A 执行结果

### A2 候选默认关闭启动（既有正式卷）

- 将冻结候选中的 `compose.eltdx.yaml`、`deploy/docker/config/datakit/{dtcfg.eltdx.yaml,eltdx.yaml}` 部署到 `/home/ubuntu/wtpy`（md5 与 manifest 一致）；首次启动创建 `wtpy_datakit-data`、`wtpy_runtime-data`、`wtpy_market-data` 三个正式卷。
- `up_rc=0`；`image=wtpy-eltdx:eltdx-rc-20261201T0258 user=10001:10001 ports={}`；日志 `eltdx stays disabled: ... enabled=false (no TdxClient is created)`、`0 parsers started`。
- 容器内 `id` = 10001；`docker port` 无输出（无入站端口）；`verify_runtime` `status=ok`；monitor 容器与 8099 探活不受影响。
- 注：`/var/lib/wtpy/storage/eltdx` 在首次写入前不存在（F10 根由 `EltdxStorage` 首次使用时创建），根卷写入已单独验证（`ROOT_WRITE_OK`）。

### A3 仅启用 2 只（accept_engine_subscriptions 保持 false）

- 配置：`enabled: true`、`codes: ["SSE.600000", "SZSE.000001"]`、未设置 `extras.accept_engine_subscriptions`（默认 false）。
- `recreate_rc=0`；日志 `eltdx 忽略引擎广播订阅（首个代码 'SZSE.SZB20013'）`、`[datakit] eltdx parser 'eltdx' registered: codes=2 pool_size=2 sec_type=stock`、`1 parsers started`；`EltdxCodeError` 计数 0；`state=running exit=0 restarts=0`；无入站端口。
- 连接：容器 `/proc/net/tcp` 有 **2 条 ESTABLISHED 到 124.71.187.72:7709**（uid 10001，对应 pool_size=2）。

### A4 真实数据演练（2 只，小窗口）

| 项 | 结果 |
| --- | --- |
| 历史 day 导入 | `--codes SSE.600000,SZSE.000001 --start 2026-11-24 --end 2026-11-28 --period day` → `eltdx-history: period=day codes=2 fetched=8 added=8 updated=0 duplicates=0 missing=0 failed=0`，rc=0；报告 `eltdx.history.report.v1`，两代码 `ok` |
| F10 真实采集 | `sync --codes SSE.600000 --anchor-date 2026-11-27 --start-date 2000-07-06` → rc=0，`added=466 duplicate=0 failed=0`；数据集 `profile/financial/theme/announcement/dividend/adj_factor_event`（复权事件 27 行，写入 `adj_factor_event` 而非 v1 `adj_factor`） |
| F10 verify | rc=0；`integrity_check ok`、`schema_version expected=2 found=2`、`raw checked=439 missing=0 mismatched=0`、`legacy_rows=0`、`adj_factor_event.values ok`；`loader.available=false reason=offset_not_representable`（600000 含非零 offset，属正确语义，须走 `load_final_his_bars`） |
| 在线备份 | sqlite 1,712,128 B SHA-256 `061331adb785ecc57105087ef9c16f325ee1eb45814567dac1f803db55180eaf`；`raw+attachments+state` tar 326,117 B SHA-256 `524330d2b2ae4dfef65cd5b65ffa223abc714fb0dc9b667534d422c671e9e725` |
| 恢复演练（边界） | 只恢复库到新根：restore rc=0 → verify **rc=3**，`raw.missing=439`（文档化的库/raw 分离边界）；解包 raw 后 verify **rc=0** |

说明：以上为盘前真实主站采集与读回，**不能替代盘中 tick→writer→rt/DMB/DSB 的实时验收**。

### A5 回滚演练（两次，含 1 个新发现）

1. **最老生产镜像 `wtpy:0.9.9.3` + 生产 compose.yaml（profile trading）→ 启动失败**（rc=1）：
   `runc create failed: ... error mounting "/home/ubuntu/wtpy/demos/common" to rootfs at "/etc/wtpy/common": create mountpoint ... read-only file system`。
   根因（已实测）：`wtpy:0.9.9.3` 镜像内**没有 `/etc/wtpy` 目录**，而生产 compose 挂载 `./deploy/docker/config:/etc/wtpy:ro` 后无法在只读父目录下创建 `common` 挂载点。该问题**与 eltdx 无关、属既有部署缺陷**（旧镜像 + 现 compose 组合从未真正启动过 datakit）。
   → 结论：**不能用 `wtpy:0.9.9.3` 做 datakit 回滚目标**；回滚目标固定为 T12 冻结的基线镜像。
2. **批准基线 `wtpy-base:eltdx-rc-20261201T0258` + `enabled: false` → 通过**：
   `baseline_up_rc=0`、`image=wtpy-base:… state=running ports={}`、`eltdx_module_present False`、`eltdx stays disabled`、`0 parsers started`、停止 505 ms、`baseline_exit=134`；随后恢复生产 config 后与现场 `diff` 干净。
3. 回滚后重新部署**同一候选**并恢复 2 只小灰度：`redeploy_rc=0`、`1 parsers started`、`restarts=0`。

## 4. 当前运行态（留给盘中）

| 项 | 值 |
| --- | --- |
| 容器 | `wtpy-datakit-1`，image `wtpy-eltdx:eltdx-rc-20261201T0258`，running，`restarts=0`，`ports={}`，容器 id `60ca0b0f5309…` |
| 配置 | `enabled: true`、`codes: ["SSE.600000","SZSE.000001"]`、accept_engine_subscriptions 未开 |
| 连接 | 2×7709 ESTABLISHED |
| 数据 | `/var/lib/wtpy/storage` 下：`his/`（历史 day）、`eltdx/`（F10 库/raw/attachments/backups）、`state/`、`history-report.json` |
| monitor | `wtpy-monitor-1` healthy，8099 正常，未改动 |

## 5. 阶段 B（待盘中，未执行）

必须在真实成交时段完成并全部通过后，才允许结束灰度：

1. `rt/ticks|min1|min5` 在 2 只代码上实际落盘（本轮盘前未落盘，T12 已确认是引擎交易时段时序限制）；
2. 读回与字段对照：价格/量额/五档/成交时间/累计量一致，`.dsb` 往返 0 差异；
3. `EltdxCodeError=0`、`restarts=0`、订阅目标仍为 2 只（不得出现全市场广播）；
4. 任一失败 → 立即回退基线镜像（`enabled:false` 或 `wtpy-base:eltdx-rc-20261201T0258`），保留日志与数据。

## 6. 限制与风险

1. 回滚到 `wtpy:0.9.9.3` 老镜像是**既有不可用**路径（见 §3-A5-1），需另行修复旧镜像/compose 挂载后才能作为回滚目标；当前以 T12 基线镜像为准。
2. 阶段 A 全部为盘前数据与连接验证，实时 writer 未验证（阶段 B）。
3. 小灰度仅 2 只，未触及 10 只上限与百只规模；集合竞价/午休/收盘后行为未在本次覆盖。
4. Monitor 的 D1 端口松弛仍仅适用 ryzen 内网（T12 结论不变）。

## 7. 证据位置

- ryzen：`/home/ubuntu/wtpy-canary/20261201T0340/{backup,logs,evidence}`（`A1-backup.log`、`A2-deploy.log`、`A3-enable.log`、`A4-data.log`、`A5-rollback.log`、`A5b-rollback-baseline-image.log`、`A5c-baseline-disabled-rollback.log`、`evidence/phase-a-summary.md`）。
- Windows：`outputs/eltdx/canary/evidence/t13-phase-a-evidence.md`（上述摘要摘录）。
- 阶段 B（盘中实时 writer/DMB/DSB 验收）结果见 `T13-canary-phase-b-report.md`：**通过**（195 行/只、字段齐全、DSB 往返 0 差异、与公网价 0 差、异常与重启 0）。
