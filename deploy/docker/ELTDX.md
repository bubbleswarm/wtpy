# eltdx 镜像与 datakit 启动器（T05）

本文件说明 eltdx 变体镜像怎么构建、怎么保持"默认关闭"、怎么启用、怎么回滚，以及
T05 交付了哪些离线证据。**T05 只交付构建配置、启动器和离线/静态测试；实际镜像构建
与容器内验收属于 T08**（见 docs/plans/eltdx-integration-implementation-plan.md）。
接口字段、单位、时间、错误码与配置键以 docs/plans/eltdx-interface-contract.md 为准，
本文件不重新定义任何契约内容。

## 1. 新增文件

| 文件 | 作用 |
| --- | --- |
| Dockerfile.eltdx | 在基线镜像之上只加 eltdx 一个 wheel，仍是非 root、同一 ENTRYPOINT |
| compose.eltdx.yaml | 独立 compose 文件，只声明 datakit，复用既有命名卷，不新增入站端口 |
| deploy/docker/constraints-eltdx.txt | eltdx 单行 hash 锁（版本 + wheel SHA-256），build time 强制校验 |
| deploy/docker/config/datakit/eltdx.yaml | 默认 enabled: false 的接入配置，随配置目录只读挂载 |
| deploy/docker/config/datakit/dtcfg.eltdx.yaml | datakit 股票口径配置（stk_comms/stocks/stk_sessions），只给 eltdx 容器用 |
| deploy/docker/run_datakit.py | 启动器：默认不导入 eltdx；显式启用时注册；finally 内释放 |
| deploy/docker/verify_runtime.py | 自检新增 eltdx 版本、导入、native ldd、pip check（未安装时不输出该块） |
| tests/docker_runtime/eltdx_* | 离线回归：默认关闭、配置错误、挂载、退出与镜像/自检契约 |

基线文件 compose.yaml 与 deploy/docker/README.md **未修改**：eltdx 走独立文件，
两个 compose 文件是互斥的替代方案，不是叠加。

## 2. 构建顺序

基线镜像必须先建，Dockerfile.eltdx 是在它之上的一层：

    docker build -t wtpy:0.9.9.3-py314 .
    docker build -f Dockerfile.eltdx -t wtpy-eltdx:0.9.9.3-py314 .

构建期强制的三件事：

1. pip 以 --require-hashes 安装，wheel 的 SHA-256 必须等于 constraints-eltdx.txt
   记录的摘要；替换或重传的发行版进不来；
2. --only-binary=:all:，镜像内没有 Rust 工具链，也不会落到 sdist；
3. 同一层内 ldd 每个 eltdx 扩展 .so 并要求没有 "not found"，同时 pip check 必须干净。

eltdx 3.3.7 提供 cp310-abi3 manylinux wheel，CPython 3.14 直接加载同一个 wheel；
http / mcp extras 一律不装（契约第一节禁止启用）。

## 3. 默认关闭（基线不变）

- 配置文件默认 enabled: false。启动器在 enabled=false 时**不导入 eltdx、不创建
  TdxClient**，直接按基线路径初始化并运行 WtDtEngine。
- 配置文件缺失时同样保持关闭，只在日志里说明一次。
- 基线镜像（wtpy:0.9.9.3-py314）根本没有 eltdx；启动器与自检都不要求它存在。
- 自检在未安装 eltdx 时**不输出** eltdx 字段，基线镜像的报告与退出码与本次改动前
  完全一致（tests/docker_runtime/eltdx_* 有此回归）。

### 3.1 股票口径 basefiles

eltdx 接的是沪深 A 股/ETF，所以 eltdx 容器读 dtcfg.eltdx.yaml 而不是 dtcfg.yaml：
basefiles 指向 stk_comms.json / stocks.json / holidays.json / stk_sessions.json。
用期货口径（commodities/contracts/sessions）时 WtDataStorage 不落任何 tick/bar
（T08 DSB 重放实测 D-3，见 docs/validation/eltdx/docker/T08-report.md）；除 basefiles
外其余段落（broadcaster/shmcaster/parsers/statemonitor/writer 及其路径）与 dtcfg.yaml
逐字一致。基线 dtcfg.yaml 保持期货口径不变，compose.yaml 不受影响。

## 4. 启用 eltdx

只改配置文件，不改 compose、不改镜像 ENV：

    deploy/docker/config/datakit/eltdx.yaml
        enabled: true
        codes: ["SSE.600000", "SZSE.000001"]

启用前必须确认：镜像是 Dockerfile.eltdx 构建的 eltdx 标签；主机能出网访问行情主站
7709；codes 只写带市场写法（裸六位会被契约拒绝）。配置键与取值范围见契约第十节，
本文件不复制默认值表。

可选环境变量（都有默认值，正常部署不需要动）：

| 变量 | 默认 | 说明 |
| --- | --- | --- |
| WTPY_ELTDX_CONFIG | /etc/wtpy/datakit/eltdx.yaml | 配置文档位置 |
| WTPY_ELTDX_PARSER_ID | eltdx | 多 parser 文档里要定位的块 |
| WTPY_ELTDX_ENABLED | 未设置 | 0/false 强制关闭；1/true 让"文档缺失"变成启动错误 |
| WTPY_ELTDX_DATA_ROOT | compose 设为 /var/lib/wtpy/storage/eltdx | F10/SQLite 数据根（契约第十三节） |

WTPY_ELTDX_ENABLED=1 而文档不存在时启动器直接退出（错误信息带 [eltdx.config]）；
文档 enabled=false 而强制 1 时仍然不启用——结束条件以文档为准，避免"环境变量偷偷
打开一个没有配置的连接"。

## 5. 挂载与网络

- 配置：./deploy/docker/config/datakit 只读挂到 /etc/wtpy/datakit；eltdx.yaml 就在
  这个目录里，不需要额外挂载点；
- demos/common 与配置目录保持**兄弟挂载**（只读父挂载内再套子挂载会被 runc 拒绝）；
- 数据：datakit-data、runtime-data、market-data 复用 compose.yaml 的既有命名卷，
  **没有新增卷**；F10/SQLite 根目录是 /var/lib/wtpy/storage/eltdx，即 market-data 卷内的
  子目录——该卷已由基线镜像创建并 chown 到 10001，写入权限直接沿用；
- 网络：**不新增任何入站端口**，也没有新的 EXPOSE；启用 eltdx 时只需要出网到 7709。

## 6. 停止与释放

- compose.eltdx.yaml 的 datakit 用 stop_grace_period: 25s；
- 启动器在 finally 里按 disconnect() -> release() 依次释放，每步 10 秒上限，总预算
  25 秒；超时则记录日志并以非零码硬退出，保证 docker stop 不会被挂住的 worker 拖住；
- 释放步骤幂等、失败不吞：异常会写日志并让退出码非零，便于 T08/T09 直接观测。

## 7. 自检（verify_runtime.py）

默认命令仍是自检。装了 eltdx 时报告多一个 eltdx 块：

    python /opt/wtpy/src/deploy/docker/verify_runtime.py
    {
      "status": "ok",
      ...
      "eltdx": {
        "version": "3.3.7",
        "version_pin": "3.3.7",
        "module": "/usr/local/lib/python3.14/site-packages/eltdx",
        "native_libraries": ["eltdx._eltdx.abi3.so"],
        "pip_check": "ok"
      }
    }

检查内容：分发版本必须等于冻结的 3.3.7（不匹配要求重建镜像，不允许容器内升级）；
包必须可导入；wheel 必须带 native 扩展且每个 .so 通过 ldd 无 "not found"；
pip check 必须无冲突。全部离线，不联网。

## 8. 离线回归（T05 可执行部分）

在仓库根目录运行（不需要 Docker，也不联网）：

    .venv/Scripts/python.exe -m pytest tests/docker_runtime -q

覆盖：启动器默认关闭、缺失文档、强制开关的三种取值、启用路径的注册顺序、依赖缺失
的可执行提示、disconnect/release 的调用顺序与超时边界、退出码、配置文件契约、
Dockerfile.eltdx 与 compose.eltdx.yaml 的静态契约、自检 eltdx 分支与版本 pin 漂移。

## 9. 回滚

    docker compose -f compose.eltdx.yaml down
    docker compose up -d datakit          # 回到基线镜像与基线配置

基线镜像与基线配置从未被改动，回滚只是换回 compose.yaml；F10 数据在 market-data
卷内，回滚不会动它，重新启用时数据还在。若只想临时关闭实时接入，把 eltdx.yaml 改回
enabled: false 后重启 datakit 即可，不需要换镜像。

## 10. 未验证边界（T05 明确不做）

1. 实际镜像构建、wheel 选择、容器内 ldd/pip check 与 WT ABI —— T08；
2. network=none 下的离线行为、受控 egress 下 7709 连通 —— T08/T09；
3. 真实行情字段逐项对照、五档与量额一致性 —— T09；
4. 25 秒停止目标在真实负载下的表现 —— T08/T09 用实际容器记录。

以上任何一项在没有对应验收记录前，都不得表述为"已通过"。
