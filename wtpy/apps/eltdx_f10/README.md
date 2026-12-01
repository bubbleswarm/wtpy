# eltdx_f10：生产 F10 采集与本地库

真实数据源（eltdx 3.3.7 固定版本）→ 业务映射 → T04 冻结 SQLite schema。
所有真实接口调用只发生在 CLI/定时任务中，**不得**放进实时 Parser 回调。

## 数据来源与映射

| 数据集 | 上游接口 | 业务键 | 关键映射 |
| --- | --- | --- | --- |
| profile | `f10.stock_info(code)` + `f10.company_profile(code, section="8")` | `security` | 名称取 stock_info `T003`，payload 保留两份原始列/行 |
| financial | `f10.finance_report(code, report_type=zcfzb/lyb/xjllb)` | `(security, report_date, report_type)` | `rq`→report_date；第二结果集 `rtype`/`nhytype`/`zqname` 进 payload |
| theme | `f10.hot_topics(code)` | `(security, theme_code)` | `id`→theme_code、`ztmc`→theme_name |
| announcement | `f10.announcements(code)` | `(security, announcement_id)` | `rec_id`→announcement_id、`issue_date`→announce_date、`url` |
| dividend | `corporate.capital_changes(code)` | `(security, ex_date, plan_key)` | 只取 `category==1`（除权除息），c1..c4 为每十股口径 |
| adj_factor_event（schema v2） | `corporate.adjustment_factors(code)` | `(security, event_date)` | 前/后复权 `scale+offset` 四元组 + `event_time`；不写已弃用的 v1 `adj_factor` |

中文标签只在运行时向已安装的 eltdx（`eltdx.f10.fields.field_labels_for`）询问，
拿不到就保留原生列名；payload 始终保存 `columns` + `fields`（或 `row`），可离线审计。

## CLI

```bash
# 真实采集（默认）：五个 F10 数据集 + 三种财务报表 + adj_factor_event 四元组
python -m wtpy.apps.eltdx_f10.cli sync --codes SSE.600000 [,SZSE.000001] \
    [--dataset financial|adj_factor_event] [--client-timeout 8] \
    [--source-version 3.3.7] [--anchor-date YYYY-MM-DD] [--start-date YYYY-MM-DD]

# 离线补数（旧入口保留）
python -m wtpy.apps.eltdx_f10.cli sync --input tests/fixtures/eltdx/f10_profile_sample.json

# 校验 / 备份 / 恢复
python -m wtpy.apps.eltdx_f10.cli verify [--require-attachment-files]
python -m wtpy.apps.eltdx_f10.cli backup [--destination PATH] [--overwrite]
python -m wtpy.apps.eltdx_f10.cli backup --restore BACKUP --force-restore
```

`source_version` 默认取已安装 eltdx 的包 metadata，读不到退回 T01 pin。
单写入者锁：第二个 writer 快速失败（`eltdx.writer_busy`，退出码 2）。

## 附件

公告附件默认**不下载**。启用必须同时给出 host 白名单：

```bash
python -m wtpy.apps.eltdx_f10.cli sync --codes SSE.600000 \
    --download-attachments --attachment-host data.tdx.com.cn \
    --attachment-max-bytes 20971520 --attachment-timeout 10 \
    --attachment-max-per-security 20
```

约束：仅 http/https、拒绝 userinfo、仅白名单 host、不跟随重定向、Content-Length
与流式读取双重大小限制、超时；落盘按 SHA-256 内容寻址，索引行写入 `f10_attachment`。

## 复权因子（schema v2）

上游 `adjustment_factors` 是前/后复权的仿射四元组
（`qfq_scale`/`qfq_offset`/`hfq_scale`/`hfq_offset`，价格 = round(raw*scale+offset,2)）。
真实 `sync` 把四元组写入 `adj_factor_event`；v1 `adj_factor` 单因子表只保留读旧数据，
不再写入真实采集。

**锚点（anchor_date / start_date）持久化规则**（锚点会改变 qfq，必须可审计）：

1. 优先级固定为：显式 `--anchor-date/--start-date` > 上游 `AdjustmentFactorResponse`
   自带的 `anchor_date/start_date` > `null`；
2. 每条事件的 raw JSON 始终带 `anchor_date`、`start_date`、`anchor_source`、
   `start_source`（`explicit`/`upstream`/`none`）与 `anchor_rule`，缺值记 `null`，
   **绝不编造日期**；
3. `anchor_source`/`start_source` 随内容哈希一起入库，重复采集同一来源是 duplicate，
   改变显式锚点会得到新的 content_hash（updated）。

`EltdxDataLoader.load_adj_factors` 是 WT 原生乘法因子通道：只读事件表，且只有
**全部 `hfq_offset=0` 且非空**的事件集才喂 feeder；非零 offset、空事件、只有 v1
遗留行都会抛 `EltdxAdjustmentError(eltdx.adj)`，绝不 scale-only、不静默降级。
精确复权走 `EltdxDataLoader.load_final_his_bars(stdCode, period, feeder)`：读未复权
DSB，按 `adjust_mode`（none/qfq/hfq，默认 none，可用 `from_config` 绑定）用
`coefficients_for_bar` + `adjusted_price` 只改 OHLC，不回写 DSB；分钟线因为 DSB 的
date 是 19900101 基准，qfq/hfq 会显式报 `missing_bar_date`。

## 测试

```bash
python -m pytest tests/integration/eltdx_f10 -q
```

真实形状替身见 `tests/integration/eltdx_f10/_f10_fakes.py`，列名/行值取自 T10 探针
证据 `outputs/eltdx/data/results/f10_columns.json`；测试不联网、不导入 eltdx。
