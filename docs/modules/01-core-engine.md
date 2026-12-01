# 01 · 核心引擎层

源码：`wtpy/WtEngine.py`、`wtpy/WtBtEngine.py`、`wtpy/WtDtEngine.py`。
三者都用 `@singleton` 装饰，一个进程内只保留一个实例。

## WtEngine — 实盘交易引擎

- 构造参数：`eType`（`EngineType.ET_CTA` / `ET_HFT` / `ET_SEL`）、`logCfg`、`genDir`、`bDumpCfg`。
- 内部持有一个 `WtWrapper` 作为 C++ 接口转换器，并分别维护 CTA / SEL / HFT 的策略 Context 映射表。
- 配置项写入 `__config__`，经 `commit_config` 之类的提交动作后才下发给底层；`bDumpCfg` 决定是否把最终配置落盘。
- 扩展点：外接行情 parser、外接执行器、扩展历史数据加载器、指标输出器（`BaseIndexWriter`）、数据上报器（`BaseDataReporter`）。
- `is_backtest = False`，策略 Context 通过该标记区分实盘与回测行为。

## WtBtEngine — 回测引擎

- 构造参数：`eType`、`logCfg`（文件或配置字符串，由 `isFile` 决定）、`bDumpCfg`、`outDir`（默认 `./outputs_bt`）。
- 初始化时按引擎类型调用 `WtBtWrapper.initialize_cta/hft/sel`；所有回测数据写到 `outDir`。
- `is_backtest = True`；同样支持外接历史数据加载器与指标输出器。
- 回测结果的分析由 `apps/WtBtAnalyst.py`、`apps/WtBtSnooper.py` 完成，见 [04-apps.md](04-apps.md)。

## WtDtEngine — 数据组件

- 对接 datakit：`initialize`（配置文件）或 `init_with_config`（字典直接转 JSON），`run(bAsync=False)` 启动。
- 维护扩展 parser 与扩展数据 dumper 表，支持把外部行情推入底层（`push_quote_from_extended_parser`）。

## 共同机制

- Python 侧负责**组装配置、注册策略与扩展模块**；C++ 侧负责行情、撮合、下单、定时调度。
- 底层通过 ctypes 回调进入 Python（策略事件、行情事件、委托回报等），回调常量定义在 `WtCoreDefs.py`。
- 引擎是薄封装，真正的状态与性能路径在 `wrapper/` 与原生库中，见 [03-native-wrapper.md](03-native-wrapper.md)。

返回：[模块总览](README.md) · [文档索引](../README.md)
