# T12 候选版本冻结清单（eltdx rc-20261201T0258）

冻结时间：2026-12-01T03:30+08:00｜冻结人：`eltdx-release`（T12 独立验收 owner）
结论对应报告：`docs/validation/eltdx/release/T12-acceptance-report.md`（Conditional Go）
任何一项变化都视为新候选，必须重新验收；不得以「只改一点」为由复用本清单。

## 1. 源码候选

| 项 | 值 |
| --- | --- |
| Git HEAD | `edd559160d09f40f3405e4c1818688b03a7da2f5`（2026-11-29 23:24:34 +0800，Upgrade to Python 3.14…） |
| 工作区 diff | `outputs/eltdx/release/t12-worktree-diff.patch`，SHA-256 `7d1666b80b1db84288c2d9d486b7b1e65a65cf8cc84b937188c79561c2ce78d8`，2802 行 |
| git status 快照 | `outputs/eltdx/release/t12-git-status.txt`（46 行，验收前后一致） |
| 源码 tar | `outputs/eltdx/release/wtpy-eltdx-t12-rc-src.tar.gz`，68,882,485 B，868 entries，SHA-256 `932e20c437c29baec6ab47cc653c5a9da5083fe4bce9a22696a5822190579a76` |
| tar 排除项 | `.git`、`.venv/`、`.venv-tqsdk314/`、`.pylibs*`、`.wheels/`、`.codebase-memory/`、`deploy/validation/`、`outputs/`、`pytest-of-*`、`.pytest_cache/`、`__pycache__/`、`*.pyc`、`pip-*`、`tmp*`（版本库/虚拟环境/既有 QA 产物，非源码） |
| QA 资产包 | `t12-qa-assets.tar.gz`，135,301 B，SHA-256 `8cdb29c2e38f75d132d2312a60b9443a13ff614ee32112e9b411a50d0662def2`（fixtures + harness + egress_smoke） |

ryzen 侧解包后关键源码哈希（与 Windows 工作区逐一相同）：

```
cb803deb6153f7599b9852f022612a746c50575d7407176ddf0a8c2dc33c58f9  wtpy/apps/eltdx_f10/cli.py
a58473f3f2b358b3fa3c7c2ec5ceb57cf5e41cf1e3299418dd3b241a5cc99e12  wtpy/apps/eltdx_f10/mapping.py
9721b161cd023c3be070d9d5ce81fd4ef336bab5453fcb84fa4e2c291d335a88  wtpy/apps/eltdx_f10/models.py
aa435ab5f3807559172eec0c53675f0b8e5d8b7b4cb3b4202ff0de2bb53ef80c  wtpy/apps/EltdxParser.py
```

## 2. 镜像候选（ryzen 原生重建，未复用任何旧镜像）

| 项 | 值 |
| --- | --- |
| 基线镜像 | `wtpy-base:eltdx-rc-20261201T0258` = `sha256:84b38e095a3c5684318c23dc2a2fef951c83ddfee6b469050e8368c8fca7fcf1`，832,098,674 B，created 2026-12-01T03:03:13.074421484+08:00 |
| 候选镜像 | `wtpy-eltdx:eltdx-rc-20261201T0258` = `sha256:e1cdbfa6902ea470ac1e311e8e0e24b7749f12bfc5d6734d9fa5b4e558eb0aa1`，840,184,737 B，created 2026-12-01T03:03:40.344749229+08:00 |
| 构建 | `docker build -f src/Dockerfile -t <base> src` → `BASE_EXIT=0`（73 s）；`docker build -f src/Dockerfile.eltdx --build-arg BASE_IMAGE=<base> -t <eltdx> src` → `ELTDX_EXIT=0`（24 s） |
| 基础镜像 pin | `python:3.14-slim-bookworm@sha256:e60ad028afdcdd14772a3d46decf0eaf616720f9102aeb4397a2045ff6718c3d`（Dockerfile 默认 ARG，未覆盖） |
| 共享层（两镜像前 4 层一致） | `sha256:606229031e76a82c486df00d2565c45a89bb848a4df0fb315d9c4c47b3682530`、`sha256:8647ee9f4546adefeec5b36d30ae15e22f0a18ca248bdb20352435f6a9ab6875`、`sha256:c269d92a8f16e20170005096ce7b825f565724f683128292121d7f56062fa713`、`sha256:3b1d3641b33803231dfb76c67f2a3a500d6d5b2e25f4c72bf232e5f8504f83` |
| 运行契约 | `User=10001:10001`、`Entrypoint=["python"]`、`Cmd=["/opt/wtpy/src/deploy/docker/verify_runtime.py"]`、`ExposedPorts=null`（无新增入站端口） |
| eltdx pin | `deploy/docker/constraints-eltdx.txt`：`eltdx==3.3.7 --hash=sha256:0f3f2f5e33833c4ba6313cacd4a962d968ab28a88d76ea6ab7a1bee04bbb08c0` |

## 3. 配置与数据候选

| 项 | 值 |
| --- | --- |
| 产品 datakit 配置 | `deploy/docker/config/datakit/dtcfg.eltdx.yaml`，md5 `12d412140f86fe4014bf008d932193d4`（股票口径 basefiles：stk_comms/stocks/holidays/stk_sessions） |
| 产品 eltdx 配置 | `deploy/docker/config/datakit/eltdx.yaml`，md5 `e544866f69937e588c3b1f73730961e1`（`enabled: false`、`codes: []`、`extras: {}`） |
| 数据根 | `WTPY_ELTDX_DATA_ROOT=/var/lib/wtpy/storage/eltdx`（位于既有 `market-data` 卷内，未新增卷） |
| QA 夹具 | `tests/fixtures/eltdx/quote_refresh_sample.json` SHA-256 `80fcdda6d7bd98610244b147acd84cb22f5ac9b7009cf8cf7d9e1ae7af9fb41c` |
| DSB 回放 harness（QA-only，含 QA_SESSION_DATE 补丁） | `dsb_replay_harness.py` SHA-256 `8c986c76155065c33a116af9104e3b1a920ba96c5b7e4941ba86b607e360a31d`（原始版 `c91d9ce9a282f5b1cf69e5a7026bbb6241cb6a9c9281e851cc38ba5b3e3bbaba`） |
| 7709 smoke | `egress_smoke.py` SHA-256 `b338abf36bcd5eab11ab1f99ca35fa2323b941d39805a0224bf75020fbfab445` |
| 读回探针 | `reader_probe.py` SHA-256 `eaab5fe0e0422acab88ac46d96235ea11ad5c5881f820cd567545647ddecdb32` |
| 验收脚本 | `run_t12_accept.sh` SHA-256 `25fa40c242b7a1faef34505fcfa613781a8fac17585eaec7725294d0c708ce59`；`run_t12_tail.sh` SHA-256 `44f80943e72fb5079741ed8710c1f58fc3f714f35bb8c77b134a8a88149b8b3a`；`run_t12_finish.sh` SHA-256 `b002d8d6ba95d971cae95577d53934cebf4660b590c218ae7b23e2fb43899d88` |

## 4. 冻结范围与失效条件

- 冻结内容：源码 tar + 两个镜像 ID + 两份配置 + QA 夹具/脚本哈希。
- 以下任一发生即失效，需重跑 T12 最小复核集并在 ryzen 重建镜像：源码任何改动（含测试/配置/文档契约）、`constraints*.txt` 变更、基础镜像 digest 变化、eltdx wheel 版本或哈希变化。
- 镜像未推送 registry：`RepoDigests` 为空，候选身份以本地 image ID（=config digest）+ 上述层 digest 记录；推送后需补记 registry digest 并视为同一候选的等价证明。
