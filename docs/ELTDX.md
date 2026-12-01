# eltdx 行情接入：配置、启动、停止、备份与回滚

本文件是 eltdx 行情接入（T01–T05 交付）的运维入口，覆盖配置、启动、停止、备份、
回滚与故障排查。接口契约以 [docs/plans/eltdx-interface-contract.md](plans/eltdx-interface-contract.md)
为准，部署细节另见 [deploy/docker/ELTDX.md](../deploy/docker/ELTDX.md) 与
[deploy/docker/README.md](../deploy/docker/README.md)。

## 一、模块与数据

| 模块 | 职责 | 入口 |
| --- | --- | --- |
| `wtpy.apps.EltdxParser` | 实时行情扩展解析器（后台 worker、动态订阅、断线恢复） | `WtDtEngine.add_exetended_parser` |
| `wtpy.apps.EltdxHistory` | 历史 K 线回补进 WT DSB | `python -m wtpy.apps.EltdxHistory` |
| `wtpy.apps.eltdx_f10` | F10 / 公告 / 附件索引 / 复权事件的 SQLite 本地库（schema v2） | `python -m wtpy.apps.eltdx_f10.cli` |
| `wtpy.apps.EltdxDataLoader` | 复权两条通道：WT 乘法因子（`load_adj_factors`）与精确逐根复权（`load_final_his_bars`） | 见 6.2 |
| `wtpy.apps.EltdxConfig` | 配置校验、目录布局、SQLite schema/事务/单写入者/备份 | — |

`wtpy.apps` 已导出上述公开名字（`EltdxParser`、`EltdxHistoryImporter`、
`EltdxDataLoader`、`F10Store`、`EltdxStorage`、`backup_database` 等），导入它们
不联网、不写盘、不要求安装 eltdx。

### 数据布局

F10/SQLite 数据根（容器内 `/var/lib/wtpy/storage/eltdx`，位于既有 `market-data`
卷 `/var/lib/wtpy/storage` 之下，不新增卷）：

| 路径 | 内容 |
| --- | --- |
| `<root>/eltdx_f10.sqlite3` | F10 / 附件索引 / 复权事件（WAL；schema v2） |
| `<root>/raw/<dataset>/<SECURITY>/<sha256>.json` | 上游原始 JSON（内容寻址） |
| `<root>/attachments/<前2位>/<sha256>.<ext>` | 公告附件文件（内容寻址） |
| `<root>/backups/` | `backup` 子命令的默认输出目录 |
| `<root>/state/` | 采集状态 / 断点 |
| `<root>/.writer.lock` | 单写入者锁（第二个写入者快速失败 `eltdx.writer_busy`） |

库内表（`SCHEMA_VERSION = 2`）：`f10_profile` / `f10_financial` / `f10_dividend` /
`f10_theme` / `f10_announcement` / `f10_attachment` / `adj_factor_event`（复权事件
四元组，v2 新增）。v1 的 legacy `adj_factor`（单一因子）表保留但**已弃用**：`sync` 仍可
写入、`verify` 会告警，WT 通道不再读它。

历史 K 线 DSB 根（默认 `WTPY_ELTDX_HISTORY_ROOT` 或 `<cwd>/storage`）：

```
<history-root>/his/day/SSE/SSE.600000.dsb
<history-root>/his/min1|min5/<EXCHG>/<EXCHG>.<code>.dsb
<history-root>/state/history/<checkpoint>.json
```

历史 DSB 与 F10 库是**两个目录**：备份、迁移、回滚时不要只处理其中一个。

## 二、配置

### 2.1 配置文档 `eltdx.yaml`

生产文档随镜像只读挂载：`deploy/docker/config/datakit/eltdx.yaml` →
容器内 `/etc/wtpy/datakit/eltdx.yaml`，**默认 `enabled: false`**（基线镜像行为不变）。
示例见 `demos/datakit_eltdx/eltdx.yaml`。

| 键 | 默认 | 说明 |
| --- | --- | --- |
| `parser_id` | `eltdx` | 解析器 id，同时是引擎里的 parser id |
| `enabled` | `false` | 必须为 `true` 才会构造解析器；`from_config` 对 `false` 直接报错 |
| `codes` | `[]` | 显式订阅的代码，必须带市场（`SSE.600000` / `sh600000`），裸六位被拒绝 |
| `timeout` | `3.0` | 单次拉取超时（秒） |
| `pool_size` | `2` | 连接池大小；`required_pool_size()` 会按每连接 100 只校验 |
| `lot_size` / `sec_type` | `100.0` / `stock` | 手→股换算与品种 |
| `allow_bj` / `allow_convertible_bond` | `false` | 北交所、可转债属未验收范围 |
| `reconnect_backoff_initial` / `_max` / `reconnect_max_attempts` | `1.0` / `30.0` / `0` | 重连退避；`0` 表示不设上限 |
| `subscribe_debounce_ms` | `200` | 订阅重建去抖窗口 |
| `data_root` | `null` | 覆盖 `WTPY_ELTDX_DATA_ROOT`；容器内固定 `/var/lib/wtpy/storage/eltdx` |
| `extras` | `{}` | 未识别键原样保留（servers 等部署键） |

复权加载器还从 `extras` 读两个键：`adjust_mode`（`none/qfq/hfq`，默认 `none` 直通）与
`dsb_root`（历史 DSB 根，供 `load_final_his_bars` 定位），见 6.2。

实时解析器从 `extras` 读 `accept_engine_subscriptions`（默认 `false`，只订阅显式
`codes`；引擎广播一律忽略并计数），见 3.1。

### 2.2 环境变量

| 变量 | 作用 |
| --- | --- |
| `WTPY_ELTDX_CONFIG` | 配置文档路径，默认 `/etc/wtpy/datakit/eltdx.yaml` |
| `WTPY_ELTDX_ENABLED` | 三态开关：`1/true/yes/on` 强制启用（文档缺失即报错）、`0/false/no/off` 强制关闭（压过文档）、其它值报配置错误 |
| `WTPY_ELTDX_PARSER_ID` | 覆盖 `parser_id`（多实例时用） |
| `WTPY_ELTDX_DATA_ROOT` | F10/SQLite 数据根，默认取文档 `data_root` |
| `WTPY_ELTDX_HISTORY_ROOT` | 历史 DSB 根目录 |
| `WTPY_DATAKIT_CONFIG` / `WTPY_DATAKIT_LOG_CONFIG` | datakit 引擎与日志配置 |

启用的唯一入口是配置文档的 `enabled`（或 `WTPY_ELTDX_ENABLED`），**不要**在
compose 文件里再加第二处开关。

## 三、启动

```bash
# 0) 镜像：带 eltdx 的标签由 Dockerfile.eltdx 构建（镜像构建不在本文范围）
# 1) 打开启用开关（或用 WTPY_ELTDX_ENABLED=1 临时覆盖）
vi deploy/docker/config/datakit/eltdx.yaml     # enabled: true

# 2) 只跑 eltdx 这个 compose 文件；它与 compose.yaml 是二选一（project 名同为 wtpy，
#    复用 datakit-data / runtime-data / market-data 三个既有卷）
docker compose -f compose.eltdx.yaml up -d

# 3) 看启动器日志：应出现 parser 注册且无 eltdx.dependency 报错
docker compose -f compose.eltdx.yaml logs -f datakit
#   [datakit] eltdx parser 'eltdx' registered: codes=N pool_size=2 sec_type=stock
```

启动链路（`deploy/docker/run_datakit.py`）：

1. `WtDtEngine.initialize()` 加载 datakit 配置；
2. `attach_eltdx_parser(engine)`：读开关 → 读文档 → `load_parser_config` →
   `build_from_config(EltdxParser, config)` → `init(engine)` →
   `engine.add_exetended_parser(parser)`（拼写与原库一致）；
3. `engine.run(bAsync=True)`，主线程等 `SIGTERM`/`SIGINT`。

> `attach_eltdx_parser` 用的是 `load_parser_config` + `build_from_config`，与
> `EltdxParser.from_config` 等价（同一个校验、同一次 `build_from_config` 实例化，
> 契约第九节），额外拿到 `enabled` 与统计信息用于日志。两条路径的一致性由
> `tests/integration/eltdx_end_to_end/test_launcher_parser_e2e.py` 守着。

### 3.1 订阅语义：默认只订阅显式 codes

* `extras.accept_engine_subscriptions` 默认 **false**：引擎（`WtDtWrapper.on_parser_sub`）
  会广播 `stocks.json` 的全市场代码，这些广播一律安全忽略，只计入
  `ignored_codes()`/`ignored_total()`（诊断方法，不在冻结健康 schema 内），
  **不新增上游连接**；
* `codes` 为空且未开该开关时，目标集合为空——`connect()` 起来也不建上游连接，
  `active_subscription()` 返回 `None`；
* 需要由引擎驱动订阅的部署必须**显式 opt-in**：在 `eltdx.yaml` 的 `extras` 里写
  `accept_engine_subscriptions: true`（或构造参数 `accept_engine_subscriptions=True`），
  否则 `subscribe()` 不会新增目标；
* 该口径由 `tests/integration/eltdx_end_to_end/test_remediation_semantics_e2e.py` 钉桩。

健康与自检：

```bash
# 解析器健康（嵌入在进程内，容器里通过日志/监控采集）
python -c "from wtpy.apps import EltdxParser; print(EltdxParser.from_config('deploy/docker/config/datakit/eltdx.yaml').health())"

# F10 库自检（只读；raw/附件缺失会判失败）
docker compose -f compose.eltdx.yaml exec datakit \
  python -m wtpy.apps.eltdx_f10.cli verify --root /var/lib/wtpy/storage/eltdx
```

## 四、停止与退出释放

```bash
docker compose -f compose.eltdx.yaml stop      # 发 SIGTERM，容器按 stop_grace_period 收尾
docker compose -f compose.eltdx.yaml down      # 停止并移除容器（不动具名卷）
```

* `compose.eltdx.yaml` 设 `stop_grace_period: 25s`：启动器收到 SIGTERM 后置停止位，
  按 `disconnect()` → `release()` 顺序释放，每步墙钟上限 10 秒（合计须落在 25 秒内）。
* 两个方法都幂等：重复 `stop`/`down`、解析器未注册（`None`）都不会报错。
* 若释放超时，启动器打印 `eltdx did not shut down cleanly` 并 `os._exit(1)`，
  用退出码换停止时限——看到该日志说明解析器 worker 卡住，需要查上游连接。
* `down -v` 会删掉具名卷（含 F10 库、raw、附件与历史 DSB）；除非确认要清空数据，
  不要加 `-v`。

## 五、历史回补

```bash
# 日线，回补到既有 market-data 卷
docker compose -f compose.eltdx.yaml exec datakit python -m wtpy.apps.EltdxHistory \
  --codes SSE.600000,SZSE.000001 --start 2024-01-01 --end 2026-11-29 --period day \
  --root /var/lib/wtpy/storage --report /var/lib/wtpy/storage/history-report.json

# 断点续跑 / 干跑 / 限速
... --resume
... --dry-run
... --max-rps 5 --page-size 500 --batch-size 50
```

退出码与报告：成功 0；报告是 JSON（`eltdx.history.report.v1`），逐代码
`status` + `totals`（pages/fetched/added/updated/duplicates/pruned/missing/failed/stored）。
单个代码失败不中断整批；失败代码在报告 `codes[].status == "failed"`。
写入是「临时文件 → 读回校验 → `os.replace`」原子替换，失败不会留下半截 DSB。

## 六、F10 采集、备份与恢复

### 6.1 采集（sync）

```bash
# 离线导入（--input 可重复；省略 --input 时 sync 走真实采集）
docker compose -f compose.eltdx.yaml exec datakit python -m wtpy.apps.eltdx_f10.cli sync \
  --input /path/upstream_profile.json --input /path/adj_factor_event_records.json \
  --root /var/lib/wtpy/storage/eltdx --report /tmp/f10-sync.json

# 真实采集（需要 eltdx 与主站）：复权事件要带 --anchor-date / --start-date
docker compose -f compose.eltdx.yaml exec datakit python -m wtpy.apps.eltdx_f10.cli sync \
  --root /var/lib/wtpy/storage/eltdx --codes SSE.600000 \
  --anchor-date 2026-11-27 --start-date 2000-07-06
```

* 复权事件文档：`--input` 只接受 `{"schema":"eltdx.adj_factor_event.v1","records":[...]}`
  （或记录数组 + `--dataset adj_factor_event`）。上游 `responses[].items[]` 形状需先展平；
  每条记录必须同时带 `qfq_scale`/`qfq_offset`/`hfq_scale`/`hfq_offset`，缺 offset 直接判脏，
  不会当 0 处理；
* 幂等：重复导入只累加 `duplicate`，不会产生重复行；
* 单写入者：`sync` 持 `.writer.lock`，第二个写入者立即失败（`eltdx.writer_busy`）。
  **不得在实时 Parser 回调里调用 sync**；
* 退出码：`0` 成功、`2` 用法/配置错误、`3` 执行失败。

### 6.2 复权：WT 乘法通道 vs 精确通道

上游复权是**仿射**的：`价格 = round(raw * scale + offset, 2)`，每个除权事件同时给
前复权/后复权两套系数，共四个数。只取 scale 会丢掉现金分红/配股产生的 offset，所以
库里的 `adj_factor_event` 一行保存完整四元组，主键 `(security, event_date)`。

1. **WT 乘法因子通道** `EltdxDataLoader.load_adj_factors(stdCode, feeder)`
   * 只读 `adj_factor_event`，先用 `wt_multiplicative_series` 判定该证券是否
     **全部事件 `hfq_offset` 都为 0**（纯送转/拆股这类纯乘法情形）；
   * 判定通过：按 `dates` 升序回调 `feeder(stdCode, dates, factors)`；
   * 判定不通过（含现金分红等 offset）：抛 `eltdx.adj`，**不静默降级、不 scale-only**；
   * 没有事件行、没有库文件同样抛 `eltdx.adj`（`reason=no_events` /
     `legacy_single_factor` / `no_database`），绝不返回未复权数据冒充复权。
2. **精确逐根复权通道** `EltdxDataLoader.load_final_his_bars(stdCode, period, feeder)`
   * 读**未复权** DSB，按事件日期选行、逐根仿射，只改 OHLC（2 位小数），
     `vol/money/date/time` 不变，**不回写 DSB**；
   * `mode` 绑定配置（`extras.adjust_mode`，取值 `none/qfq/hfq`，默认 `none` 直通），
     `EltdxDataLoader.from_config(config)` 同时读取 `extras.dsb_root`；
   * 分钟线 DSB 的 `date` 固定为 `19900101` 基准，`mode != none` 时**必须显式失败**
     （`reason=missing_bar_date`），不能拿事件日期去对；
   * DSB 文件不存在返回 `False`（本地没有数据）；有数据但模式不支持则抛错。

**结论**：前复权（`qfq`）与含 offset 的精确复权必须走 `load_final_his_bars`；
`load_adj_factors` 只服务「全 `hfq_offset=0` 的乘法后复权」，把 offset 摊进单一 scale
的 scale-only 做法是错的，契约与测试都会拦下。

**v1 老库的失败口径**：只有 legacy `adj_factor` 单因子表的 v1 库没有 `adj_factor_event`，
`load_adj_factors` 必须报 `eltdx.adj` 且 `detail.reason=legacy_single_factor`
（`detail.schema="v1"`、`detail.legacy_rows` 给出遗留行数），**不能**把「缺表」当
`eltdx.storage` 抛出去；从上游重新采集四元组事件后自然恢复。

**复权锚点（`anchor_date`/`start_date`）**：锚点会改变前复权数值，必须可审计。优先级固定为
**显式参数（`--anchor-date`/`--start-date`，或 `ingest_adj_factor_events(anchor_date=…)`）
> 上游 `AdjustmentFactorResponse` 自带 > `null`**。采集映射层（`affine_factor_records`）
按该顺序解析；离线 `--input` 的记录自带 `anchor_*` 时视为「已解析值」优先保留（重复导入
幂等、不覆盖 provenance），显式参数只在该记录缺锚点时补位。每条事件的 raw JSON 始终带
`anchor_date`/`start_date`/`anchor_source`/`start_source`（`explicit`/`upstream`/`none`）
与 `anchor_rule`，缺值记 `null`、**绝不编造日期**；来源随 `content_hash` 入库，
改显式锚点会得到新的 `content_hash`（updated）而不是 duplicate。

### 6.3 备份：SQLite 与 raw/附件是两件事（重要边界）

`backup` 子命令是 **SQLite 在线备份**（契约第十三节第 5 条）：只复制库文件，
并且校验 `integrity_check` 与 `schema_version`。`raw/` 与 `attachments/` 是内容寻址
文件，**不随库文件走**。

```bash
# 1) 库文件在线备份（WAL 安全，可在运行中执行）
docker compose -f compose.eltdx.yaml exec datakit python -m wtpy.apps.eltdx_f10.cli backup \
  --root /var/lib/wtpy/storage/eltdx \
  --destination /var/lib/wtpy/storage/eltdx/backups/eltdx_f10-20261130.sqlite3

# 2) raw/ 与 attachments/ 一并打包（备份、迁移、回滚都要，否则 verify 会在
#    <dataset>.raw_json 上失败，附件文件也会缺）
docker compose -f compose.eltdx.yaml exec datakit sh -c '\
  cd /var/lib/wtpy/storage/eltdx && tar -czf backups/eltdx-root-20261130.tar.gz \
    eltdx_f10.sqlite3 raw attachments state'
```

**只恢复库文件会发生什么**（这是可执行的边界证据）：

1. `backup --restore <库备份> --force-restore --root <新根>` 成功；
2. `verify` 退出码 `3`，`verify.raw.missing > 0`，失败检查项是
   `<dataset>.raw_json`（库本身 `tables_present` / `schema_version` 都是通过的）；
3. 明确知道 raw 不搬迁时可加 `--no-raw-check` 临时放行；
4. 把 `raw/`（和存在时的 `attachments/`）复制到新根后再 `verify`，退出码回到 `0`。

该行为由 `tests/integration/eltdx_end_to_end/test_f10_backup_boundary_e2e.py`
端到端固定，改动 `backup` 语义会让它变红。

### 6.4 恢复

```bash
# 先停写入（停 datakit），再恢复库文件
docker compose -f compose.eltdx.yaml exec datakit python -m wtpy.apps.eltdx_f10.cli backup \
  --restore /var/lib/wtpy/storage/eltdx/backups/eltdx_f10-20261130.sqlite3 \
  --force-restore --root /var/lib/wtpy/storage/eltdx

# 再解包 raw/附件（同一份 tar 里）
docker compose -f compose.eltdx.yaml exec datakit sh -c '\
  cd /var/lib/wtpy/storage/eltdx && tar -xzf backups/eltdx-root-20261130.tar.gz'

# 校验：库、raw、附件三者一致
docker compose -f compose.eltdx.yaml exec datakit python -m wtpy.apps.eltdx_f10.cli verify \
  --root /var/lib/wtpy/storage/eltdx --require-attachment-files
```

`verify` 只读（`mode=ro` + `query_only`），不建表不写行，可以在运行中执行。

## 七、回滚

目标：回到「不含 eltdx、行为与基线一致」的状态，且不丢数据。

```bash
# 1) 关闭功能（首选，不换镜像）：文档改 enabled: false，或临时用环境变量压过文档
#    WTPY_ELTDX_ENABLED=0
vi deploy/docker/config/datakit/eltdx.yaml
docker compose -f compose.eltdx.yaml up -d --force-recreate
# 日志应为：[datakit] eltdx disabled by WTPY_ELTDX_ENABLED=0 ... 或
#           eltdx stays disabled: ... sets enabled=false (no TdxClient is created)

# 2) 回到基线 compose（两个文件二选一，不要同时 up）
docker compose -f compose.eltdx.yaml down
docker compose -f compose.yaml up -d
```

* 数据卷（`market-data` 等）保留：回滚只换镜像/配置，不删 `/var/lib/wtpy/storage/eltdx`；
* 若库文件损坏或需要回退到备份点：按 6.4 用「库备份 + raw/附件 tar」一起恢复；
* 数据库 `schema_version` 高于当前代码版本时，写入会被拒绝（`eltdx.storage`），
  严禁静默降级：要么升级代码，要么恢复到旧备份；
* `sync` 是纯增量写，回滚前先停 `datakit` 或至少确保没有 `sync` 在跑，避免与恢复交错。

## 八、故障排查

| 现象 | 原因 | 处理 |
| --- | --- | --- |
| 启动即失败 `[eltdx.dependency]` | 镜像没装 eltdx（基线镜像本就不装） | 用 `Dockerfile.eltdx` 构建的标签，或 `pip install eltdx==3.3.7` |
| `WTPY_ELTDX_ENABLED` 报 `ValueError` | 开关值不在 `1/true/yes/on/0/false/no/off` | 改成合法值，或删掉变量让文档决定 |
| `[eltdx.config]`：文档不存在 | `WTPY_ELTDX_ENABLED=1` 但挂载缺文档 | 检查 `/etc/wtpy/datakit/eltdx.yaml` 的 bind mount |
| `eltdx.writer_busy` | 另一个进程持写锁 | 等其结束；不要加长锁等待来掩盖（默认快速失败） |
| `eltdx.adj` + `legacy_single_factor` | v1 老库只有单因子表 | 从上游重采 v2 四元组事件（见 6.2） |
| 引擎广播的代码没被订阅 | `extras.accept_engine_subscriptions` 未开启（默认 false） | 显式 opt-in，或把代码写进 `codes` |
| `verify` 退出码 3 且 `raw.missing > 0` | 备份/迁移只搬了库文件 | 按 6.3/6.4 补 `raw/`、`attachments/` |
| 停止时 `did not shut down cleanly` | worker 卡在上游连接 | 查网络/主站；容器会被强杀，重启后自动重连 |
| 无 tick | `codes` 为空且引擎没回调订阅；或代码裸六位被拒 | 配 `codes`（带市场）或确认引擎 `subscribe` 回调 |

## 九、集成测试（T06）

全部离线 mock，不访问主站、不构建镜像。一条命令跑完 eltdx 全部目录：

```bash
.venv/Scripts/python.exe -m pytest \
  tests/integration/eltdx_parser tests/integration/eltdx_history tests/integration/eltdx_f10 \
  tests/integration/eltdx_end_to_end tests/unit/eltdx_common tests/docker_runtime -q \
  --deselect tests/docker_runtime/test_compose_contract.py::test_ports_are_published_on_loopback_only
```

本次验收记录（2026-11-30，CPython 3.14.6 / pytest 9.2.0）：
**669 passed, 6 skipped, 1 deselected**；不加 `--deselect` 时只多一条既有失败
`test_ports_are_published_on_loopback_only`（见下）。

`tests/integration/eltdx_end_to_end` 覆盖：

| 文件 | 覆盖 |
| --- | --- |
| `test_launcher_parser_e2e.py` | 启动器 → 真实配置/解析器 → mock 客户端 → 引擎 push（`byref(WTSTickStruct*)` 指针契约，按值传会踩栈）；`init`/`add_exetended_parser`；`release` 幂等与墙钟上限 |
| `test_history_dsb_e2e.py` | 真实 importer → 真实 DSB 路径 → 幂等重跑；失败不留临时文件 |
| `test_f10_backup_boundary_e2e.py` | sync/verify/backup/restore；**只恢复库文件必失败在 raw_json**；单写入者快速失败 |
| `test_f10_loader_e2e.py` | 乘法通道只喂「全 `hfq_offset=0`」的序列、含 offset 抛 `eltdx.adj`（拒绝 scale-only）；精确通道 `none` 直通以 `POINTER(WTSBarStruct)` 喂出、缺 DSB 返回 False、分钟线非 none 必须失败 |
| `test_docs_and_config_contract.py` | 容器内路径 `/var/lib/wtpy/storage/eltdx`、compose 卷与 `stop_grace_period`、本文档与 demo 配置的一致性 |

> 已知既有失败：`tests/docker_runtime/test_compose_contract.py::test_ports_are_published_on_loopback_only`
> 因用户侧 `compose.yaml` 的端口改动而失败，不属于本需求，未修改。
>
> 另有两个**既有**的全仓库收集阻塞（同样不在本需求范围，未修改）：
> `tests/abi/test_ctypes_layout.py` 与 `tests/integration/abi/test_ctypes_layout.py` 同名模块，
> `tests/analytics/conftest.py` 在非顶层 conftest 里定义 `pytest_plugins`；
> 因此 `pytest tests` 仍会在收集阶段中断，eltdx 验收按上面的目录集合执行。

## 十、未验证项

* `Dockerfile.eltdx` 的真实构建与镜像内导入（T08）；
* 真实主站连通性、交易日盘中 tick 时延与断线重连实测（T09）；
* 高并发只读、WAL 增长、备份耗时与 25 秒停止目标下的长跑表现（T10）。
