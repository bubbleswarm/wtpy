# 02 · 策略基类与运行上下文

源码：`wtpy/StrategyDefs.py`、`wtpy/CtaContext.py`、`wtpy/HftContext.py`、`wtpy/SelContext.py`。

## 策略基类

`BaseCtaStrategy` / `BaseHftStrategy` / `BaseSelStrategy` 定义生命周期回调，用户策略继承后按需覆写：

- `on_init(context)`：启动初始化，加载自定义数据。
- `on_session_begin(context, curTDate)` / `on_session_end(context, curTDate)`：交易日开始/结束。
- `on_calculate(context)` / `on_calculate_done(context)`：K 线闭合时的核心计算。
- CTA 还有 `on_tick`、`on_bar` 等；HFT 增加委托、成交、订单队列、逐笔成交等事件回调。

## Context：策略唯一入口

`CtaContext` 的类注释明确说明：策略所有接口都通过 Context 调用，分三类——时间接口、数据接口、下单接口，方法名统一为 `stra_xxx`。

- 持有策略对象、wrapper、策略 ID、引擎引用，以及 K 线缓存与 tick 中转缓存。
- `__alias__()` 提供短别名（`get_bars`、`enter_long`、`stra_get_fund_data` 等），方便策略书写。
- K 线/ tick 数据以 `WtNpKline` / `WtNpTicks` 等 numpy 容器返回，避免逐条转换，见 [06-data-model.md](06-data-model.md)。
- `is_backtest` 属性透传引擎标记，策略可据此切换行为。

HFT、SEL 的 Context 结构类似，分别对应高频与选股引擎，事件粒度不同。

## 扩展点

- `ExtToolDefs.py`：`BaseIndexWriter`（指标输出）、`BaseDataReporter`（数据上报）。
- `ExtModuleDefs.py`：`BaseExtParser`、`BaseExtExecuter`、`BaseExtDataLoader`、`BaseExtDataDumper` 等外接模块接口。
- `WtUtilDefs.py`：`singleton` 装饰器等通用工具。

上手示例见 `demos/cta_step_by_step`、`demos/DualThrust` 与 [demos/README.md](../../demos/README.md)。

返回：[模块总览](README.md) · [文档索引](../README.md)
