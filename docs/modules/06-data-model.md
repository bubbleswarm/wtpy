# 06 · 数据模型与公共工具

## 结构体与 numpy 容器

- `wtpy/WtCoreDefs.py`：`ctypes` 结构定义（`WTSBarStruct`、`WTSTickStruct`、`WTSOrdQueStruct`、`WTSOrdDtlStruct`、`WTSTransStruct` 等）、`EngineType` 以及回调/事件常量。这些定义是 Python 与 C++ 之间的 ABI 契约。
- `wtpy/WtDataDefs.py`：`WtNpKline`、`WtNpTicks`、`WtNpOrdQueues`、`WtNpOrdDetails`、`WtNpTransactions` 等 numpy 容器包装；v0.9.9 起用 numpy ndarray 替代旧容器，读写性能大幅提升。

## 代码与基础信息工具

- `CodeHelper.py`：标准合约代码解析（如 CFFEX.T2109 与期权代码），提取交易所、品种、期权标识。
- `ProductMgr.py` / `ProductInfo`：品种属性（乘数、最小变动价位、保证金等），从配置加载。
- `ContractMgr.py` / `ContractInfo`：合约属性、上市/到期日、期权行权价与保证金率，支持 JSON / YAML 与编码探测。
- `SessionMgr.py` / `SessionInfo`：交易时段模板，处理集合竞价、多个交易节与跨日偏移。
- `WtUtilDefs.py`：`singleton` 等通用工具；`WtMsgQue.py`：模块间消息发布/订阅。

这些对象被引擎和 Context 共同使用，是策略读取品种/合约/时间的统一来源。

返回：[模块总览](README.md) · [文档索引](../README.md)
