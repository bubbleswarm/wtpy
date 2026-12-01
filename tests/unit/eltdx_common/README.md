# eltdx 公共契约单元测试

本目录是 T01 的离线单元测试，覆盖 wtpy/apps/EltdxCommon.py 与 wtpy/apps/EltdxConfig.py。

## 运行

    .venv/Scripts/python.exe -m pytest tests/unit/eltdx_common -q
    .venv/Scripts/python.exe -m pytest tests/unit/eltdx_common tests/abi tests/integration/offline -q

- **不安装 eltdx**，不访问真实主站，不联网；缺失/版本不符路径用假模块验证。
- 夹具来自 tests/fixtures/eltdx，哈希由 manifest.json 固定。

## 最近一次本地结果（2026-11-30）

| 命令 | 结果 |
| --- | --- |
| pytest tests/unit/eltdx_common -q | 220 passed |
| pytest tests/unit/eltdx_common tests/abi tests/integration/offline -q | 361 passed |

环境：Windows x64，CPython 3.14.6（仓库 .venv），pytest 9.2.0。无跳过、无 xfail。

## 覆盖边界

- 已覆盖：市场/代码、单位、时间、五档与 K 线槽位及 ABI 字段一致性、内容指纹、JSON/SHA-256、
  健康指标、依赖版本校验、配置三种形态、目录布局、schema/事务/只读连接/单写入者/备份恢复、
  复权仿射对与选行规则、WT 乘法通道可得性判定、v1->v2 迁移、事件表读取校验、
  夹具哈希与脱敏检查。
- 未覆盖（不属于离线契约测试）：真实 eltdx 安装与导入、真实主站连接、DSB 落盘、
  Docker 构建与容器停止时限；分别由 T08/T09/T10 验收。
