# eltdx 接入接口契约（T01 冻结）

| 项目 | 内容 |
| --- | --- |
| 文档状态 | 已冻结（T01 交付物，出口门 G1 依据） |
| 冻结日期 | 2026-11-30 |
| Owner | eltdx-common（T01） |
| 上游基线 | electkismet/eltdx v3.3.7，commit b6ed3ea30f4d4cb48535672f72102bae10429931 |
| 仓库基线 | wtpy 0.9.9.3，HEAD edd559160d09f40f3405e4c1818688b03a7da2f5 |
| 代码位置 | wtpy/apps/EltdxCommon.py、wtpy/apps/EltdxConfig.py |
| 夹具位置 | tests/fixtures/eltdx/（manifest.json 固定 SHA-256） |
| 单元测试 | tests/unit/eltdx_common/ |

> 本契约只冻结**公共层**：版本、代码、单位、时间、五档、uProcFlag、Parser 构造入口、
> 配置文件、SQLite、CLI、错误码与健康指标。实时生命周期、历史回补、F10 采集和
> Docker 启动细节由 T02–T05 在其写范围内实现，但不得另行定义本契约已冻结的规则。

## 一、版本锁定与安装契约

| 项 | 冻结值 | 校验入口 |
| --- | --- | --- |
| Python 包版本 | eltdx==3.3.7 | ELTDX_VERSION_PIN / ELTDX_REQUIREMENT |
| 上游提交 | b6ed3ea30f4d4cb48535672f72102bae10429931 | ELTDX_COMMIT_PIN |
| 安装方式 | `pip install --only-binary=:all: eltdx==3.3.7` | 部署与 T08 验收 |
| 使用组件 | 仅基础包，进程内 Python API | 禁止启用 eltdx[http]、MCP、网关 |
| 版本校验 | require_eltdx() 比对 __version__ | 不匹配抛 EltdxDependencyError |

规则：

1. 不允许无约束自动升级；升级必须单独评审并同步修改本契约、夹具与 manifest。
2. 依赖缺失/版本不符时，适配器必须显式失败并给出可执行提示，禁止静默降级。
3. 公共层模块导入**不得** import eltdx；只有需要真实连接时才延迟导入并校验版本。

## 二、模块边界

| 模块 | 职责 | 依赖 |
| --- | --- | --- |
| wtpy/apps/EltdxCommon.py | 映射、单位、时间、五档、指纹、JSON/hash、健康指标、错误码、版本校验 | 仅标准库 |
| wtpy/apps/EltdxConfig.py | 配置读取校验、数据目录布局、SQLite schema/事务/单写入者/备份、CLI 常量 | 标准库 + PyYAML |

两个模块导入时不联网、不写盘、不要求 eltdx 已安装。

## 三、市场与代码契约

归一化函数：normalize_market、normalize_code、split_full_code、to_wt_exchange、
to_eltdx_full_code、to_wt_full_code。

| eltdx 写法 | WT 写法 | 状态 |
| --- | --- | --- |
| sh / SH / SSE | SSE | 开放 |
| sz / SZ / SZSE | SZSE | 开放 |
| bj / BJ / BSE | BSE | **默认关闭**，必须 allow_bj=True，且属未验收范围 |

规则：

1. 代码必须是**六位数字字符串**；数字类型会被转成字符串后再校验。
2. 上游 full_code 为 `exchange+code`（如 sh600000），WT 为 `EXCHG.code`（如 SSE.600000）；
   两种写法都由 split_full_code 解析，也接受 `600000.SH` 这种代码在前的写法。
3. **裸六位代码直接拒绝**（EltdxCodeError, code=eltdx.code），不得推断市场。
4. 同时给出 full_code 与 exchange/code 且互相矛盾时，必须拒绝整条记录。
5. 不得把北交所、指数、可转债等未验收品种静默映射到沪深市场。

## 四、数量单位契约

上游 QuoteRefreshRecord 的 total_hand、current_hand 与 QuoteLevel.volume 单位是**手**；
amount 单位为**元**。WT 侧使用实际数量单位。

| sec_type | lot_size | 状态 |
| --- | ---: | --- |
| stock | 100 | 开放 |
| etf | 100 | 开放 |
| convertible_bond | 10 | 默认关闭，必须 allow_convertible_bond=True |

换算规则（只乘一次，不得重复乘除）：

    total_volume = total_hand   * lot_size
    volume       = current_hand * lot_size
    bid_qty_n    = buy_levels[n].volume  * lot_size
    ask_qty_n    = sell_levels[n].volume * lot_size
    total_turnover = amount（元，不换算）

解析优先级（resolve_instrument_lot_size）：

1. 显式 lot_size；
2. lot_size_overrides 中 full_code 键（SSE.600000 / sh600000 / 600000 均可命中）；
3. lot_size_overrides["*"]；
4. LOT_SIZE_RULES[sec_type]。

无法确定时抛 EltdxUnitError，**不默认乘 100**。禁止按代码段猜品种。

## 五、时间与日期契约

| 目标字段 | 来源与规则 |
| --- | --- |
| action_time | update_time_raw（批量快照为 time_raw）HHMMSS 转 HHMMSSmmm，毫秒固定 000 |
| action_date | 调用方提供的会话交易日（握手/会话日历），不取本机时间 |
| trading_date | 同 action_date（首期仅沪深 A 股/ETF 白盘） |
| reserve | 0 |

规则：

1. 时间接受整数 93001、"93001"、"09:30:01"；字符串必须是 5–6 位数字。
2. 非法时间（越界、负值、非数字、小数）抛 EltdxTimeError。
3. 白盘窗口 [09:00:00, 16:00:00]；窗外默认拒绝（EltdxTimeError），
   确需宽松处理必须显式 allow_off_session=True 并记录异常。
4. 交易日必须是 YYYYMMDD 且真实存在；跨日重置、重连基线由 T02 负责。
5. 不得用本机收到时间冒充行情时间；本机时间只能用于延迟/健康指标。
6. 毫秒不得编造：上游只到秒，一律补 000。

## 六、五档与 uProcFlag 契约

| 项 | 冻结值 |
| --- | --- |
| 上游档位数 | SOURCE_LEVEL_SLOTS = 5 |
| WT 档位槽位 | WRITE_LEVEL_SLOTS = 10（ABI 固定，不得修改） |
| 缺档填充 | 0.0（禁止 NaN） |
| 超出 5 档 | 拒绝整条记录（EltdxRecordError） |
| uProcFlag | DEFAULT_PROC_FLAG = 1（完整快照，由底层切片） |

调用方固定使用 `push_quote_from_extended_parser(parser_id, tick_ptr, DEFAULT_PROC_FLAG)`。
禁止使用 0（切片行情）或 2（累加）。

## 七、WTSTickStruct 字段映射（ABI 只读）

TICK_FIELDS 与 wtpy.WtCoreDefs.WTSTickStruct._fields_ **逐项一致**，由单元测试守护。

| WTSTickStruct 字段 | eltdx / 规则 |
| --- | --- |
| exchg | to_wt_exchange(exchange)，sh→SSE、sz→SZSE |
| code | 六位 code（不用带前缀 full_code） |
| price | last_price |
| open / high / low | open_price / high_price / low_price |
| pre_close | last_close_price；批量快照回退 pre_close_price |
| total_volume | total_hand × lot_size |
| volume | current_hand × lot_size |
| total_turnover | amount（元） |
| turn_over | 0.0（无可靠逐笔金额，不伪造） |
| settle_price / pre_settle / open_interest / diff_interest / pre_interest | 0.0（股票快照无此语义） |
| upper_limit / lower_limit | 0.0（上游基础推送未提供，**不得按涨跌幅猜**） |
| action_date / trading_date | 会话交易日 YYYYMMDD |
| action_time | HHMMSS000 |
| reserve | 0 |
| bid_price_0..4 / ask_price_0..4 | buy_levels/sell_levels[n].price |
| bid_qty_0..4 / ask_qty_0..4 | buy_levels/sell_levels[n].volume × lot_size |
| *_5..*_9 | 0.0 |
| 数值校验 | 价格/数量非负、有限；amount/current_hand 缺失即拒绝 |

数值非法、字段缺失、市场未开放、代码矛盾时，整条记录拒绝并计入
ticks_dropped_invalid / record_errors，禁止把半有效记录推到底层。

公共函数：quote_to_tick_fields(record, *, session_date, lot_size=None,
lot_size_overrides=None, sec_type="stock", allow_bj=False, allow_convertible_bond=False)
返回键集合等于 TICK_FIELDS 的 dict，T02 直接赋给 WTSTickStruct。

### 7.1 WTSBarStruct 映射（历史 K 线）

BAR_FIELDS 与 wtpy.WtCoreDefs.WTSBarStruct._fields_ 逐项一致；公共函数
bar_to_wt_fields(period, bar, *, lot_size=100.0) 返回同名字段 dict。

| 目标字段 | 规则 |
| --- | --- |
| date | 分钟线固定 19900101（MINUTE_BAR_BASE_DATE）；日线为 trade_date |
| time | 分钟线 bar_time//100（bar_time 秒位必须为 0，禁止四舍五入或加一分钟）；日线 0 |
| open/high/low/close | 同名上游字段，必须非负有限 |
| money | amount（元） |
| vol | volume_hand × lot_size |
| settle/hold/diff/reserve | 0 |

周期映射只有一份定义：BAR_PERIOD_MAP = {"1m": "m1", "5m": "m5", "day": "d"}，
EltdxConfig.HISTORY_PERIOD_MAP 直接引用它，禁止各自维护。

## 八、去重指纹契约

FINGERPRINT_FIELDS = (full_code, action_date, update_time_raw, active, last_price, total_hand, amount)。

1. quote_fingerprint(record, session_date=...) 返回 SHA-256（64 位小写十六进制）。
2. 完全相同的内容 → 相同指纹（可丢弃，计 ticks_dropped_duplicate）。
3. 同一秒内价格/累计量额/active 变化 → 不同指纹（必须推送）。
4. 不得只按秒去重；不得把本机时间或毫秒纳入指纹。
5. 跨交易日指纹必须不同（action_date 参与计算）。

## 九、Parser 跨模块 API 契约

T02 必须实现：

    class EltdxParser(BaseExtParser):
        def __init__(self, id, *, codes=None, timeout=3.0, pool_size=2,
                     lot_size=100.0, sec_type="stock", allow_bj=False,
                     allow_convertible_bond=False, config=None): ...
        @classmethod
        def from_config(cls, path, parser_id="eltdx"): ...

from_config 语义（冻结）：

1. 读取 path 指向的 YAML；文件不存在/语法错误/找不到 parser_id → EltdxConfigError。
2. 解析结果必须是 EltdxParserConfig；实例化必须经 build_from_config()，
   即 parser_cls(config.parser_id, **config.parser_kwargs())。
3. enabled=false 时 from_config 必须失败（不得创建连接），由启动器决定是否启用。
4. 返回对象的 id() 必须等于 config.parser_id，且可传给 WtDtEngine.add_exetended_parser。
5. 不得修改 WtDtEngine/WtDtWrapper/BaseExtParser 的任何接口。

生命周期契约（T02 实现，公共层不改）：

| 方法 | 要求 |
| --- | --- |
| init(engine) | 调用 super().init(engine)，不得阻塞联网 |
| connect() | 幂等启动后台 worker，不在原生回调线程 run() |
| subscribe/unsubscribe | 仅加锁更新目标集合，去抖后重建订阅 |
| disconnect()/release() | 幂等、有超时、满足容器 25 秒内停止 |
| push | 固定 uProcFlag=1，单条记录一次 push |

## 十、配置文件契约

支持三种文档形态（其余一律报错，不做猜测）：

1. 顶层以 parser_id 为键：{eltdx: {codes: [...]}}
2. 顶层即 parser 块（含 id/name/parser_id 或已知键）
3. 顶层含 mdparsers/parsers 列表，按 id/name 精确匹配 parser_id（重复即报错）

冻结键（EltdxParserConfig）：

| 键 | 默认 | 说明 |
| --- | --- | --- |
| parser_id | eltdx | 必须与请求的 parser_id 一致 |
| enabled | true（可被文档级 enabled 覆盖） | false 时不得实例化 |
| codes | [] | 显式启动代码；只接受带市场写法，去重后转 WT 全码 |
| timeout | 3.0 | > 0 |
| pool_size | 2 | >= 1；上游要求每连接 100 只，required_pool_size() 给最小连接数 |
| lot_size | 100.0 | > 0，仅开放品种 |
| sec_type | stock | stock/etf/convertible_bond |
| allow_bj | false | 北交所开关 |
| allow_convertible_bond | false | 可转债开关 |
| reconnect_backoff_initial | 1.0 | >= 0 |
| reconnect_backoff_max | 30.0 | >= initial |
| reconnect_max_attempts | 0 | 0 表示不设上限 |
| subscribe_debounce_ms | 200 | >= 0 |
| data_root | null | 覆盖 ELTDX_DATA_ROOT_ENV |
| extras | {} | 未识别键原样保留（servers 等部署键） |

环境变量：WTPY_ELTDX_DATA_ROOT（数据根目录）、WTPY_ELTDX_CONFIG（默认
/etc/wtpy/datakit/eltdx.yaml）。所有配置默认关闭 eltdx：未显式启用不得创建 TdxClient。

## 十一、健康指标契约

HEALTH_SCHEMA = eltdx.health.v1；HealthMetrics 线程安全。

计数器（HEALTH_COUNTERS，只增）：ticks_received、ticks_pushed、
ticks_dropped_duplicate、ticks_dropped_invalid、push_gaps、snapshots_resynced、
reconnects、callback_errors、record_errors、subscribe_rebuilds。

度量（HEALTH_GAUGES，覆盖写）：worker_running、last_tick_wall_ts、last_push_wall_ts、
last_quote_action_date、last_quote_action_time、subscribed_codes、connections、dedupe_entries。

状态判定（status()）：

| 状态 | 条件 |
| --- | --- |
| failed | enabled=false 或 worker_running<=0 |
| stale | 无有效 tick，或距最后 tick > HEALTH_STALE_AFTER_SEC(60s) |
| degraded | 有 tick 但 reconnects/push_gaps/ticks_dropped_invalid/callback_errors/record_errors > 0 |
| ok | 运行中、tick 新鲜、无上述异常 |

health() 输出 {"schema","status","counters","gauges"}；容器 running 不等于行情正常，
就绪门禁必须读取 last_tick_wall_ts 与 status。

## 十二、错误码契约

| code | 异常 | 场景 |
| --- | --- | --- |
| eltdx.error | EltdxError | 基类 |
| eltdx.config | EltdxConfigError | 配置缺失/非法/未启用/CLI 用法 |
| eltdx.dependency | EltdxDependencyError | 未安装或版本不符 |
| eltdx.market | EltdxMarketError | 未知/未开放市场 |
| eltdx.code | EltdxCodeError | 非法代码、跨市场矛盾 |
| eltdx.unit | EltdxUnitError | 无法确定数量单位、未开放品种 |
| eltdx.time | EltdxTimeError | 时间/日期非法或不在白盘 |
| eltdx.record | EltdxRecordError | 字段缺失、数值非法、档位越界 |
| eltdx.storage | (config/storage) | schema/备份/恢复失败 |
| eltdx.writer_busy | EltdxWriterBusyError | 单写入者锁被占用 |
| eltdx.adj | EltdxAdjustmentError | 复权系数无法安全表示/应用（offset 不可表达、缺字段、事件重复等） |

异常必须带 code 与 detail；日志与指标按 code 分类，不允许只打字符串。

## 十三、SQLite 存储契约

目录布局（EltdxStorage.from_root / resolve_data_root）：

| 项 | 值 |
| --- | --- |
| root | 显式参数 > WTPY_ELTDX_DATA_ROOT > <cwd>/eltdx_data；必须绝对路径 |
| db_path | <root>/eltdx_f10.sqlite3 |
| raw_dir | <root>/raw/<dataset>/<SECURITY>/<sha256>.json |
| attachments_dir | <root>/attachments/<前2位>/<sha256>.<ext>（由 T04 落盘） |
| backups_dir | <root>/backups/ |
| state_dir | <root>/state/ |
| lock_path | <root>/.writer.lock |

禁止：复用监控 data.db；多进程同时写；把 F10 塞进 DSB；新增数据库服务。

Schema 版本 SCHEMA_VERSION = 2（v2 新增 adj_factor_event，见 13.1），schema_meta 写入
schema_version / schema / eltdx_requirement / eltdx_commit / adj_factor_legacy(_rows)。表（冻结）：

| 表 | 业务主键 / 唯一约束 | 关键列 |
| --- | --- | --- |
| schema_meta | key | value |
| ingestion_state | (dataset, security) | last_attempt_ts、last_success_ts、cursor、source_version、error_code、updated_ts |
| f10_profile | security | market、code、name、payload_json、content_hash、source_version、fetched_ts、updated_ts |
| f10_financial | (security, report_date, report_type) | financial_id PK、payload_json、content_hash、source_version、时间戳 |
| f10_dividend | (security, ex_date, plan_key) | dividend_id PK、payload_json、content_hash、source_version、时间戳 |
| f10_theme | (security, theme_code) | theme_id PK、theme_name、payload_json、content_hash、source_version、时间戳 |
| f10_announcement | (security, announcement_id) | announce_date、title、url、payload_json、content_hash、source_version、时间戳 |
| f10_attachment | sha256 | rel_path、bytes、media_type、source_url、security、fetched_ts |
| adj_factor | (security, trade_date) | factor、source_version、updated_ts（**v1 遗留，已弃用**） |
| adj_factor_event | (security, event_date) | event_time、qfq_scale、qfq_offset、hfq_scale、hfq_offset、content_hash、source_version、fetched_ts、updated_ts |

连接与事务：

1. 写连接 PRAGMA：journal_mode=WAL、synchronous=FULL、busy_timeout=5000、
   foreign_keys=ON、temp_store=MEMORY。
2. 只读连接使用 file:...?mode=ro + PRAGMA query_only=ON，不切换 journal_mode。
3. 写事务统一 transaction(conn, immediate=True)：BEGIN IMMEDIATE，异常回滚，
   嵌套复用外层事务。
4. 单写入者：EltdxWriterLock 用 msvcrt.locking / fcntl.flock 实现；
   第二个进程必须**快速失败**（eltdx.writer_busy），不得等待到主任务超时。
5. 备份：backup_database 使用 SQLite 在线备份 API，校验 integrity_check，
   返回 bytes/sha256/schema_version；目标已存在必须显式 overwrite。
6. 恢复：restore_database 先校验备份 integrity，再临时文件备份 + os.replace 原子替换。
7. 迁移：apply_schema 幂等；数据库版本高于代码版本时拒绝写入（eltdx.storage），
   严禁静默降级。DDL 变化必须递增 SCHEMA_VERSION 并提供迁移。

### 13.1 复权系数契约（schema v2）

上游 client.corporate.adjustment_factors 每个**除权事件日期一行**（不是每交易日一行），
返回四元组，复权是仿射变换而不是单因子乘法：

    adjusted = round(raw * scale + offset, 2)

| 字段 | 含义 |
| --- | --- |
| qfq_scale / qfq_offset | 适用于 event_date 之前区间（前复权累计） |
| hfq_scale / hfq_offset | 适用于 event_date 及之后区间（后复权累计） |
| anchor_date / start_date | 采集时的事件截止日期/起点，决定事件复合范围，必须随数据保存 |

选行规则（不得近似）：

1. qfq：第一条 event_date > bar_date 的事件；没有则 (1.0, 0.0)；
2. hfq：最后一条 event_date <= bar_date 的事件；没有则 (1.0, 0.0)。

**WT 原生通道只能表达单一乘法后复权因子**（已核对 wondertrader master
src/WtDataStorage/WtDataReader.cpp）：getAdjFactorByDate 是按日期阶梯取值，对
date >= 事件日的 K 线执行 bar.open/high/low/close *= factor（tick 同理），非股票返回 1.0；
feed_adj_factors 回调按日期升序排序并注入 19900101 -> 1.0。因此：

1. 只有全部 hfq_offset 为 0（|offset| <= 1e-12）且非空的事件集可交给 load_adj_factors；
2. 任何非零 offset、只有 qfq、事件表为空、只有 v1 遗留单因子行，都必须**拒绝**
   （eltdx.adj，detail 含 security/event_dates/reason），不得降级为 scale-only，
   不得静默返回未复权价冒充复权；
3. 前复权与含 offset 的精确复权必须走 T04 的 load_final_his_bars。

迁移：apply_schema / migrate_schema 幂等；v1 -> v2 只新增 adj_factor_event、写
schema_meta 标记 adj_factor_legacy=deprecated_single_factor 并记录行数，不删除、不改写
遗留 adj_factor 行，也**不伪造 offset=0 的事件**；遗留数据必须从上游重新采集四元组。

T04 必须实现的接口（T01 已冻结）：

| 接口 | 要求 |
| --- | --- |
| load_adj_factors | 只读 adj_factor_event；先用 wt_multiplicative_series 判定；通过后按 dates 升序喂 feeder；不通过抛 eltdx.adj |
| load_final_his_bars(stdCode, period, feeder) | 精确复权通道：读未复权 DSB bars，按 mode(qfq/hfq) 用 coefficients_for_bar + adjusted_price 仅改 OHLC（2 位小数），vol/money/date/time 不变，不回写 DSB；mode 绑定配置（建议默认 none 直通），无事件或 mode 不支持必须显式失败 |
| F10 ingest/CLI | 新增数据集 adj_factor_event（schema eltdx.adj_factor_event.v1），legacy adj_factor 路径保留但告警弃用；verify 报告非零 offset 数与 load_adj_factors 可用性 |

## 十四、历史与 F10 CLI 契约

常量（EltdxConfig）：

| 项 | 冻结值 |
| --- | --- |
| HISTORY_PERIOD_MAP | {"1m": "m1", "5m": "m5", "day": "d"} |
| F10_DATASETS | profile、financial、dividend、theme、announcement（v1 数据集） |
| ADJ_FACTOR_EVENT_DATASET | adj_factor_event（v2，复权事件四元组） |
| ADJ_FACTOR_EVENT_SCHEMA | eltdx.adj_factor_event.v1 |
| HISTORY_CLI_MODULE | wtpy.apps.EltdxHistory（python -m 入口） |
| F10_CLI_MODULE | wtpy.apps.eltdx_f10.cli |
| HISTORY_REPORT_SCHEMA | eltdx.history.report.v1 |
| F10_REPORT_SCHEMA | eltdx.f10.report.v1 |
| 退出码 | 0 成功、2 用法/配置错误、3 执行失败 |

历史 CLI：--codes、--start YYYY-MM-DD、--end YYYY-MM-DD、--period m1|m5|d、
--dry-run、--report <path>；报告至少含新增/更新/重复/缺失/失败计数与 source_version。

F10 CLI：sync|backup|verify 子命令，--db、--dataset、--codes，--report <path>；
单写入者语义与库路径契约同十三节；不得在实时 Parser 内执行。

## 十五、夹具清单（tests/fixtures/eltdx）

| 文件 | 类别 | 覆盖契约 |
| --- | --- | --- |
| quote_refresh_sample.json | 实时 | 五档、同秒不同内容、精确重复、停牌零值 |
| quote_snapshot_sample.json | 实时 | 只有买一/卖一、pre_close_price 回退 |
| bars_sample.json | 历史 | 1m/5m/day → m1/m5/d、bar_time 规则、vol/money 换算 |
| f10_profile_sample.json | F10 | 公司资料主键 |
| f10_financial_sample.json | F10 | (security, report_date, report_type) |
| f10_dividend_sample.json | F10 | (security, ex_date, plan_key) |
| f10_theme_sample.json | F10 | (security, theme_code) |
| f10_announcement_sample.json | F10 | 公告与附件引用 |
| f10_attachment_index_sample.json | F10 | SHA-256 索引、相对路径 |
| adj_factor_sample.json | 因子 | v1 遗留单因子 (security, trade_date)，已弃用（manifest 标记 legacy） |
| adj_factor_event_sample.json | 因子 | 复权四元组：纯送转 offset=0 可表达；现金分红 offset!=0 必须拒绝 |

manifest.json 固定每个文件的 SHA-256 与字节数；修改夹具必须同步更新。
架子外 URL 一律 example.invalid，任何自动访问都是缺陷。

## 十六、测试与证据

环境：Windows x64，仓库 .venv，CPython 3.14.6，pytest 9.2.0；eltdx **未安装**（离线契约测试）。

    .venv/Scripts/python.exe -m pytest tests/unit/eltdx_common -q
    # 220 passed

    .venv/Scripts/python.exe -m pytest tests/unit/eltdx_common tests/abi tests/integration/offline -q
    # 361 passed（含既有 ABI 与离线回归，无跳过、无失败）

覆盖：代码/市场、单位、时间、五档与 K 线 ABI 字段、指纹、JSON/hash、健康指标、
版本校验、配置形态、目录布局、schema/事务/只读/单写入者/备份恢复、复权仿射对与选行规则、
WT 乘法通道可得性判定、v1->v2 迁移、事件表读取校验、夹具哈希与脱敏。

## 十七、真实执行边界（未验证项）

本契约的结论全部来自**离线静态与契约测试**，以下事项尚未验证，不得表述为已通过：

1. eltdx 3.3.7 在目标 Windows/Linux 的 binary-only 安装与 native 导入（T08 验收）。
2. 真实主站 7709 连接、字段逐项对照、五档与量额一致性（T09 验收）。
3. 上游 QuoteRefreshRecord 的 Python 属性名与本契约字段名的逐项一致性
   （T02 在真实环境核对；本次核对依据固定提交文档，未安装包）。
4. 分钟线 bar_time 的 TDX 口径在真实返回中的表现（T03/T10 验证；
   若上游不是「秒位为 0 的 bar 时间」，按第十八节修订）。
5. push overflow / 断线重连行为、退避上限、订阅重建耗时（T02/T09 验证）。
6. SQLite 在高并发只读、WAL 增长、备份时长上的表现（T10 验证）。
7. 容器内 25 秒停止目标与 F10 任务对实时链路无阻塞（T05/T09/T10 验证）。
8. 真实复权事件四元组（本次真实证据只保留了 scale，offset 在采集侧已被丢弃）；
   T04 重新采集后需验证非零 offset 数量与 load_adj_factors 的拒绝/可用性判定（T10 复测）。
9. T04 的 load_final_his_bars 复权结果与服务端 adjust="qfq"/"hfq" 的差异（上游文档给出
   0.01~0.02 元级差异，需以实际样本对账，不得声称完全一致）。

### 17.1 本次 schema v2 引起的下游待改点（不属于 T01 写范围）

| 位置 | 待改内容 | 对应 owner |
| --- | --- | --- |
| wtpy/apps/EltdxDataLoader.py | 停止读 legacy adj_factor；改读 adj_factor_event 并用 wt_multiplicative_series 判定；实现 load_final_his_bars | T04 |
| wtpy/apps/eltdx_f10/ | 新增 adj_factor_event ingest/CLI/verify；legacy 路径弃用告警 | T04 |
| tests/integration/eltdx_end_to_end/test_f10_backup_boundary_e2e.py | backup 结果 schema_version 断言由 1 改为 2（或引用 SCHEMA_VERSION） | T06 |
| docs/ELTDX.md | 复权章节补充“WT 乘法通道限制 + load_final_his_bars 精确通道” | T06 |

## 十八、变更流程

1. 本契约的字段、单位、时间、schema、指标名、错误码均为**冻结项**；
   任何修改必须由主 agent 批准，并同步更新：代码、单元测试、夹具 manifest、本文件。
2. 上游升级只允许在 T01 owner 参与下进行，并重跑本契约全部单元测试。
3. T02–T05 若发现契约不可实现，必须**退回 T01** 修改契约，不得在模块内私自定义
   代码/单位/时间规则，也不得复制一份自己的映射函数。
4. 新增夹具必须脱敏（无账号、凭证、cookie、真实主站地址）并登记 manifest。
5. 复权相关变更（事件表结构、offset 容差、WT 可得性判定、loader 拒绝语义）必须同时
   更新本文件 13.1、EltdxCommon/EltdxConfig、单元测试与夹具；禁止在 T04 内私自定义
   “把 offset 折进 factor”的换算规则。
