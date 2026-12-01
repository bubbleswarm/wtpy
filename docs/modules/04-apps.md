# 04 · 应用工具模块（apps/）

源码目录：`wtpy/apps/`，包含优化器、回测分析、换月规则与数据辅助工具。

## 优化器

- `WtCtaOptimizer.py`：多进程并行回测做参数寻优，按参数组分片，统计交易指标并汇总到 CSV；通过 `WtMsgQue` 发布 `OPT_START` / `OPT_STATE` / `OPT_STOP` 进度消息。
- `WtCtaGAOptimizer.py`、`WtHftOptimizer.py`：遗传算法与高频策略优化，子进程池方式运行，启动方式可由环境变量控制（见 GA/HFT 复审报告）。
- 这几处是 Python 3.14 改造的重点，历史问题与修复记录见 [../archive/python314-upgrade.md](../archive/python314-upgrade.md)。

## 回测分析

- `WtBtAnalyst.py`：读取回测产出的数据，计算回测指标并写出 Excel（`summary_analyze`）。
- `WtBtSnooper.py`（位于 `monitor/`）：回测结果复查/重采样工具。

## 其他工具

- `WtHotPicker.py`：主力合约换月规则辅助，支持抓取交易所页面或解析 datakit 的 `snapshot.csv`。
- `WtCCLoader.py`：合约文件加载工具。
- `datahelper/`：`DHFactory.createHelper(name)` 按名称创建数据辅助器，当前支持 `tushare`、`baostock`、`rqdata`、`tqsdk`；`db/MysqlHelper.py` 提供数据库访问。

`tools/StockToolkit.py` 是独立的股票工具脚本。

返回：[模块总览](README.md) · [文档索引](../README.md)
