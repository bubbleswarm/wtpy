# 策略挂载目录

仅在显式启用 `trading` profile 时使用。将策略文件放在此目录，并在项目根目录的 `.env` 中配置：

```dotenv
WTPY_STRATEGY_FILE=/opt/wtpy/strategy/strategy.py
WTPY_STRATEGY_CLASS=MyStrategy
WTPY_STRATEGY_KWARGS={"name":"demo","code":"CFFEX.IF.HOT","barCnt":50,"period":"m5"}
```

模板中的行情、交易通道和执行器默认均为禁用状态。启用前必须完成配置审查、回测和仿真验证。
