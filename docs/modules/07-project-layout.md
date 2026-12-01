# 07 · 目录全景

| 目录 | 内容 |
| --- | --- |
| `wtpy/` | 包源码：核心引擎、Context、数据模型，`apps/`、`wrapper/`、`monitor/` 三个子包 |
| `demos/` | 各组件示例与示例策略（DualThrust），入口见 [demos/README.md](../../demos/README.md) |
| `deploy/docker/` | Docker/Compose 部署与运行自检，见 [README.md](../../deploy/docker/README.md) |
| `deploy/validation/` | ryzen 主机的隔离验收方案与脚本，见 [README.md](../../deploy/validation/README.md) |
| `tests/` | 88 个 Python 测试文件，按 abi / analytics / datahelper / docker_runtime / integration / monitor / optimizer 等分组 |
| `docs/` | 本文档索引、模块说明、改造计划，以及 Python 3.14 升级专项报告 |
| `tools/` | 独立工具脚本（`StockToolkit.py`） |

根目录还有安装与构建脚本：`setup.py`、`setup.cfg`、`requirements.txt`、`requirements-test.txt`、`Dockerfile`、`compose.yaml`、`run.sh`、`build.bat`。

离线集成测试的入口和结构见 [../../tests/integration/README.md](../../tests/integration/README.md)。

返回：[模块总览](README.md) · [文档索引](../README.md)
