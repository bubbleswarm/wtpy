# T10 历史与 F10 数据验收报告（独立 QA）

- Owner: eltdx-qa-data（未参与实现）
- 日期：2026-11-30
- 结论：**报告完成，不代表缺陷不存在**。真实 eltdx 3.3.7 上历史 DSB 回补与 F10 入链可跑通；历史适配层在验收过程中发生过一次实现变更（§1.3），通过结论只对对应章节记录的文件哈希成立。T04 v2 复审（§9）确认生产 CLI 已实现真实 F10 采集、schema v2 四元组事件表与非零 offset 拒绝，精确复权与上游逐值一致；剩余开放项为 D9（v1-only 老库报错类型）与 D10（anchor/start 仅传参时入库）。

## 1. 环境与验收对象

| 项 | 值 |
| --- | --- |
| eltdx | 3.3.7，binary-only 安装于 outputs/eltdx/live/venv/Lib/site-packages，仅用 PYTHONPATH 注入 |
| 解释器 | 仓库 .venv/Scripts/python.exe；仓库 .venv 内没有 eltdx（import eltdx 失败），未污染 |
| 原生库 | wtpy.wrapper.WtDtHelper.WtDataHelper 可用（DSB 读写已实测） |
| 数据根 | outputs/eltdx/data/（DSB、F10 SQLite、备份、脚本、结果） |
| 主站压力 | 1 只证券（SSE.600000 / sh600000），max_rps 2–3 |

### 1.2 验收通过时的文件哈希
```
9d545b1315585333…  wtpy/apps/EltdxHistory.py
e10d23928daf2017…  wtpy/apps/EltdxCommon.py
f2666375013134bf…  wtpy/apps/eltdx_f10/models.py
71276be438aec761…  wtpy/apps/eltdx_f10/store.py
168fddf9150037dc…  wtpy/apps/EltdxDataLoader.py
```

### 1.3 验收期间的实现变更（重要）
- 15:31 首次真实探测：EltdxClientBarSource.fetch 按 full_code/period/start_date/end_date/page/page_size 调真实 BarApi.get → TypeError → EltdxConfigError “签名与适配层不匹配”；真实 KlineBar（slots）无 trade_date/bar_time/volume_hand → bar_to_wt_fields 对 day/1m/5m 全部报“缺少必需字段 'trade_date'”；run_cli 强制 --source-factory。
- 15:45 复测：当前实现已按真实 keyword-only 签名（code/period/start/count/all_pages）与真实 bar 字段适配，CLI 自动装配真实 client，无需 --source-factory（§2.3）。本报告不对改动前的中间版本背书。

## 2. 历史：真实 bars API ↔ 适配层 ↔ importer ↔ DSB

### 2.1 真实 client.bars.get 事实（实测）
| 事实 | 证据 |
| --- | --- |
| keyword-only 签名 (code, *, period, start, count, adjust, all_pages, page_size, …) | results/adapter_probe_final.json |
| 返回 KlineSeries：.bars/.adjust_mode/.count，**无 has_more** | 同上 |
| start 是“最新向历史”偏移，页内升序；start=0 取最近 count 根 | page0=11-27/11-30；page1(start=2)=11-25/11-26 |
| count ∈ [1,800]（超限 ValueError）；start ∈ [0,65535]（越界 ValueError） | 同上 |
| 无日期窗口参数，只有 start/count | 同上 |
| KlineBar：time(Asia/Shanghai)/open/close/high/low/volume_lots/amount，无 trade_date/bar_time/volume_hand | 同上 |
| day 样本：11-26/27/30 close 10.72/10.55/10.23；volume_lots 526041.04/798730.24/1356664.32；amount 560353216/844421824/1392568704；time 15:00+08:00；adjust_mode=none | 同上 |
| 1m/5m：09:31…15:00，volume_lots 与 amount 自洽（5m 15:00 vol 83738，amount 85,591,680，价 10.23） | 同上 |

### 2.2 适配层行为（当前实现）
- page_geometry：count=min(page_size,800)、start=page*count；start>65535 返回空页。
- _bar_record：trade_date 取 time 日期、bar_time 取 HHMMSS、volume_hand=volume_lots；has_more=oldest>=start_date；页内按窗口过滤；source_version=eltdx:3.3.7。
- 结论：真实 API 与窄适配层当前匹配，A/B/C/D 缺陷不再复现。

### 2.3 CLI 实跑
```
python -m wtpy.apps.EltdxHistory --period day --codes SSE.600000 \
  --start 2026-11-01 --end 2026-11-30 --root outputs/eltdx/data/dsb_cli_nofac
# exit=0 fetched=21 added=21 duplicates=0；DSB sha256=93c8bea47a306eb1…（733 B）

# 注入测试 factory（同一适配层）→ DSB sha256 完全相同
--source-factory outputs/eltdx/data/scripts/factory_real_client.py:build
```
证据：results/cli_nofactory.json、results/cli_factory.json。

### 2.4 真实上游 vs DSB 读回
| 周期 | 窗口 | 上游 | 读回 | 字段差异 | DSB sha(16) |
| --- | --- | --- | --- | --- | --- |
| day | 20261116–20261130 | 11 | 11 | 0 | b961a78195642132 |
| 1m | 20261130 | 240 | 240 | 0（含 15:00） | 08cd60894208605c |
| 5m | 20261130 | 48 | 48 | 0 | 34b4a718df65ff69 |

对账字段 date/time/open/high/low/close/money/vol；规则 day date=YYYYMMDD,time=0，分钟 date=19900101,time=HHMM，vol=volume_lots*100，money=amount。证据 results/history_real_adapter.json。

其他行为：
- 重复导入：duplicates=11，added/updated=0，DSB 不变。
- 旧窗口补入：added=17，累计 28 根，11 月数据保留（pruned=0）。
- 空窗口（2026-11-28 周六）：status=empty，fetched=0，missing=1，DSB sha 不变。
- 不可达旧窗口（1990）：翻 18 页后 status=empty，sha 不变（offset 分页无日期参数，见 D8）。
- 故障注入（第 2 页抛异常）：status=failed / eltdx.storage，DSB sha 前后一致，行数不变 → 失败不破坏正式文件。
- 1m→day 聚合对账（2026-11-30）：O/H/L/C 一致；vol 1,356,664.00 vs 1,356,664.32 lots；amount 1,392,568,658 vs 1,392,568,704（+46 元，3.3e-8）。11-27 amount 差 4 元。浮点求和差异，留痕不掩盖。证据 results/history_edges_recon.json。

### 2.5 未复权与权息配套
- adjust_mode=none，历史报告 adjustment="none"，DSB 内为未复权价。
- 除权除息日 2026-07-16（capital_changes 分类“除权除息”）：07-15 close 9.31 → 07-16 open 8.92/close 8.85，存在跳空，与“未复权价 + 独立因子表”一致。

## 3. F10 真实数据入库

### 3.1 真实上游与产品缺口
| 接口 | 返回 | 规模 |
| --- | --- | --- |
| f10.company_profile | raw={ErrorCode,ResultSets[{ColName×37,Content}]} | 1 行×37 列（发行信息，无公司名） |
| f10.finance_report | 2 个 ResultSet | 表0 109 行×55 列（rq 报告期）；表1 rtype=zcfzb、zqname=浦发银行 |
| f10.hot_topics | 表0 | 9 行×9 列（ztrq/ztmc/id/ztnr…） |
| f10.announcements | 表0 | 81 行×9 列（issue_date/title/url/rec_id…） |
| corporate.capital_changes | CapitalChangeBlock | 88 条，其中 category=1“除权除息”27 条 |
| corporate.adjustment_factors | AdjustmentFactorResponse | 27 条 (date,qfq_scale,qfq_offset,hfq_scale,hfq_offset) |

**缺口（D4）**：wtpy 内无真实 F10 采集器，也无 ResultSets/ColName → 业务列映射层（grep ResultSets|company_profile|hot_topics|announcements 在 wtpy/ 下 0 命中）；CLI 仅 sync（消费调用方 JSON）/backup/verify。本报告“真实入库”＝QA 侧按真实 ColName 生成标准文档（scripts/test_f10_e2e_real.py）→ 真实 CLI sync → SQLite；未用离线夹具冒充真实采集。

### 3.2 入库结果（SSE.600000）
| 数据集 | 首次 | 二次（幂等） | 行数 |
| --- | --- | --- | --- |
| profile | added 1 | duplicate 1 | 1 |
| financial | added 3 | duplicate 3 | 3 |
| theme | added 9 | duplicate 9 | 9 |
| announcement | added 5 | duplicate 5 | 5 |
| dividend | added 5 | duplicate 5 | 5 |
| adj_factor | added 8 | duplicate 8 | 8 |

```sql
SELECT security,theme_code,theme_name,content_hash,substr(payload_json,1,80) FROM f10_theme LIMIT 2;
-- SSE.600000|2817|跨境支付CIPS|34a6f084…|{"arec":4486,"bflag":1,"gld":3,"id":2817,...}
SELECT security,announcement_id,announce_date,substr(title,1,40),url,content_hash FROM f10_announcement LIMIT 2;
-- SSE.600000|600000_20261130_GGW2|20261130|上海浦东发展银行…优先股一期全部赎回及摘牌的公告|http://data.tdx.com.cn/…/GGW2.pdf|86bef409…
SELECT security,report_date,report_type,content_hash,length(payload_json) FROM f10_financial ORDER BY report_date DESC LIMIT 3;
-- SSE.600000|20260930|zcfzb|0f36d2f2…|987
SELECT security,ex_date,plan_key,content_hash FROM f10_dividend ORDER BY ex_date LIMIT 2;
-- SSE.600000|20000706|除权除息|1.5|0.0|0.0|0.0|3554ba33…
SELECT security,trade_date,factor,source_version FROM adj_factor ORDER BY trade_date LIMIT 3;
-- SSE.600000|20000706|1.0|eltdx:3.3.7
```
- raw JSON：raw/<dataset>/SSE_600000/<content_hash>.json（theme 9 个、announcement 5 个），文件名即 content_hash。
- 表结构节选：f10_theme(theme_id PK, security, theme_code, theme_name, payload_json, content_hash, source_version, fetched_ts, updated_ts, UNIQUE(security,theme_code))；adj_factor(security,trade_date PK, factor REAL, source_version, updated_ts)；f10_attachment(sha256 PK, rel_path, bytes, media_type, source_url, security, fetched_ts)。

### 3.3 附件
- 真实公告 PDF：HTTP 200，95,704 B，sha256 723464fadd4c3039c0eefa08d0635d32648287ce22956c5171e47927af13e07a，落盘 attachments/72/<sha>.pdf，文件 sha 与记录一致。
- sync --dataset attachment：added 1；重复导入 duplicate 1。
- verify --require-attachment-files：ok；删文件后 exit 3（attachment.files missing）；恢复后 ok。

### 3.4 备份 / 恢复 / 并发
- backup：126,976 B，sha256 dd2e5e4ffe8f0e3aaa6d3a871462c380d01e492fd6e5f23faa6e73f971e73a55。
- 只恢复 DB：verify exit 3（raw missing 23、attachment.files missing 1）；连 raw/、attachments/ 一起恢复 → ok。
- 单写：持 BEGIN IMMEDIATE 时第二个 sync --lock-timeout 0.1 → exit 3 / eltdx.storage / database is locked；同时只读连接可读（theme 9、adj 8）。
- load_adj_factors：adj_factor_series 返回 8 个日期/因子（20000706…20070718），feeder 被调用；库不存在返回 False；只读 mode=ro，不写库。

## 4. 对实时 Parser 的影响
- 本机无法跑真实实时主站（需主站配置，T09 覆盖），本报告不声称实时并发验收通过。
- 设计面证据：F10 为独立 SQLite（WAL），loader mode=ro+query_only；历史 CLI 只写 DSB 根下 his/、state/；F10 与历史不互写对方存储。
- 注意：import wtpy.apps.EltdxHistory 会因包级导入把 wtpy.apps.EltdxParser 带入 sys.modules，导入隔离不能作为证据，只能运行时验收（未做）。

## 5. 缺陷与限制
| 编号 | 状态 | 描述 |
| --- | --- | --- |
| D1 | 已修复（验收中） | 适配层按不存在的 full_code/start_date/end_date/page/page_size 调 BarApi.get，且把真实 KlineBar 直接喂 bar_to_wt_fields（缺 trade_date/bar_time/volume_hand）。15:31 复现，15:45 已不成立。 |
| D2 | 已修复 | run_cli 曾强制 --source-factory，真实 CLI 无法独立运行；现自动装配真实 client。 |
| D3 | 已修复 | has_more 曾用 len(bars)>=page_size 兜底、source_version=eltdx:unknown；现 oldest>=start_date、eltdx:3.3.7。 |
| D4 | 已关闭（T04 v2 复审） | 生产 CLI 已实现真实采集（profile/financial 三类/theme/announcement/dividend/adj_factor_event）+ 附件下载；§3 的 QA 文档构造器路径仅作历史证据保留。 |
| D5 | 已关闭（T04 v2 复审） | schema v2 用 adj_factor_event 保存 (qfq_scale, qfq_offset, hfq_scale, hfq_offset)；load_adj_factors 对非零 offset 抛 eltdx.adj(offset_not_representable)，精确复权走 load_final_his_bars 并与上游逐值一致（§9）。 |
| D6 | 开放（易误用） | 多个 --input 配单个 --dataset 会把该 dataset 强加给所有文档（QA 首次运行即踩到），CLI 无提示。 |
| D7 | 观察项 | 原生 WtDtHelper.on_log_output 用 utf-8 解码 GBK 日志，产生 “Exception ignored … UnicodeDecodeError” 噪声（非致命，T10 路径外）。 |
| D8 | 限制 | offset 分页无日期窗口：查 1990 年窗口需 18 页才判空，限速下代价线性增长。 |
| D9 | **开放**（T04 v2 复审） | v1-only 老库上 load_adj_factors 抛 eltdx.storage（缺少 adj_factor_event 表），而非 README 所述 eltdx.adj(legacy_single_factor)；legacy 检测分支不可达。 |
| D10 | **开放**（T04 v2 复审） | adj_factor_event raw JSON 仅在显式 --anchor-date/--start-date 时保存 anchor_date/start_date；默认采集无锚点信息，而锚点会改变 qfq 数值。 |

## 6. 未测项
- 实时 Parser 与 F10/历史任务真实并发（需主站；T09 范围）。
- 北交所、ETF、可转债；--allow-convertible-bond 路径。
- 盘中分钟增量、断点 --resume 跨进程续跑。
- 多进程同时写 F10、WAL checkpoint、崩溃恢复（仅验证单写互斥+只读并发）。
- >65535 根历史翻页边界。
- 复权因子与 DSB 前复权价的自动对账（只人工核对未复权跳空）。
- 附件内容与公告 PDF 语义一致性（只校验 sha/大小/路径）。

## 7. 证据索引
| 文件 | 内容 |
| --- | --- |
| outputs/eltdx/data/results/adapter_probe_final.json | 真实 bars API 签名/字段/分页/上限/空页 + 适配层 fetch |
| outputs/eltdx/data/results/history_real_adapter.json | 真实适配层 day/1m/5m 入库、对账、幂等、旧窗口保留、空窗口、故障原子性、CLI DSB |
| outputs/eltdx/data/results/history_edges_recon.json | 窗口边界、1m→day 聚合对账、未复权样本 |
| outputs/eltdx/data/results/history_core_real.json | QA 归一化 shim 下的 importer 核心（隔离“适配层 vs 核心”） |
| outputs/eltdx/data/results/f10_e2e_real_v2.json | F10 真实上游→sync→SQLite→附件→备份恢复→锁→loader |
| outputs/eltdx/data/results/f10_columns.json、f10_shapes.json | 真实 F10 ResultSets/ColName 形状 |
| outputs/eltdx/data/results/cli_nofactory.json、cli_factory.json | CLI 两条路径报告（DSB sha 相同） |
| outputs/eltdx/data/scripts/*.py | 可重跑脚本（probe_adapter_and_api / test_history_real_adapter / test_history_edges_recon / test_f10_e2e_real / test_history_failure / factory_real_client） |
| outputs/eltdx/data/dsb_realadapter/、dsb_cli_nofac/、dsb_cli_fac/ | DSB 产物（day b961a781…，1m 08cd6089…，5m 34b4a718…，CLI 93c8bea4…） |
| outputs/eltdx/data/f10_run2/ | F10 数据根（eltdx_f10.sqlite3 1c279e58…、raw/、attachments/） |
| outputs/eltdx/data/results/backups/f10-run2.sqlite3 | 备份（dd2e5e4f…，126,976 B） |

## 8. 复现命令
```
PYTHONPATH=outputs/eltdx/live/venv/Lib/site-packages .venv/Scripts/python.exe outputs/eltdx/data/scripts/probe_adapter_and_api.py
PYTHONPATH=outputs/eltdx/live/venv/Lib/site-packages .venv/Scripts/python.exe outputs/eltdx/data/scripts/test_history_real_adapter.py
PYTHONPATH=outputs/eltdx/live/venv/Lib/site-packages .venv/Scripts/python.exe outputs/eltdx/data/scripts/test_history_edges_recon.py
PYTHONPATH=outputs/eltdx/live/venv/Lib/site-packages .venv/Scripts/python.exe outputs/eltdx/data/scripts/test_f10_e2e_real.py
```

## 9. 复审：T04 真实 collector + schema v2（task-10 revision 5）

复审对象（当前工作树）：collector.py 61b55a5a6fc2128e / mapping.py 6de82d85e96add6d / store.py 11610f03a455b1f2 / models.py 08fd84d95d0f947a / EltdxDataLoader.py 77a9d2707e59f4d5 / EltdxConfig.py 4d6b01f766682730。证据：outputs/eltdx/data/results/t04_v2_collect.json、t04_v2_loader.json、t04_v2_loader_followup.json、t04_v2_verify.json、t04_v2_sync1/2.json；数据根 outputs/eltdx/data/t04_v2。

### 9.1 生产采集（非 QA 构造器）
```
python -m wtpy.apps.eltdx_f10.cli sync --codes SSE.600000 --root outputs/eltdx/data/t04_v2 \
  --download-attachments --attachment-host data.tdx.com.cn
# exit=0, added=466, duplicate=0, failed=0, source_version=3.3.7
```
| 数据集 | added | 行数 | raw JSON 文件 |
| --- | --- | --- | --- |
| profile | 1 | 1 | 1 |
| financial（zcfzb/lyb/xjllb） | 321 | 321 | 321 |
| theme | 9 | 9 | 9 |
| announcement | 81 | 81 | 81 |
| dividend（仅除权除息） | 27 | 27 | 27 |
| adj_factor_event（schema v2） | 27 | 27 | 27 |
| attachment | 19 | 19 | 19 个 PDF |

- schema_meta：schema_version=2、schema=eltdx.sqlite.v2、adj_factor_legacy=deprecated_single_factor、adj_factor_legacy_rows=0；v1 adj_factor 表 0 行（真实采集不写 v1）。
- adj_factor_event 样本：20000706 event_time=150000 qfq(0.11659267, -5.92497327) hfq(1.0, 0.15)；20260716 qfq(1.0, -0.42) hfq(8.5768683, 50.81771541)；27 条事件全部 hfq_offset≠0、qfq_offset≠0。
- 附件：requested 20 / saved 19 / failed 1（1 个 PDF 超 20MiB 上限被拒，并触发“每证券 20 个上限”warning）；抽样文件 sha256 与索引一致（723464fa…95704B、ba2e4214…75571B、7f82c4c6…79753B）。
- 幂等：第二次 sync → 466 duplicate、added/updated 0，各表行数不变。
- verify exit 0 ok；backup 1,720,320B sha256 3dd86f8cdf7a412c0f1e5741b77aeb72ad37661e2e72062cb78a6cd1295809c1（schema_version=2）；仅恢复 DB → exit 3（adj_factor_event.raw_json missing）；连 raw/、attachments/ 恢复 → ok。

### 9.2 非零 offset 不得进入 WT 单因子 loader
- load_adj_factors(SSE.600000) → EltdxAdjustmentError / eltdx.adj，reason=offset_not_representable，event_dates 27 条，tolerance=1e-12，feeder 未被调用。
- 缺失库 → eltdx.adj / no_database。
- 【新缺陷 D9】只含 v1 表的老库（outputs/eltdx/data/f10_run2）→ 抛 eltdx.storage“数据库缺少 adj_factor_event 表”，而非 README 所述 eltdx.adj(legacy_single_factor)：read_adj_factor_events 先于 legacy 检测失败，legacy 分支不可达。
- 【观察 D10】adj_factor_event raw JSON 仅在显式 --anchor-date/--start-date 时包含 anchor_date/start_date（默认采集不含）；补跑 --anchor-date 2026-11-30 --start-date 2020-01-01 后 raw 含两字段、事件 7 条、2026-07-16 qfq 变为 (1.0, -0.42)（默认锚点时为 (1.0, 0.0)），锚点显著影响 qfq，README 应限定“传入时才保存”。

### 9.3 load_final_his_bars 精确复权 vs 真实上游
| 场景 | 结果 |
| --- | --- |
| day 2026-06-01..11-30（124 根），qfq | 496 个 OHLC 值全部对照：max diff 0.00、mean 0.00、>0.01=0、>0.02=0、missing_dates=0 |
| day 同窗口，hfq | 同上：496 值 max diff 0.00 |
| day mode=none | 124 根直通（未复权 DSB 原值） |
| 1m qfq | EltdxAdjustmentError / eltdx.adj / reason=missing_bar_date（DSB date=19900101） |
| 1m mode=none | 240 根直通 |
| 公式抽样 | 20261130 hfq：10.23×8.5768683+50.8177154=138.56，与 DSB 读回一致；qfq 默认锚点下 2026-07-16 起 offset=0，近期价不变 |

文档边界：上游公式 price=round(raw*scale+offset, 2)，内部 float 偏移（如 0.6650000035762788）只在两位小数舍入后才与上游一致，因此文档边界 0.01–0.02 保留在验收口径中；本轮 SSE.600000 的 992 个对照值（qfq+hfq）实际差异 0.00，未触及该边界。

### 9.4 历史回归（复审）
- day 2026-11-16..11-30 新 root：CLI exit 0、fetched/stored 11、读回 11、上游 11、字段差异 0、DSB sha256 ada514e4256e4047…（与首轮一致）。
- 1m 20261130：240/240、差异 0（含 15:00）；5m：48/48、差异 0。
- 窗口边界与故障原子性保持：非交易日窗口 status=empty、DSB 不变；1990 窗口 18 页后 empty；注入第 2 页失败 sha 不变。
- 复用同一 DSB 目录重跑 day 窗口时读回 48 行 vs 上游 11 行属“旧数据保留 + 不剪枝”的预期行为（本次未改动 DSB 清理策略），不是回归。

### 9.5 复审结论
- D4、D5 关闭：生产 CLI 直接真实采集 6 个数据集 + 19 个附件；schema v2 事件表保存四元组；非零 offset 被 loader 拒绝并给出可诊断错误；精确复权通道与上游逐值一致。
- 新增 D9、D10 为开放项，均附最小复现。

