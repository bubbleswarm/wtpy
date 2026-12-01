# eltdx 脱敏测试夹具

本目录是 T01 冻结的离线夹具集合：**全部为人工构造的脱敏数据**，不含账号、凭证、
cookie、主站地址或真实用户数据，测试运行时不会访问真实主站。

| 文件 | 类别 | 用途 |
| --- | --- | --- |
| quote_refresh_sample.json | 实时 | 订阅推送 QuoteRefreshRecord：五档、同秒不同内容、精确重复、停牌零值 |
| quote_snapshot_sample.json | 实时 | 批量快照 QuoteSnapshot：只有买一/卖一，字段名 pre_close_price |
| bars_sample.json | 历史 | 1m/5m/day 上游 K 线，含 start/end 与冻结的 WT 期望字段 |
| f10_profile_sample.json | F10 | 公司资料 |
| f10_financial_sample.json | F10 | 财务摘要 |
| f10_dividend_sample.json | F10 | 分红权息 |
| f10_theme_sample.json | F10 | 题材 |
| f10_announcement_sample.json | F10 | 公告与附件引用 |
| f10_attachment_index_sample.json | F10 | 附件 SHA-256 索引 |
| adj_factor_sample.json | 因子 | v1 遗留单因子表（已弃用，manifest 标记 legacy） |
| adj_factor_event_sample.json | 因子 | 复权事件四元组：纯送转 offset=0 可表达；现金分红 offset!=0 必须拒绝 |

## 约定

1. 字段名对齐上游固定提交 b6ed3ea30f4d4cb48535672f72102bae10429931 的文档；
   上游量字段单位为「手」，成交额为「元」，WT 侧按一手 100 股/份换算（可转债需显式开启）。
2. manifest.json 记录每个文件的 SHA-256，测试会校验哈希，修改夹具必须同步更新清单。
3. 夹具中的 URL 使用 example.invalid 保留域，任何自动访问都是缺陷。
