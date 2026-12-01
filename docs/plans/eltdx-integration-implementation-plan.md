# eltdx 数据接入、持久化与 Docker 上线实施计划

| 项目 | 内容 |
| --- | --- |
| 制定日期 | 2026-11-30 |
| 本地基线 | wtpy 0.9.9.3，HEAD `edd559160d09f40f3405e4c1818688b03a7da2f5` |
| 上游基线 | `electkismet/eltdx==3.3.7`，commit `b6ed3ea30f4d4cb48535672f72102bae10429931` |
| 总体约束 | 不改变现有软件架构；优先复用行情原始存储；实现、测试、验收全部委派指定 subagent |
| 已确认事项 | F10 固定使用 SQLite；用户已确认获得所需授权 |
| 指定模型 | 所有 subagent 必须显式使用 `provider="dsh-opencode-go"`、`model="deepseek-v4.1-flash"` |
| 主 agent | 只负责计划、分派、调度、依赖管理、冲突协调、证据汇总和发布门禁 |
| 前置评估 | [eltdx-integration-assessment.md](eltdx-integration-assessment.md) |

> 本文档只制定计划，不代表已经开始实现，也不代表真实主站、Docker 或生产验收已通过。

## 一、目标与硬性边界

### 1.1 目标

在现有 WonderTrader/wtpy 架构内接入 eltdx，形成一套可构建、可测试、可灰度、可回退的 Docker 化行情系统，覆盖：

1. 实时快照和五档行情接入；
2. tick、min1、min5、day 的原生 DSB 持久化；
3. 历史 K 线下载、回补、去重和对账；
4. F10、财务、权息、题材、公告等数据的本地保存；
5. 除权因子通过现有扩展接口提供给 WT；
6. Docker 镜像构建、自检、真实行情验证和灰度发布。

### 1.2 架构红线

不得借本需求实施以下改造：

- 不修改 `WtEngine`、`WtDtEngine`、`WtBtEngine` 的现有接口和调用模型；
- 不修改 ctypes wrapper、原生 DLL/SO、`WTSTickStruct`、`WTSBarStruct` 或 ABI；
- 不替换现有 writer、DSB、共享内存、UDP 和策略消费链路；
- 不新增 eltdx HTTP/WebSocket 网关、MCP 服务或独立行情微服务；
- F10 固定使用 SQLite，不引入其他数据库服务；
- 不把历史下载或 F10 请求放入实时行情回调；
- 不把 eltdx 的逐笔成交记录冒充五档快照 tick；
- 不用推测值填涨跌停、交易日、数量单位等未知语义。

### 1.3 已确认实施决策

- F10、财务、权息、题材和公告等异构数据统一使用 SQLite，保存常用字段、原始 JSON、业务主键、内容哈希和附件索引。
- 用户已于 2026-11-30 确认获得所需授权，项目按本计划直接进入技术实施、测试和验收流程。

## 二、目标架构与存储分工

```text
                         ┌─────────────────────────────┐
                         │ 现有 basefiles / 配置 / 策略 │
                         └──────────────┬──────────────┘
                                        │
实时订阅                                 │
TdxClient → EltdxParser → WTSTickStruct → 原生行情链路
                                        │
                                        ├─→ WtDataStorage → tick/min1/min5/day DSB
                                        ├─→ exchange.membin / UDP（现有）
                                        └─→ 下游策略（就绪门禁通过后）

历史回补                                 独立任务，不在实时回调内
client.bars.get → EltdxHistoryImporter → WTSBarStruct
                                        → 合并/去重/临时文件 → DSB

F10/财务/权息/题材/公告                 独立任务，单写入者
EltdxF10Importer → SQLite
                 → raw_json + 常用字段 + 业务主键 + 来源版本
                 → resources/<sha256> 原始附件

除权因子                               现有 WT 扩展点
SQLite → EltdxDataLoader.load_adj_factors → WT 引擎

Docker
基线镜像默认关闭 eltdx；独立 eltdx 镜像标签和 Compose override
原命名卷 market-data/runtime-data/datakit-data；无新增入站端口
```

### 2.1 “尽量接入原始数据库”的具体解释

| 数据类型 | 首选存储 | 说明 |
| --- | --- | --- |
| 实时 tick | 现有 DSB | 通过 `WtDataStorage`，不另造 tick 数据库 |
| min1/min5/day | 现有 DSB | 原生 writer 聚合；历史 K 线通过 `WtDataHelper.store_bars` |
| 其他已有 K 线周期 | 现有 resample 或历史接口 | 先验证 WT 周期和时间戳约定 |
| 除权因子 | SQLite + `load_adj_factors` | 与未复权 DSB K 线配套 |
| F10、财务、题材、公告 | SQLite | DSB 不适合这些异构记录 |
| 公告附件、ZIP 等 | 原始文件 + SHA-256 索引 | 文件内容不入 DSB，也不必塞入数据库 BLOB |
| 原始 JSON | 随对应数据库记录保存 | 用于审计、字段演进和重放，不替代结构化索引 |
| exchange.membin | 现有共享运行目录 | 仅实时共享，不是历史数据库 |

F10 固定使用 SQLite，文件放在现有 `market-data` 命名卷，不设置其他数据库后端或新增数据库服务。

## 三、范围拆分

### 3.1 首期必须交付

- 沪深 A 股/ETF 的 eltdx 实时订阅、五档、动态增删、去重和断线恢复；
- 现有 DSB tick/min1/min5/day 落盘及读回验证；
- 历史 K 线批量下载、分页、合并、去重、临时文件替换和 DSB 写回；
- F10 SQLite 存储、原始 JSON、附件哈希、幂等导入；
- 除权因子表及 `BaseExtDataLoader.load_adj_factors`；
- datakit 启动器默认关闭的 eltdx 分支；
- 独立 eltdx 镜像、依赖锁、native 自检和 Compose override；
- 离线、Docker、真实行情、历史/F10、故障和发布验收证据；
- 灰度与回滚手册。

### 3.2 首期不承诺

- 北交所、指数、可转债及其他未完成单位/代码验证的品种；
- 全市场高并发、低时延或 HFT；
- 完整逐笔成交、逐笔委托和委托队列进入 WT；
- 任意年限历史回补；分钟历史深度受主站保留窗口限制；
- eltdx 作为唯一、带 SLA 的生产行情源；
- 自动生产发布或自动切换交易流量；

## 四、subagent 治理规则

### 4.1 委派方式

所有实现、测试、验收任务都必须通过 `subagent` 创建，并显式指定：

```text
provider = dsh-opencode-go
model    = deepseek-v4.1-flash
```

不得使用 `subagent_fork`，不得依赖默认继承或改用其他模型。若路由未授权或模型不可用，主 agent 必须报告并暂停对应委派，不得自行换模型。

建议固定 agent 名称：

`eltdx-common`、`eltdx-parser`、`eltdx-history`、`eltdx-f10`、`eltdx-docker`、`eltdx-integrator`、`eltdx-qa-offline`、`eltdx-qa-docker`、`eltdx-qa-live`、`eltdx-qa-data`、`eltdx-release`。

### 4.2 主 agent 职责

主 agent 仅执行：

1. 创建和维护共享任务板；
2. 冻结任务输入、依赖、写范围和验收口径；
3. 按本计划启动/继续/暂停 subagent；
4. 处理跨模块冲突、请求变更和重新分派；
5. 检查交付物是否齐全，组织独立复核；
6. 收集证据、维护阶段门状态；
7. 在用户明确批准后安排灰度、回滚或停止。

主 agent 不直接编写产品代码，不代替 subagent 执行测试，不代替独立验收 agent 签字。

### 4.3 共享任务板工作流

每个任务创建时记录：任务 ID、依赖、写范围、输入、输出、验收证据和预估工时。

执行时遵循：

`team_task_list → team_task_get → team_task_update(claim, expected_revision) → 实施 → complete`。

注意：

- 依赖完成只表示 ready，不会自动启动 owner；
- 主 agent 用 `send_message` 明确通知任务开始；
- owner 名称必须使用实际 `subagent`/`list_agents` 返回名称；
- 同一文件不得同时分配给两个写任务；
- 跨模块修复原则上退回原 owner，避免集成 agent 大范围改写他人模块；
- 所有 agent 禁止未经批准的 `git push`、`reset --hard`、`clean`、生产 `down -v` 和覆盖用户已有修改。

### 4.4 当前工作区保护

当前 `compose.yaml` 和 `deploy/docker/README.md` 已有用户修改。实施时：

- 不覆盖或回退这些修改；
- Docker 新增配置优先使用 `compose.eltdx.yaml` 和独立说明文件；
- 新文件先检查是否已存在；
- 修改现有文件前必须读取并做最小编辑。

## 五、任务依赖与并行总图

### 5.1 依赖关系

```text
T01 上游契约、公共转换、测试夹具
   │
   ├──────────────┬──────────────┬──────────────┐
   ▼              ▼              ▼              ▼
T02 实时 Parser  T03 历史 DSB   T04 F10/因子   T05 Docker/启动器
   └──────────────┴──────────────┴──────────────┘
                         │
                         ▼
                  T06 全链路集成
                         │
          ┌──────────────┼──────────────┬──────────────┐
          ▼              ▼              ▼              ▼
       T07 离线 QA    T08 Docker QA   T09 实时联调   T10 历史/F10 QA
          └──────────────┴──────────────┴──────────────┘
                         │
                         ▼
                  T11 缺陷修复与复测
                         │
                         ▼
                  T12 独立发布验收
                         │
                  用户批准发布
                         │
                         ▼
                  T13 灰度发布与回滚演练
                         │
                         ▼
                  T14 正式上线/关闭项目
```

### 5.2 并行规则

| 阶段 | 可并行任务 | 最大并发 | 必须等待/串行原因 |
| --- | --- | ---: | --- |
| 契约阶段 | T01 单独执行 | 1 | 后续任务共用代码、单位、时间和配置契约 |
| 功能开发 | T02、T03、T04、T05 | 4 | 文件写范围分离；T05 只依赖已冻结的 Parser API |
| 集成 | T06 单独执行 | 1 | 需要四个功能分支的固定版本 |
| 离线验收 | T07、T08 | 2 | 源码只读；输出目录和 Docker project 隔离 |
| 数据联调 | T09、T10 | 1 | 控制公共主站压力；避免共享卷和请求峰值冲突 |
| 缺陷修复 | 按模块可并行 | 至多 2 | 同一模块复测必须先于最终集成回归 |
| 发布验收 | T12 单独执行 | 1 | 需要完整、稳定的候选版本和证据 |
| 灰度/上线 | T13、T14 | 1 | 同一生产卷和流量入口，禁止并行变更 |

## 六、任务卡

### T01 — 冻结上游契约、公共转换与夹具

- **Owner**：`eltdx-common`。
- **依赖**：本计划批准。
- **预估**：1–1.5 人日。
- **写范围**：
  - `wtpy/apps/EltdxCommon.py`
  - `wtpy/apps/EltdxConfig.py`
  - `tests/unit/eltdx_common/`
  - `tests/fixtures/eltdx/`
  - `docs/plans/eltdx-interface-contract.md`
- **不得写**：Parser、历史/F10、Docker 文件。
- **工作内容**：
  1. 固定 eltdx 3.3.7 和 commit；核对安装模型及 dataclass 字段；
  2. 冻结 `sh/sz` 到 WT 交易所、代码格式、五档、量额、日期时间转换；
  3. 冻结 `EltdxParser.from_config(path, parser_id="eltdx")` 等跨模块 API；
  4. 提供可复用配置读取、代码/单位/时间转换、异常和 JSON/hash 工具；
  5. 保存小型、脱敏、可提交的实时/历史/F10 夹具及 manifest；
  6. 冻结 SQLite 文件路径、schema、事务、备份和单写入者契约。
- **完成证据**：公共单元测试报告、接口契约文档、夹具清单、字段和版本对应表。
- **出口门 G1**：后续四个 owner 确认只依赖该契约，不再各自定义代码和单位规则。

### T02 — 实时 EltdxParser

- **Owner**：`eltdx-parser`。
- **依赖**：T01。
- **预估**：2.5–3.5 人日。
- **写范围**：
  - `wtpy/apps/EltdxParser.py`
  - `tests/integration/eltdx_parser/`
- **工作内容**：
  1. 实现 `BaseExtParser` 全生命周期及 `from_config`；
  2. 后台 worker 执行 `quotes.subscribe`，不在原生回调线程阻塞；
  3. 线程安全目标集合、动态订阅去抖重建、空集合处理；
  4. 按 100 只/连接规划 pool；有界退避重建 client 和订阅；
  5. 转换 `WTSTickStruct`，缺失档位置 0，`uProcFlag=1`；
  6. 内容级去重、跨日重置、重连基线、push gap 和异常计数；
  7. `disconnect/release` 幂等并满足容器停止时限；
  8. mock client/engine 的完整单元与集成测试。
- **完成证据**：映射、生命周期、故障注入测试；mock 推送的字段/flag 与预期一致。
- **禁止**：修改 WT 核心、真实主站全市场压测、在回调中请求历史/F10。

### T03 — 历史 K 线回补到 DSB

- **Owner**：`eltdx-history`。
- **依赖**：T01。
- **预估**：2–3 人日。
- **写范围**：
  - `wtpy/apps/EltdxHistory.py`
  - `tests/integration/eltdx_history/`
- **工作内容**：
  1. 实现 `client.bars.get` 分页、批量和限速；
  2. 映射 `1m/5m/day → m1/m5/d`，冻结 `bar_time=start/end` 与 WT 时间戳；
  3. 统一 `volume_lots`、成交额、未复权基准和数量单位；
  4. 读取旧 DSB、合并、排序、去重、临时文件写入、校验后替换；
  5. 支持指定代码/日期/周期、断点续传、空页和主站历史窗口不足；
  6. 输出导入报告：新增、更新、重复、缺失、失败和来源版本；
  7. 验证 `read_dsb_bars` 读回与输入夹具一致。
- **完成证据**：DSB 往返测试、增量不丢旧数据、重复执行幂等、异常不写坏正式文件。
- **禁止**：用一小段新数据直接覆盖正式历史文件；阻塞实时 Parser。

### T04 — F10 本地库、附件与除权因子

- **Owner**：`eltdx-f10`。
- **依赖**：T01。
- **预估**：3–4 人日。
- **写范围**：
  - `wtpy/apps/eltdx_f10/`
  - `wtpy/apps/EltdxDataLoader.py`
  - `tests/integration/eltdx_f10/`
- **工作内容**：
  1. 建立 SQLite schema、迁移版本和 `ingestion_state`；
  2. 保存公司资料、财务、权息、题材、公告及 `payload_json`；
  3. 业务主键、内容哈希、来源版本、采集时间和幂等 upsert；
  4. 附件按 SHA-256 保存，数据库记录相对路径和元数据；
  5. SQLite 单写入者、WAL、busy timeout、事务和备份接口；
  6. 实现 `EltdxDataLoader.load_adj_factors` 读取本地因子表；
  7. 提供 CLI/定时任务入口，不在实时 Parser 内执行；
  8. 以 SQLite 为唯一存储后端，完成文件权限、持久化和备份验证。
- **完成证据**：重复导入无重复行、字段/raw JSON 可读、附件哈希一致、因子回调、故障回滚和备份恢复测试。
- **禁止**：复用监控 `data.db`、多进程同时写 SQLite、把 F10 塞入 DSB。

### T05 — Docker 构建、启动器和自检

- **Owner**：`eltdx-docker`。
- **依赖**：T01；只依赖冻结的 Parser API，可与 T02–T04 并行。
- **预估**：2–3 人日。
- **写范围**：
  - `Dockerfile.eltdx`
  - `compose.eltdx.yaml`
  - `deploy/docker/run_datakit.py`
  - `deploy/docker/verify_runtime.py`
  - `deploy/docker/constraints-eltdx.txt`
  - `deploy/docker/config/datakit/eltdx.yaml`
  - `deploy/docker/ELTDX.md`
  - `tests/docker_runtime/eltdx_*`
- **工作内容**：
  1. 基于现有镜像构建独立 eltdx 镜像标签，固定版本和 wheel hash；
  2. 保持 binary-only，不引入 Rust 编译器或 eltdx HTTP/MCP 依赖；
  3. datakit 默认关闭 eltdx，显式启用时 `from_config` 注册；
  4. 退出 `finally` 释放 parser，目标关闭时间小于 25 秒；
  5. 自检增加 eltdx 版本、导入、native `ldd`、`pip check`，不联网；
  6. 基线未安装/未启用 eltdx 时，自检行为保持不变；
  7. 复用现有配置目录和命名卷，不新增 inbound 端口；
  8. 增加默认关闭、配置错误、挂载和退出回归测试。
- **完成证据**：构建配置、离线单元测试、依赖锁和部署说明；实际镜像构建由 T08 验收。
- **保护**：不得覆盖现有 `compose.yaml` 和 `deploy/docker/README.md` 的用户修改。

### T06 — 全链路集成与示例

- **Owner**：`eltdx-integrator`。
- **依赖**：T02、T03、T04、T05 全部完成。
- **预估**：1–1.5 人日。
- **写范围**：
  - `wtpy/apps/__init__.py`
  - `demos/datakit_eltdx/`
  - `tests/integration/eltdx_end_to_end/`
  - `docs/ELTDX.md`
- **工作内容**：
  1. 按固定版本组合四个模块；
  2. 完成最小实时、历史、F10 示例；
  3. 验证默认关闭、启用、错误配置和旧 parser 共存；
  4. 编写统一配置、启动、停止、备份和回滚说明；
  5. 审查最终 diff，发现跨模块问题退回原 owner，不做无边界重写。
- **完成证据**：mock 全链路、配置示例、集成测试、diff 审查清单。
- **出口门 G2**：功能冻结，之后只允许缺陷修复。

### T07 — 独立离线回归

- **Owner**：`eltdx-qa-offline`，不得由功能实现者兼任。
- **依赖**：T06。
- **写范围**：`docs/validation/eltdx/offline/`、`outputs/eltdx/offline/`。
- **工作内容**：运行公共、Parser、历史、F10、集成、ABI、datahelper 和现有回归；检查没有跳过关键测试。
- **完成证据**：命令、环境、测试数、通过/失败/跳过、日志、缺陷清单和覆盖率边界。
- **出口门 G3**：无阻断/严重缺陷；所有失败有 owner 和复测结果。

### T08 — 独立 Docker 验收

- **Owner**：`eltdx-qa-docker`，不得由 T05 实现者兼任。
- **依赖**：T06。
- **写范围**：`docs/validation/eltdx/docker/`、`outputs/eltdx/docker/`。
- **工作内容**：
  1. 全新构建基线和 eltdx 镜像；
  2. 检查 wheel 选择、Python 3.14、native `ldd`、`pip check`、WT ABI；
  3. 运行默认自检和 `tests/docker_runtime`；
  4. 验证非 root、挂载、卷写入、无新增入站端口、默认关闭；
  5. 在 `network=none` 下验证离线行为，在受控 egress 下验证 7709；
  6. 验证停止、重启、资源回收和旧镜像回滚。
- **完成证据**：镜像 ID/digest、构建日志、自检 JSON、卷/网络/停止结果。
- **隔离**：使用独立 Docker project 和 QA 卷，不接触生产卷。
- **权威运行环境**：最终 Linux 容器验收必须在 Tabby 的 ryzen 主机执行，使用独立 SSH QA 会话、镜像 tag、目录和卷；Windows Docker Desktop 只可作缺陷复现辅助证据。

### T09 — 实时主站与完整交易日验收

- **Owner**：`eltdx-qa-live`。
- **依赖**：T06；与 T10 串行。
- **写范围**：`docs/validation/eltdx/live/`、`outputs/eltdx/live/`。
- **工作内容**：
  1. 2–10 只高流动性证券开始，后扩至 100；不默认全市场；
  2. 覆盖集合竞价、连续竞价、午休、收盘；
  3. 与可信源对照价格、五档、累计量额、日期时间和 DSB；
  4. 执行断网、主站切换、动态订阅、退订和进程/容器重启；
  5. 检查重复、乱序、缺数、重连、内存、线程、FD 和停止时间；
  6. 验证未收到有效行情时不会向下游发出“已就绪”信号。
- **完成证据**：采样对照、完整时段日志、故障时间线、资源曲线、DSB 读回和未决限制。
- **出口门 G4**：无数据损坏、无失控重复、恢复和停止符合冻结阈值。

### T10 — 历史与 F10 数据验收

- **Owner**：`eltdx-qa-data`。
- **依赖**：T06；与 T09 串行。
- **写范围**：`docs/validation/eltdx/data/`、`outputs/eltdx/data/`。
- **工作内容**：
  1. 历史分页、窗口边界、空数据、重复导入和旧数据保留；
  2. 实时聚合 K 线与上游历史 K 线对账，标记缺口和修复；
  3. F10 字段/raw JSON/单位/业务日期/版本检查；
  4. 附件 hash、SQLite 单写、只读并发、备份恢复；
  5. 除权因子通过 WT loader 供数，并验证未复权 K 线配套；
  6. 验证 F10 任务不会阻塞实时行情。
- **完成证据**：对账表、DB schema/行数、抽样 SQL、恢复结果和剩余数据限制。

### T11 — 缺陷修复与回归

- **Owner**：原模块 owner；集成问题由 `eltdx-integrator` 协调。
- **依赖**：T07–T10 的缺陷清单。
- **写范围**：仅原任务写范围；任何扩张必须由主 agent 批准。
- **流程**：缺陷分级 → 最小复现 → 原 owner 修复 → 原 QA 复测 → 全量回归。
- **规则**：P0/P1 必须清零；P2 只有用户明确接受后才能转为已知限制；禁止以改测试代替修复。

### T12 — 独立发布验收与候选版本冻结

- **Owner**：`eltdx-release`，不得由任何实现 owner 兼任。
- **依赖**：T11 全部复测通过。
- **写范围**：`docs/validation/eltdx/release/`。
- **工作内容**：
  1. 检查所有需求、代码、测试和证据映射；
  2. 复核镜像 digest、依赖 hash、配置、数据格式和回滚包；
  3. 明确未验证范围和上线限制；
  4. 形成 Go/Conditional Go/No-Go 报告；
  5. 冻结候选源码版本和配置，不接受无复测的后续改动。
- **出口门 G5**：独立验收报告和用户发布批准，两者缺一不可。

### T13 — 灰度发布和回滚演练

- **Owner**：`eltdx-release`；必须由用户另行明确授权执行环境变更。
- **依赖**：T12。
- **工作内容**：
  1. 备份配置、SQLite/F10/resources、DSB 和命名卷；
  2. 先停止 CTA，再部署默认关闭的候选 datakit；
  3. 完成自检后仅对小规模代码启用 eltdx；
  4. 验证实时、落盘、F10、历史和监控后再决定是否扩量；
  5. 演练关闭 eltdx、切回旧镜像和旧 parser，确认存量数据可读；
  6. 记录所有手工步骤和实际环境差异。
- **回退触发**：数据错位、单位错误、持续断流、重复风暴、DSB/SQLite 损坏、资源超限、无法按时停止。

### T14 — 正式关闭或继续观察

- **Owner**：`eltdx-release`。
- **依赖**：T13 灰度指标达到预先冻结的验收线。
- **工作内容**：提交最终上线/不上线结论、运行手册、已知限制、值班告警和后续观察项。
- **禁止**：因为灰度容器处于 running 就自动认定上线成功。

## 七、跨模块接口与证据契约

### 7.1 T01 必须冻结的接口

至少包括：

- WT `fullCode/stdCode` 与 eltdx `full_code` 双向映射；
- 股票/ETF 的 `lot_size` 和禁止品种策略；
- tick 与 bar 字段、缺失值、五档和时间戳规则；
- `uProcFlag=1`；
- `EltdxParser.from_config(...)`、`connect/disconnect/release` 行为；
- 历史/F10 配置路径、存储根目录、CLI 入口和退出码；
- SQLite schema 版本、raw JSON、内容 hash 和业务主键；
- 错误分类、重试边界、日志字段和健康指标；
- 测试 fixture manifest 和允许的真实主站环境变量。

接口发生变化时，提出者必须停止相关并行任务，由主 agent 评估影响并重新冻结；不得悄然各自修改。

### 7.2 每个 subagent 的完成包

每次完成任务必须返回：

1. 修改文件清单和写范围自查；
2. 实现摘要及未解决问题；
3. 实际执行的命令、环境和完整结果；
4. 测试通过/失败/跳过数量及日志路径；
5. 真实执行与静态推断的明确区分；
6. 给后续 owner 的接口或注意事项；
7. 对应共享任务 ID 和 revision。

仅返回“已完成”“应该能跑”不能作为完成依据。

### 7.3 证据保存约定

- 小型脱敏夹具：`tests/fixtures/eltdx/`；
- QA 摘要：`docs/validation/eltdx/`；
- 大型日志、临时数据库、采样输出：`outputs/eltdx/`，不得直接提交敏感数据；
- 实时/生产账号、令牌和主站私有配置不得进入 Git；
- 失败日志必须保留，不能只保留最后的成功输出。

## 八、统一验收矩阵

| 维度 | 必验内容 | 通过原则 |
| --- | --- | --- |
| 实时字段 | 代码、价格、量额、五档、时间、缺失值 | 同一输入夹具转换结果精确一致 |
| 实时生命周期 | 动态订阅、退订、断线、重连、释放 | 无卡死、无泄漏、恢复后订阅正确 |
| DSB | tick/min1/min5/day 写入和读回 | 数量、字段、时间、旧数据保留均正确 |
| 历史回补 | 分页、合并、去重、覆盖写保护 | 重复执行幂等，失败不损坏正式文件 |
| F10 | 常用字段、raw JSON、业务日期、附件 | 查询一致、附件 hash 一致、版本可追溯 |
| 复权 | 未复权 K 线与因子 | loader 正确供数，不混用不同复权口径 |
| 安装 | Python 3.14、abi3 wheel、native `ldd` | binary-only 成功，无 Rust 编译和缺库 |
| 基线回归 | 现有 ABI、datahelper、Docker、引擎 | 无新增失败，默认关闭不改变旧行为 |
| 容器 | 非 root、卷、网络、停止、重启 | 无新增入站端口，25 秒内停止，数据可读 |
| 实时联调 | 完整交易日、故障、恢复、资源 | 无数据损坏和失控重复，指标达冻结阈值 |
| 回滚 | 关闭功能、旧镜像、旧 parser、卷 | 原行情链路可恢复，存量数据不丢 |

具体性能阈值由 T01 提出、T06 冻结，T09 实测；不得用未测量的低延迟、吞吐或全市场容量作承诺。

## 九、发布门禁

| 门禁 | 必须满足 |
| --- | --- |
| G1 契约 | 公共接口、单位、时间、配置和夹具冻结 |
| G2 功能 | T02–T06 完成，功能冻结 |
| G3 离线 | 独立离线回归无 P0/P1 |
| G4 联调 | Docker、实时、历史、F10、故障和恢复通过 |
| G5 候选 | 独立验收通过，源码/镜像/配置冻结，用户批准 |
| G6 上线 | 灰度指标合格，回滚演练通过，运行手册就绪 |

任何门禁失败都停留在当前阶段，不能以并行进度为由越级发布。

## 十、排期与工作量

| 阶段 | 任务 | 预计 agent 工时 |
| --- | --- | ---: |
| 契约 | T01 | 1–1.5 人日 |
| 并行功能 | T02、T03、T04、T05 | 9.5–13.5 人日 |
| 集成 | T06 | 1–1.5 人日 |
| 独立验收 | T07、T08、T09、T10 | 5–8 人日，另含完整交易日等待 |
| 修复与复测 | T11 | 2–5 人日缓冲 |
| 发布与灰度 | T12–T14 | 1.5–3 人日 |

**总工作量约 20–32 agent 人日。**按最大 4 个功能 agent、2 个离线 QA 并行计算，理想日历工期约 9–14 个工作日，另加完整交易日观察、主站可用性和发布窗口等待。缺陷和真实数据问题可能增加工期，不能把并行 agent 数量等同于线性缩短时间。

关键路径通常为：

`T01 → T02/T05 → T06 → T08/T09 → T11 → T12 → T13`。

F10 和历史可与实时开发并行，但如果它们也属于本次发布范围，就不能在 T10 未完成时提前上线。

## 十一、主 agent 执行检查单

开始实施时，主 agent 按顺序执行：

- [ ] 用户确认计划、真实测试范围和发布窗口；
- [ ] 检查指定 provider/model 路由，未授权则暂停委派；
- [ ] 创建 T01 共享任务，记录写范围和出口门；
- [ ] T01 完成后冻结接口，不再允许各模块自定义映射；
- [ ] 并行创建并启动 T02–T05；
- [ ] 每日/每阶段检查任务板、依赖、写范围和实际证据；
- [ ] 四个功能任务完成后启动 T06；
- [ ] T06 后并行 T07/T08，串行 T09/T10；
- [ ] 缺陷退回原 owner，复测后冻结候选版本；
- [ ] 独立 T12 验收，未取得独立验收结论和用户发布批准不得部署；
- [ ] T13 灰度与回滚完成后才评估 T14；
- [ ] 所有后台任务完成/停止并收集结果后，提交最终结论。

## 十二、完成定义（Definition of Done）

只有同时满足以下条件，才能宣称本需求完成：

1. 实时、历史、F10、复权和 Docker 代码均由指定 subagent 实现；
2. 所有测试和验收均由指定 subagent 执行并留有证据；
3. 现有架构、ABI 和默认关闭行为未改变；
4. tick/K 线进入现有 DSB，F10 和附件可查询、可恢复；
5. Docker 构建、自检、完整交易日、断线、停止和回滚通过；
6. 基线回归无新增失败，P0/P1 缺陷清零；
7. 独立验收和用户发布批准齐全；
8. 灰度运行达到冻结指标，能够用旧镜像和旧 parser 恢复；
9. 所有剩余限制被明确记录，未把未测项目写成已通过。

---

本计划批准后，第一个执行任务为 **T01（`eltdx-common`）**；在其接口契约冻结前，不启动后续并行开发。
