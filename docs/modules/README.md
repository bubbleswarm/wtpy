# 模块总览：功能与实现方式

wtpy 是 WonderTrader C++ 框架的 Python 适配层。代码按下面几层组织，本目录逐层说明：

```text
策略/业务层   StrategyDefs（策略基类） + CtaContext / HftContext / SelContext（策略上下文）
引擎层        WtEngine（实盘） / WtBtEngine（回测） / WtDtEngine（数据组件 datakit）
原生对接层    wtpy/wrapper/*.py --ctypes--> wtpy/wrapper/{x64,x86,linux}/ 下的 .dll/.so（C++ v0.9.9）
数据模型层    WtCoreDefs / WtDataDefs / CodeHelper / ProductMgr / ContractMgr / SessionMgr
外围           apps/（工具） monitor/（Web 监控） deploy/ demos/ tests/
```

## 文档清单

| 文档 | 覆盖内容 |
| --- | --- |
| [01-core-engine.md](01-core-engine.md) | 三个引擎的职责、初始化流程与配置提交机制 |
| [02-strategy-and-context.md](02-strategy-and-context.md) | 策略基类生命周期、Context 接口与扩展点 |
| [03-native-wrapper.md](03-native-wrapper.md) | ctypes 对接、动态库选择、回调注册与平台适配 |
| [04-apps.md](04-apps.md) | 优化器、回测分析、换月规则、数据辅助模块 |
| [05-monitor.md](05-monitor.md) | FastAPI 监控服务、WebSocket 推送、进程守护 |
| [06-data-model.md](06-data-model.md) | 数据结构、代码/合约/品种/交易时段工具 |
| [07-project-layout.md](07-project-layout.md) | 目录全景、部署/示例/测试的组织方式 |

返回：[文档索引](../README.md)
