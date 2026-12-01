# eltdx 接入现有行情系统评估报告

| 项目 | 内容 |
| --- | --- |
| 评估日期 | 2026-11-30 |
| 本仓库基线 | wtpy 0.9.9.3，HEAD `edd559160d09f40f3405e4c1818688b03a7da2f5` |
| 上游基线 | [electkismet/eltdx](https://github.com/electkismet/eltdx) v3.3.7，commit [`b6ed3ea`](https://github.com/electkismet/eltdx/commit/b6ed3ea30f4d4cb48535672f72102bae10429931) |
| 用户约束 | 不改造现有软件架构，接入当前行情系统 |
| 已确认事项 | F10 固定使用 SQLite；用户已确认获得所需授权 |
| 评估方式 | 本地源码/配置检查，上游源码、文档、Release 与 PyPI 产物核查；未修改产品代码 |

> **验证边界**：本报告是静态技术评估和改造方案，不是联调通过证明。尚未执行 eltdx 安装、真实主站连接、完整交易日采集、断网恢复或 DSB 落盘验证。

## 一、结论

### 1.1 技术结论：有条件可接，且不需要改架构

推荐新增一个 **`EltdxParser(BaseExtParser)` 适配器**，把 eltdx 的 `QuoteRefreshRecord` 转成现有 `WTSTickStruct`，再通过 `push_quote_from_extended_parser` 推给现有引擎。现有 datakit 的 writer、UDP broadcaster、共享内存转发及 DSB 落地链路均保持不变。

现有扩展点已经覆盖所需流程：

- [ExtModuleDefs.py](../../wtpy/ExtModuleDefs.py#L3-L54) 定义 `init/connect/disconnect/release/subscribe/unsubscribe`。
- [WtDtEngine.py](../../wtpy/WtDtEngine.py#L37-L65) 提供扩展 parser 注册和 tick 推送。
- [WtDtWrapper.py](../../wtpy/wrapper/WtDtWrapper.py#L81-L111) 已把原生事件和订阅命令路由给 Python parser。
- [datakit_allday/runTest.py](../../demos/datakit_allday/runTest.py#L123-L180) 已有“外部回调 → `WTSTickStruct` → 引擎”的同构范例。
- [WonderTrader 官方 ExtParser 文档](https://wtdocs.readthedocs.io/zh/latest/docs/levelup/extpaser.html)也明确支持只实现 `BaseExtParser` 并传给 `WtDtEngine`。

因此，不需要修改 `WtDtEngine`、`WtDtWrapper`、原生动态库、`WTSTickStruct`、数据存储格式或下游策略接口。

### 1.2 已确认实施决策

- F10、财务、权息、题材和公告等异构数据固定使用 SQLite 保存，不引入其他数据库服务。
- 用户已于 2026-11-30 确认获得所需授权，后续工作按本报告的技术改造和验收方案推进。
- 全市场高并发、低时延/HFT 不推荐 Python ExtParser 路线；官方文档也提示其不适合高并发和低延时场景。

### 1.3 推荐实施范围

第一阶段仅承诺：**沪深 A 股/ETF 的实时快照、五档盘口、现有 datakit 落地与转发**。

以下项目不纳入第一阶段承诺：

- 北交所、指数、可转债及其他品种：先做样本和单位验收，再逐个放开；不得静默映射到错误市场。
- 逐笔成交、逐笔委托、委托队列：`BaseExtParser` 的公开推送入口只有 `WTSTickStruct`；若要完整保留这些类型，需要新增原生接口，超出“不改架构”的约束。
- 历史 K 线/历史 tick 回补：可作为第二阶段通过 `BaseExtDataLoader` 单独评估，不是实时 parser 接入的隐含成果。

## 二、上游能力与适配边界

### 2.1 已核实的 eltdx 能力

截至评估基线，上游 [README](https://github.com/electkismet/eltdx/blob/b6ed3ea30f4d4cb48535672f72102bae10429931/README.md) 表明：

- 通达信 7709 行情与 7615 F10 数据客户端，Python API 由 Rust 原生引擎驱动。
- 支持 A 股快照、五档、订阅、K 线、分时、成交明细、集合竞价、公司资料等。
- 核心调用为 `TdxClient`；实时订阅为 `client.quotes.subscribe(codes, callback)`。
- 基础 `pip install eltdx` 无 Python 运行时依赖；MCP 和 HTTP 网关均为可选组件。

与本项目最相关的不是 HTTP/WebSocket 网关，而是**进程内 Python API**。直接调用它可以避免新增服务、端口、RPC 协议和运维组件，最符合“不改架构”。

### 2.2 快照与订阅的区别

根据上游[批量快照文档](https://github.com/electkismet/eltdx/blob/b6ed3ea30f4d4cb48535672f72102bae10429931/docs/methods/7709-%E6%89%B9%E9%87%8F%E5%BF%AB%E7%85%A7.md)、[完整行情文档](https://github.com/electkismet/eltdx/blob/b6ed3ea30f4d4cb48535672f72102bae10429931/docs/helpers/%E5%AE%8C%E6%95%B4%E8%A1%8C%E6%83%85.md)和[订阅文档](https://github.com/electkismet/eltdx/blob/b6ed3ea30f4d4cb48535672f72102bae10429931/docs/methods/7709-%E5%A2%9E%E9%87%8F%E5%88%B7%E6%96%B0%E6%8E%A8%E9%80%81%E9%98%9F%E5%88%97.md)：

| 接口 | 档位 | 用途 | 本方案 |
| --- | --- | --- | --- |
| `quotes.get_snapshots()` | 买一/卖一 | 主动批量快照 | 可用于启动检查，不承担五档实时流 |
| `helpers.full_quotes()` | 五档 | 主动组合快照 + 五档，每批最多 80 只 | 只作诊断/补快照，不作为主循环 |
| `quotes.subscribe()` | 首次建立五档基线，后续推送更新 | 持续回调 | **主接入方式** |

订阅客户端负责分组、游标和默认每 7 秒续期，但文档同时明确：**断线后由调用方重新建立订阅，`on_error` 只接收错误**。因此重连是适配器职责，不能因上游有“自动心跳/续期”而省略。

### 2.3 容量与维护状态

- 每连接最多订阅 100 只；1,000 只至少需 10 个连接，且 `pool_size` 必须满足分组要求。若还要同时做其他查询，应预留额外连接。
- 回调同步执行，上游要求及时返回；适配器回调不得做网络请求、磁盘 IO 或复杂计算。
- 上游游标使用 `update_time_raw`，较旧记录可能导致补发和重复；适配器必须处理重复与重连后的基线。
- 上游可能丢弃最旧 push 帧并报告 `PushOverflowError`；应记录丢帧计数并触发快照校准，不得声称“绝不丢 tick”。
- [v3.3.7 Release](https://github.com/electkismet/eltdx/releases/tag/v3.3.7) 发布于 2026-11-28，主分支同日有提交，仓库未归档，当前仍活跃。
- 该项目曾经历 2.x/3.x 的不兼容 API 调整，接入必须固定版本并围绕适配器做契约测试，禁止无约束自动升级。

### 2.4 Python 与部署兼容性

上游 [pyproject.toml](https://github.com/electkismet/eltdx/blob/b6ed3ea30f4d4cb48535672f72102bae10429931/pyproject.toml) 声明 Python >=3.10，包含 3.14 classifier；PyPI v3.3.7 已提供 `cp310-abi3` wheel：

- Windows x64；
- manylinux x64 / ARM64；
- macOS x64 / ARM64。

这覆盖本仓库当前 Windows x64 和 Debian bookworm Linux 的主要运行方向，通常无需 Rust。没有匹配 wheel 时源码构建需要 Rust 1.89，且无纯 Python 7709 fallback。因此部署必须执行：

```bash
python -m pip install --only-binary=:all: eltdx==3.3.7
python -c "from eltdx import TdxClient; print(TdxClient)"
```

这与本仓库 Docker 的 binary-only 策略相容，但仍须在实际构建环境验证，不能把 wheel 清单当作安装通过证明。直接使用基础包即可，不应为本需求启用 `eltdx[http]`、MCP 或额外 FastAPI 服务。

## 三、推荐改造设计

### 3.1 数据流

```text
现有 basefiles / 策略或显式 codes
              │
              ▼
WtDtEngine / WtEngine 的既有订阅回调
              │
              ▼
EltdxParser（新增，内部维护目标订阅集合）
              │  TdxClient.quotes.subscribe
              ▼
QuoteRefreshRecord
              │  纯内存转换、校验、去重
              ▼
WTSTickStruct
              │  push_quote_from_extended_parser(..., uProcFlag=1)
              ▼
现有原生行情链路 ──→ writer / DSB / UDP / shared memory / 策略
```

这条链路只新增一个现有扩展点的实现，不新增中间服务，不改变任何下游接口。

### 3.2 建议文件清单

| 文件 | 改动 | 内容 |
| --- | --- | --- |
| `wtpy/apps/EltdxParser.py` | 新增 | 适配器、代码/时间/数量转换、生命周期、重连和指标 |
| `wtpy/apps/__init__.py` | 可选小改 | 仅导出 `EltdxParser`；也可不改而按模块路径导入 |
| `demos/datakit_eltdx/run.py` | 新增 | 使用 `WtDtEngine` 注册适配器的最小示例 |
| `demos/datakit_eltdx/dtcfg.yaml` | 新增 | 复用现有 basefiles、writer、broadcaster/shmcaster 配置 |
| `demos/datakit_eltdx/logcfgdt.yaml` | 新增 | 示例日志配置 |
| `requirements-eltdx.txt` | 新增 | `eltdx==3.3.7`，与主依赖隔离 |
| `setup.py` | 可选小改 | 将 eltdx 放入 optional extra；不加入强制 `install_requires` |
| `tests/integration/test_eltdx_parser.py` | 新增 | 离线夹具、映射、生命周期和故障测试 |
| `tests/integration/test_eltdx_live.py` | 新增 | 默认跳过、显式环境变量开启的真实主站验收 |
| `docs/plans/eltdx-integration-assessment.md` | 新增 | 本报告 |

**明确不改**：`WtDtEngine.py`、`WtEngine.py`、两个 wrapper、`WtCoreDefs.py`、原生 DLL/SO、存储 reader/writer、策略基类和现有 parser 配置格式。

扩展示例不需要伪造 `module: ParserEltdx` 或把 Python 类塞进 `mdparsers.yaml`。按官方流程执行 `initialize → add_exetended_parser → run` 即可。为保证研究示例可重复，适配器可接受显式 `codes` 作为启动订阅集，同时继续响应引擎的 `subscribe/unsubscribe` 回调。

### 3.3 生命周期与线程模型

1. `init(engine)`：调用 `super().init(engine)`，只保存引擎和初始化同步对象，不发起阻塞网络请求。
2. `connect()`：幂等启动一个后台 worker；不得让原生回调线程执行 `sub.run()`。
3. worker：读取目标集合快照；空集合时等待。非空时创建 `TdxClient`，按 `ceil(n/100) + reserve` 配置连接池，创建一个统一订阅并在该 worker 内执行 `run()`。
4. 回调：只做字段转换、合法性检查、精确去重和一次引擎 push；不调用 eltdx 的其他慢速接口。
5. `subscribe/unsubscribe`：在锁内更新目标集合并通知 worker。由于上游一个客户端的推送队列应由一个订阅统一读取，动态变化时采用**去抖后停止并重建订阅**，不要为每个代码各起一个消费者。
6. `disconnect()`：设置停止标志，调用 `sub.stop()/close()`、`client.close()`，有超时地等待 worker；重复调用不得报错。
7. `release()`：复用 `disconnect()`，确保释放连接和线程。
8. 故障：`on_error` 记录并通知 worker，按有上限的指数退避重建 client 和订阅。普通心跳与 7 秒续期不能替代重连。

初版可以“轻量转换后直接 push”。若实测回调耗时或 push 反压不达标，可在适配器内部增加有界缓冲和溢出指标；这是实现细节，但仍不得静默丢数据。若仍不达标，应停止该路线，而不是在本需求中改造核心架构。

## 四、字段与语义映射

### 4.1 基本映射

目标布局以 [WtCoreDefs.py](../../wtpy/WtCoreDefs.py#L24-L103) 的 `WTSTickStruct` 为准，不修改 ABI。输入以订阅回调的 `QuoteRefreshRecord` 为准；若使用 `QuoteSnapshot`，昨收字段名应改为 `pre_close_price`。

| WTSTickStruct | eltdx / 转换规则 |
| --- | --- |
| `exchg` | `sh → SSE`，`sz → SZSE`；`bj` 只有在主数据和单元测试确认北交所标识后才开放 |
| `code` | 上游六位 `code`，不要使用带市场前缀的 `full_code` |
| `price` | `last_price` |
| `open/high/low` | `open_price/high_price/low_price` |
| `pre_close` | 推送记录的 `last_close_price` |
| `total_volume` | `total_hand × lot_size` |
| `volume` | `current_hand × lot_size`；不得把累计总量再写入增量字段 |
| `total_turnover` | `amount`，单位按上游成交额口径；用真实样本验证为元 |
| `turn_over` | 无可靠逐笔金额时置 0；完整快照交给底层切片，不伪造逐笔成交额 |
| `bid_price_0..4 / ask_price_0..4` | `buy_levels/sell_levels[i].price` |
| `bid_qty_0..4 / ask_qty_0..4` | 对应档位 `volume × lot_size` |
| `action_time` | `update_time_raw` 的 `HHMMSS` 转为 `HHMMSS000`；上游无毫秒时不得编造毫秒 |
| `action_date/trading_date` | 结合握手/会话日、Asia/Shanghai 时区和现有交易日历确定；A 股白盘通常相同，跨日必须重置状态 |
| `settle/pre_settle/open_interest/diff_interest/pre_interest` | 股票快照无对应语义，置 0 |
| `upper_limit/lower_limit` | 基础推送未直接提供；首阶段置 0 并标记“未知”，不得简单按 10% 猜测 |

缺失档位用 0 补齐到 ABI 的固定槽位，不使用 NaN。对无效价格、负成交量、错误市场、未知代码和格式异常要拒绝并计数，不能向底层推送半有效记录。

### 4.2 数量单位是独立契约

上游明确将 `total_hand/current_hand` 和盘口 `volume` 标为“手”。WT 侧应按证券实际最小数量单位转换：

- 普通 A 股通常 1 手=100 股；ETF 也须按现有合约口径核验；
- 可转债等品种不能直接套 100，上游文档另示可转债 1 手=10 张；
- 现有 `stk_comms.json` 的 `volscale` 不是自动完成本转换的充分证据。

因此适配器需要显式 `lot_size`/品种规则及可覆盖配置，并用“一手对应多少股/份/张”的夹具测试。首阶段只开放已确认的品种，而不是全市场统一乘 100。

### 4.3 `uProcFlag` 选择

[WonderTrader 原生 parser 文档](https://wtdocs.readthedocs.io/zh/latest/docs/cpp/parser.html)定义：0 为切片行情无需处理，1 为完整快照需要切片，2 为极简快照需要缓存累加。

eltdx 回调记录含累计量额和快照字段，首阶段应使用 **`uProcFlag=1`**，让现有底层执行其既定切片逻辑。不要照抄加密货币 demo 的 0，也不要在适配器和底层同时做累计差分。

### 4.4 时间、重复和重连基线

- `update_time_raw` 是日内时间且只到秒，不携带可独立校验的交易日期。
- 用 `(full_code, action_date, update_time_raw, active, last_price, total_hand, amount)` 等内容指纹识别精确重复；不能只按秒去重，否则可能丢掉同秒真实变化。
- 重连后的首帧是新的校准基线。完全相同的记录可不重复推送，发生变化的记录必须推送。
- 日内累计量额原则上不应倒退；出现倒退、时间回拨或 push gap 时记录异常并做快照校准。
- 不以本机收到时间冒充行情时间；本机时间只能作为延迟和故障指标。

## 五、示例接入形态

以下仅展示目标调用方式，不代表代码已经实现：

```python
from wtpy import WtDtEngine
from wtpy.apps.EltdxParser import EltdxParser

engine = WtDtEngine()
engine.initialize("dtcfg.yaml", "logcfgdt.yaml")

parser = EltdxParser(
    "eltdx",
    codes=["SSE.600000", "SZSE.000001"],
    timeout=3.0,
    pool_size=2,
    lot_size=100,
)
engine.add_exetended_parser(parser)  # 保留现有 API 拼写
engine.run()
```

`dtcfg.yaml` 沿用现有 `basefiles`、`writer`、`broadcaster` 和 `shmcaster`。显式 `codes` 用于确定性的最小启动，后续仍以引擎订阅回调为准。生产式凭证、主站白名单、代理和超时等敏感配置不应硬编码进仓库。

## 六、测试与验收方案

### 6.1 离线自动化测试

使用固定版本的 eltdx 模型构造夹具，不访问真实主站：

1. **代码映射**：`sh/sz`、非法市场、非法代码、长度和编码。
2. **字段映射**：开高低收、昨收、累计量额、现量、五档、空档位、停牌/零值。
3. **单位契约**：普通股票、ETF 和禁止开放的品种；确认没有重复乘除。
4. **时间契约**：09:25、午间、15:00、跨交易日、重连首帧、同秒不同内容、精确重复。
5. **生命周期**：先订阅后连接、先连接后订阅、动态增删、空集合、重复 disconnect/release。
6. **故障恢复**：超时、回调异常、主站断开、push overflow、退避上限、恢复后的重订阅。
7. **引擎契约**：mock engine 验证 parser id、指针类型和 `uProcFlag=1`，且只调用现有公开入口。
8. **回归**：运行仓库现有测试，尤其是 ABI 和 datahelper；本方案不应触碰其结构和预期。

### 6.2 安装与原生链路验收

在 Windows x64 和目标 Docker/Linux 环境分别执行：

- binary-only 安装 v3.3.7，导入 `TdxClient`，确认没有意外源码编译；
- 启动最小 `WtDtEngine` 示例，确认扩展事件、订阅和 push 路径实际执行；
- 验证现有 writer 能生成 tick、m1、m5、day 数据，并用仓库现有数据读取工具抽查；
- 如启用 UDP/共享内存，分别验证接收端，不只检查适配器日志。

### 6.3 真实主站研究环境验收

真实测试必须默认跳过，由显式环境变量和人工操作开启：

1. 先用 2–10 只已知证券完成连通性和字段对照，再扩到 100 只；全市场压测需另行批准，避免对公共主站造成不必要负载。
2. 覆盖至少一个完整交易日，包括集合竞价、连续竞价、午休、收盘和盘后；将价格、总量、总额、五档与可信客户端/对照数据源进行核对。
3. 人为断网或切换主站，验证自动重连、订阅恢复、基线校准、无重复风暴、无线程泄漏。
4. 验证退订后不再推送、进程能正常退出、连续运行内存和句柄不持续增长。
5. 记录端到端延迟、回调耗时、push gap、重连次数和异常数据计数；低时延指标未达标时不得用于 HFT。

### 6.4 最终 Go/No-Go 门槛

只有以下条件全部满足，才可声明“已接入当前行情系统”：

- [ ] 固定 v3.3.7 的实际目标环境安装和原生链路通过；
- [ ] 字段、数量单位、交易日和重复处理通过契约测试；
- [ ] 完整交易日与可信源对照通过；
- [ ] 断线重连、动态订阅、退出和资源回收通过；
- [ ] 现有 writer/转发/策略消费链路验收通过；
- [ ] 数据缺口、无涨跌停字段、无逐笔接口等限制已被使用方书面接受。

在此之前只能表述为“技术方案可行/适配器已实现”，不能表述为“已可生产使用”。

## 七、工作量与实施顺序

| 阶段 | 内容 | 估算 |
| --- | --- | --- |
| 1. 契约与夹具 | 固定上游版本、真实样本、字段/单位/时间规则 | 1–1.5 人日 |
| 2. 适配器 | 转换、生命周期、动态订阅、去重、重连、指标 | 2–3 人日 |
| 3. 示例与依赖 | datakit 示例、可选依赖、安装说明 | 0.5–1 人日 |
| 4. 自动化测试 | 离线单元/集成、故障注入、回归 | 1.5–2 人日 |
| 5. 真实联调 | 安装、完整交易日、断网、落盘和转发验收 | 1.5–2.5 人日，另需覆盖完整交易时段 |
| 6. 复审与交接 | 结果复核、限制和运维文档 | 0.5 人日 |

**实时接入可验收版本合计约 7–10 人日**，另需等待至少一个完整交易日；不含第二阶段历史数据加载。仅做无重连、无完整验收的 PoC 可压缩到 1–2 人日，但不能据此承诺接入完成。

若后续需要历史 K 线，采用“实时聚合 + 历史接口回补/对账”而不是二选一：盘中继续由现有 `WtDataStorage` 将 tick 落成 min1/min5/day；开盘前、收盘后或发现缺口时，通过 `client.bars.get()` 拉取上游历史 K 线，合并去重后用 `WtDataHelper.store_bars()` 写入 DSB。若希望回测/实盘引擎按需查询外部历史，再另做 `BaseExtDataLoader`；它是按需喂数接口，不等于自动落库。历史回补预计追加 2–4 人日，需单独处理复权、周期/时间戳映射、分页、覆盖写和回补一致性，且不得塞进实时回调路径。

## 八、主要风险清单

| 等级 | 风险 | 控制措施 |
| --- | --- | --- |
| 阻断 | 公共主站的准确性和可用性无保障 | 样本对账、缺数告警；不作为唯一无保障生产源 |
| 高 | “手”到 WT 数量单位转换错误 | 分品种 `lot_size`、夹具和真实样本验收，未确认品种不开放 |
| 高 | 时间只有日内秒值，重连/次日/补发导致错位或重复 | 会话日历、内容去重、跨日重置、重连基线和异常指标 |
| 高 | 自动续期被误当自动重连 | 适配器负责有界退避、重建 client 和订阅并做故障注入 |
| 高 | 公共主站容量、100 只/连接及 push overflow | 限制默认规模、合理连接池、丢帧指标和快照校准 |
| 中 | Python 回调和 GIL 不适合高并发低时延 | 控制范围、记录性能；HFT 不采用该路线 |
| 中 | 上游 API 快速变化 | 固定 3.3.7、hash 锁定、适配层契约测试，升级单独评审 |
| 中 | Rust native wheel 的平台和供应链约束 | binary-only 白名单、PyPI hash 校验、目标环境安装/导入测试 |
| 中 | 基础快照无涨跌停、结算、持仓等字段 | 明确置 0/未知；有需求时另做受控增强，不猜值 |
| 中 | 把逐笔能力误当成现有扩展点可交付 | 首阶段明确排除；若必须支持则另立原生接口变更项目 |

## 九、最终建议

1. 按本报告的 `BaseExtParser` 方案实施，它是对现有架构侵入最小、回退最简单的路线。
2. F10 固定使用 SQLite，保存常用字段、原始 JSON、业务主键、内容哈希和附件索引。
3. 第一期坚持“小范围沪深股票/ETF + 五档实时快照 + 现有 datakit 落地”，不要同时引入 HTTP 网关、逐笔或全市场承诺。
4. 把单位、日期、动态订阅、断线恢复和真实落盘作为验收主体；只有“能 import、能收到一条行情”远远不够。

## 十、Docker 部署与上线影响

### 10.1 当前改动是否影响现有系统

本轮实际只新增/更新本评估文档，没有修改 `wtpy`、`demos`、`Dockerfile`、`setup.py`、`requirements.txt` 或部署启动器，因此对当前镜像和运行中的行情系统**没有运行时影响**。

未来按本方案增加适配器时，应让 eltdx **默认关闭、延迟导入**。未显式启用时不创建 `TdxClient`，不改变现有 parser，也不影响默认 monitor 服务。当前 Compose 中 datakit/CTA 本来就位于 `trading` profile，普通 `docker compose up` 不会启动它们，见 [compose.yaml](../../compose.yaml#L24-L50)。

### 10.2 当前镜像的兼容性

| 检查项 | 当前证据 | 评估 |
| --- | --- | --- |
| Python | [Dockerfile](../../Dockerfile#L9-L35) 固定 CPython 3.14、Debian bookworm | eltdx v3.3.7 声明支持 3.14，静态兼容 |
| Linux 架构 | 当前部署文档以 Linux x86-64 为运行目标 | PyPI 有 `cp310-abi3-manylinux2014_x86_64` wheel，匹配该方向 |
| 构建方式 | 项目安装强制 `--only-binary=:all:`，镜像无编译器 | 使用匹配 wheel 时无需 Rust；拿不到 wheel 会直接失败，不能改为静默源码编译 |
| Python 依赖 | 当前生产依赖由 constraints 锁定并执行 `pip check` | eltdx 基础包 `dependencies=[]`，不引入 FastAPI/MCP，预计无版本冲突 |
| WT 原生 ABI | 当前自检覆盖 WT 结构体、porter 和 SO | 适配器仍使用原 `WTSTickStruct` 和公开 push 接口，不改变 WT ABI |
| 非 root/权限 | 容器以 UID 10001 运行，存储目录已有真实写入自检 | eltdx 不需要额外特权；其 native 扩展仍需新增 `ldd`/导入检查 |
| 时区 | 镜像已安装 tzdata 并设置 `TZ=Asia/Shanghai` | 可复用，但仍需校验宿主时钟和行情交易日逻辑 |

因此，**Docker 技术兼容性不是当前主要阻断项**。未实际构建和导入前，状态只能记为“静态兼容、待验证”，不能记为“镜像通过”。

### 10.3 上线前需要增加的部署改动

1. **启动器注册**：[run_datakit.py](../../deploy/docker/run_datakit.py#L19-L27) 当前只初始化并运行引擎，没有注册扩展 parser。需增加默认关闭的 eltdx 分支，在 `initialize()` 后、`run()` 前调用 `add_exetended_parser()`；退出时在 `finally` 中释放 parser。
2. **独立依赖锁定**：不要直接修改主 `requirements.txt`，也不要只向现有 constraints 添加 eltdx——当前 [verify_runtime.py](../../deploy/docker/verify_runtime.py#L193-L255) 会要求 constraints 中每个 pin 都已安装。建议用独立 `constraints-eltdx.txt`、hash 校验和单独的 eltdx 镜像标签，避免改变基线镜像。
3. **镜像自检**：增加 `eltdx==3.3.7` 版本检查、`from eltdx import TdxClient`、native 扩展 `ldd` 和 `pip check`。这些检查不连接真实主站；真实行情 smoke 必须单独执行。
4. **Compose 配置**：只增加显式的 eltdx 开关、主站、代码列表、超时等环境变量或现有 `/etc/wtpy/datakit` 挂载目录内的配置文件。直接 Python API 不需要新增 inbound 端口、HTTP 服务或新容器。
5. **持久化**：沿用现有 `market-data`、`runtime-data` 和 `datakit-data` 命名卷，见 [compose.yaml](../../compose.yaml#L56-L67)。历史回补任务不得与实时 writer 无协调地同时改写同一 DSB。
6. **回归测试**：扩展现有 `tests/docker_runtime`，覆盖默认关闭、启用后的依赖、eltdx 配置缺失时的明确失败、挂载路径和退出行为；同时运行原有 ABI、容器和引擎隔离测试。

### 10.4 运行时上线风险与控制

- **出网**：容器需要访问所选通达信主站的 TCP 7709。当前 `cap_drop: ALL` 和非 root 不妨碍普通出站连接，但宿主防火墙、egress 代理、DNS 和云安全组必须显式放行；无需开放新的入站端口。
- **连接容量**：按 100 只/连接规划 FD、CPU 和内存。先小范围灰度，不得直接全市场订阅公共主站。
- **就绪门槛**：`depends_on: service_started` 只表示容器启动，不代表 eltdx 已有有效行情。下游 CTA 必须等到首批有效 tick、时间新鲜度和 writer 落盘检查通过。
- **健康判断**：容器 `running` 不等于行情正常。需要监控最后行情时间、重连次数、push gap、无效记录和落盘时间；worker 失效不能静默保留“健康”状态。
- **停止与重启**：Compose 给 datakit 的停止宽限为 30 秒，适配器必须在更短时间内停止订阅、关闭 client 并退出。容器重启后内存去重状态会丢失，必须重建基线并验证不会产生重复风暴或损坏 K 线。
- **持久化与回滚**：升级前备份命名卷和配置，使用新的不可变镜像标签；先停止 CTA，再停止 datakit。回滚时关闭 eltdx 分支并切回上一镜像，不动存量 DSB。
- **可用性**：公共主站没有本项目可承诺的 SLA。在独立可用数据源和故障切换策略就绪前，不应把 eltdx 作为唯一生产行情源。

### 10.5 上线结论

- **仅当前文档改动**：不影响上线。
- **适配器代码存在但默认关闭**：对基线镜像和现有行情源的影响可控制，仍须跑完整构建、自检与回归。
- **启用 eltdx 的环境**：完成 wheel/native、7709 出网、真实行情、断线、落盘、停止和回滚验收后可以灰度。
- **生产环境**：必须通过独立验收、用户发布审批和灰度观察，并确认旧镜像与旧 parser 可以恢复。

---

### 主要一手来源

- eltdx [仓库与 README](https://github.com/electkismet/eltdx/tree/b6ed3ea30f4d4cb48535672f72102bae10429931)
- eltdx [v3.3.7 Release](https://github.com/electkismet/eltdx/releases/tag/v3.3.7)
- eltdx [行情订阅接口](https://github.com/electkismet/eltdx/blob/b6ed3ea30f4d4cb48535672f72102bae10429931/docs/methods/7709-%E5%A2%9E%E9%87%8F%E5%88%B7%E6%96%B0%E6%8E%A8%E9%80%81%E9%98%9F%E5%88%97.md)
- eltdx [批量快照](https://github.com/electkismet/eltdx/blob/b6ed3ea30f4d4cb48535672f72102bae10429931/docs/methods/7709-%E6%89%B9%E9%87%8F%E5%BF%AB%E7%85%A7.md) 与 [完整五档](https://github.com/electkismet/eltdx/blob/b6ed3ea30f4d4cb48535672f72102bae10429931/docs/helpers/%E5%AE%8C%E6%95%B4%E8%A1%8C%E6%83%85.md)
- eltdx [构建与依赖声明](https://github.com/electkismet/eltdx/blob/b6ed3ea30f4d4cb48535672f72102bae10429931/pyproject.toml) 和 [PyPI 3.3.7 元数据](https://pypi.org/pypi/eltdx/3.3.7/json)
- WonderTrader [ExtParser 官方文档](https://wtdocs.readthedocs.io/zh/latest/docs/levelup/extpaser.html) 与 [原生 parser/procFlag 文档](https://wtdocs.readthedocs.io/zh/latest/docs/cpp/parser.html)

返回：[计划索引](README.md) · [文档索引](../README.md)
