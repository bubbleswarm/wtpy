# 03 · C++ 原生对接层

源码目录：`wtpy/wrapper/`。这一层把 Python 调用翻译成 C API，并把底层回调分发到 Python 策略。

## 平台适配

`PlatformHelper.py` 决定加载哪个原生库：

- Windows 64 位 → `x64/模块名.dll`，32 位 → `x86/模块名.dll`；Linux → `linux/lib模块名.so`。
- `auto_encode()` 处理 Windows GBK / 其他平台 UTF-8 的编码差异。

原生库随项目分发在 `wtpy/wrapper/{x64,x86,linux}/`（CTP、XTP、Femas 等 parser/trader 以及各 Porter），对应 WonderTrader v0.9.9。

## 主要 wrapper

| 文件 | 加载的原生模块 | 用途 |
| --- | --- | --- |
| `WtWrapper.py` | WtPorter | 实盘交易引擎 C 接口，单例，注册大量策略/引擎回调 |
| `WtBtWrapper.py` | WtBtPorter | 回测引擎接口 |
| `WtDtWrapper.py` | WtDtPorter | 数据组件（datakit）接口 |
| `WtDtServoApi.py` / `WtDtHelper.py` | WtDtServo / WtDtHelper | 读取落地数据、外部数据格式转换 |
| `WtExecApi.py` | WtExecMon | 独立执行模块对接 |
| `WtMQWrapper.py` | WtMsgQue | 消息队列发布/订阅 |
| `ContractLoader.py`、`TraderDumper.py` | 对应工具库 | 合约加载、交易记录导出 |

## 实现方式

- 用 `ctypes.cdll.LoadLibrary` 加载动态库，再逐个声明 `restype` / `argtypes`，把结构体指针、回调函数指针传给 C++。
- 结构体（`WTSBarStruct`、`WTSTickStruct`、委托/成交结构等）定义在 `WtCoreDefs.py`，必须与原生的内存布局严格一致。
- `WtDataDefs.py` 提供 numpy 视图包装，数据在 C++ 与 Python 之间尽量零拷贝。
- 回调常量同样集中在 `WtCoreDefs.py`（如 `CB_STRATEGY_BAR`、`EVENT_SESSION_BEGIN`）。

ABI 一致性、Python 3.14 下的适配与验证证据见 [../archive/python314-upgrade.md](../archive/python314-upgrade.md)。

返回：[模块总览](README.md) · [文档索引](../README.md)
