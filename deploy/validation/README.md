# ryzen 隔离部署验收（deploy/validation）

本目录是 **ryzen 主机上 wtpy Docker 部署的隔离验收方案与脚本**。所有远程命令、构建、部署和验收由
`ryzen-deployment` 代理执行；本目录是唯一允许写入的项目路径，其余项目文件只读。

> 当前阶段（主代理已明确）：**只做环境核查与验收脚本准备**，不拉取中间代码、不启动部署。
> 脚本已就绪，等源码集成 + Docker 改造完成后由主代理通知执行。

## 1. 环境事实（2026-11-29 只读复核，Tabby session `01d90836-099f-43d9-baba-4d2c538fd41d`）

| 项目 | 实测值 |
| --- | --- |
| 会话 | title `ryzen`，`SSHTabComponent`，`sshConnected: true`，profile `ssh:custom:ryzen:67e51382-...`；**无需新建** |
| 主机名 / 内核 | `ryzen` / `Linux 6.8.0-151-generic #151-Ubuntu SMP x86_64` |
| 发行版 | Ubuntu 24.04.5 LTS (Noble Numbat)，VERSION_ID 24.04 |
| 登录用户 | `uid=1000(ubuntu)`，groups: `ubuntu adm cdrom sudo dip plugdev lxd` |
| CPU / 内存 | 8 核 / 13 GiB total，已用 4.3 GiB，可用 9.3 GiB |
| 磁盘 | `/dev/mapper/ubuntu--vg-ubuntu--lv` 1.9 TiB，已用 479 GiB，可用 1.3 TiB (27%) |
| Docker CLI | 可用 |
| Docker Compose | **v5.8.0（插件）**，离线可用（`config` 不需要 daemon） |
| Docker daemon | **不可访问**（见阻塞 B1） |
| 宿主 Python | 3.12.3（`/usr/bin/python3.12`）；**无 python3.14** |
| 编译器 | **无 gcc**（`Command 'gcc' not found`），源码编译 CPython 3.14 不可行 |
| mamba | `/home/ubuntu/wt-linux-verify/bin/micromamba` 2.10.0，base env `/home/ubuntu/.local/share/mamba` |
| 外网 | `pypi.org:443` OK（HTTP 200），`conda.anaconda.org` 200 |
| 既有目录 | `~/wt-linux-verify`（C++ 构建，勿复用）；`~/wt-validation` **不存在**（本方案新建） |
| 已占用端口 | 22, 222, 2080, 3000, 5000, 5672, 5678, 6379, 8089, **8099(loopback, 生产监控)**, 9000, 9001, 15672, 30970, 10809-10813 |
| 空闲端口（本方案用） | 18099 / 18098 / 15005 |

Docker socket 事实：`srw-rw---- root:docker /var/run/docker.sock`，`getent group docker` → `docker:x:988:`
（**成员列表为空**），即 `ubuntu` **不在 docker 组**。

## 2. 阻塞（须由主代理/用户侧解决，代理不自行提权）

**B0 — 控制通道丢失（2026-11-29 宿主重启后；当日已自行恢复，无需用户操作）**

现象：宿主重启后 dsh 的 Tabby MCP 客户端报 `mcp-client(tabby): server is disconnected`；开发机无 SSH 私钥
（`ssh -o BatchMode=yes ubuntu@192.168.2.198` → `Permission denied (publickey,password)`，用 BatchMode 避免触发口令提示）。

恢复动作（未重启宿主、未索取密码、未改任何权限）：

1. 确认 Tabby 桌面端在运行且其内置 MCP 服务在线：`GET http://127.0.0.1:3001/health` →
   `{"status":"ok","server":"Tabby MCP","version":"1.8.0","transport":"dual"}`（另有 `/mcp` streamable HTTP 与 `/sse`）。
2. 新增 [tools/tabby_mcp.py](tools/tabby_mcp.py) + [tools/tabby_exec.py](tools/tabby_exec.py)：直接以 JSON-RPC 连该本地 MCP 服务，
   完成 `initialize` / `notifications/initialized` / `tools/call`，绕过 dsh 侧断开的客户端。
3. 会话在重启后换新 id：旧 `01d90836-…` → 新 `cefff3a3-2c3c-4e28-a0ec-34bbd443d76f`（标题 `ryzen`，`sshConnected:true`），
   用 `get_session_list` 重新取得，未新建 profile。
4. 只读复核脚本固化为 [tools/ryzen_env_probe.sh](tools/ryzen_env_probe.sh) 与 [tools/ryzen_docker_probe.sh](tools/ryzen_docker_probe.sh)，
   通过 `tabby_exec.py --command-file` 执行，避免多层引号转义。

结论：dsh 的 Tabby MCP 客户端仍未挂载工具，但**远程通道可用**（直接走 Tabby 内置 MCP）；若后续要恢复 dsh 侧原生 tabby 工具，
仍需用户在宿主侧重启 dsh/Tabby 插件，属于体验优化，不再是阻塞。

**B1 — Docker daemon 不可访问（阻断全部构建/部署/回滚用例）**

~~~text
$ docker version --format '{{.Server.Version}}'
permission denied while trying to connect to the docker API at unix:///var/run/docker.sock
$ sudo -n true
sudo: a password is required
~~~

按任务约束：**不索取密码、不修改 sudo/组权限、不绕过权限**。因此 VAL-05 起的用例当前无法执行。
可选解决路径（由用户自行决定并操作，代理不执行）：

1. 用户自行将 `ubuntu` 加入 `docker` 组（需重新登录生效）；或
2. 用户提供已授权的 socket 代理 / rootless docker / 明确允许的免密 sudo 命令白名单；或
3. 由主代理确认本阶段放弃容器验收，仅保留 VAL-04（宿主 CPython 3.14 原生腿）。

**B2 — 宿主无 CPython 3.14 且无 gcc（2026-11-29 已解除）**

宿主系统只有 3.12.3、无 gcc，不能源码编译。改用宿主已有的 micromamba 2.10.0 在**隔离前缀**安装（不碰系统包、不需 sudo）：

~~~bash
micromamba create -y -p ~/wt-validation/py314 -c conda-forge python=3.14
# => Python 3.14.10 | packaged by conda-forge
micromamba install -y -p ~/wt-validation/py314 -c conda-forge binutils   # 宿主原本无 readelf/nm
~~~

该前缀已用于 VAL-04（宿主原生腿）与第 8 节的逐库探测。注意它只覆盖**宿主原生**验证；容器内验证仍走镜像自带 3.14。

## 3. 隔离矩阵（不与现有服务/旧镜像/生产数据重叠）

| 维度 | 生产（现状） | 本验收 |
| --- | --- | --- |
| 远程根目录 | `~/wt-linux-verify` | `~/wt-validation/src-<RUN>`、`~/wt-validation/run-<RUN>` |
| Compose project | `wtpy`（compose.yaml 顶层 `name:`） | **`wtpy-val-<run>`**（`docker compose -p` 覆盖，已离线验证） |
| 镜像 | `wtpy:0.9.9.3-py314` | `wtpy:0.9.9.3-py314-val-<RUN>`（不改动旧标签） |
| 宿主端口 | `127.0.0.1:8099` | `127.0.0.1:18099`（`WTPY_MONITOR_HOST_PORT` 覆盖） |
| 命名卷 | `wtpy_*` | `wtpy-val-<run>_*`（随 project 前缀自动隔离） |
| 网络 | `wtpy_default` | `wtpy-val-<run>_default`；trading 服务额外 `network_mode: none` |
| 备份 | 无 | `~/wt-validation/run-<RUN>/backups` |
| 环境文件 | 仓库根 `.env` | `deploy/validation/validation.env`（`--env-file` 指定，避免误读生产 `.env`） |

`<run>` = UTC 小写时间戳，例如 `20261129t112158z`。所有脚本通过 `validation.env` + 环境变量传递，
**不修改 compose.yaml / Dockerfile**（只读约束）。

离线验证过的隔离依据（`docker compose config` 不需要 daemon）：

~~~text
$ COMPOSE_PROJECT_NAME=wtpy-val docker compose config   ->  name: wtpy-val
$ docker compose -p wtpy-val2 config                    ->  name: wtpy-val2
~~~

即 `-p` / `COMPOSE_PROJECT_NAME` 会覆盖 compose.yaml 顶层 `name: wtpy`。

## 4. 验收用例与判据

| 编号 | 用例 | 脚本 | 通过判据 |
| --- | --- | --- | --- |
| VAL-01 | 环境与隔离前置核查 | `scripts/00_preflight.sh` | 目标端口空闲、目录不与既有冲突、daemon 可达性有明确结论 |
| VAL-02 | 源码打包与传输（仅在本阶段之后） | `scripts/10_package_source.sh` | 包内不含 `.venv/.pylibs/.git`，体积与文件数可核对 |
| VAL-03 | 远程隔离目录/Compose 配置生成 | `scripts/15_remote_prepare.sh` | `compose config` 解析出的 project/端口/卷全部带 `wtpy-val-<run>` 前缀，无 8099 |
| VAL-04 | 宿主普通 CPython 3.14 腿 | `scripts/40_native_py314.sh` | `sys.version_info[:2]==(3,14)`、`pip check` 0 冲突、`verify_runtime.py` status=ok |
| VAL-05 | 无缓存镜像构建 | `scripts/20_build.sh` | `docker build --no-cache` 成功；镜像 `python -VV`=3.14；digest 与 buildx 记录一致 |
| VAL-06 | 镜像内自检 | `scripts/30_image_verify.sh` | `pip check` 干净、`verify_runtime.py` 退出 0、ldd 无 not found（USTP 两个已知例外） |
| VAL-07 | monitor 健康检查 | `scripts/50_monitor_accept.sh` | `HTTP 200` + JSON 可解析；`/console/index.html`、`/mobile/index.html` 均 200 |
| VAL-08 | 真实 WebSocket | `tools/ws_probe.py` | 连上 `ws://127.0.0.1:<port>/`，发 `{"type":"heartbeat"}` 收到 `{"type":"heartbeat","message":"pong"}` |
| VAL-09 | trading profile 启动 | `scripts/60_trading_sim.sh` | datakit 与 cta 容器 `running`，`exchange.membin` 生成，无 Traceback |
| VAL-10 | 固定数据模拟（禁真实订单） | `tools/fixed_data_sim.py` | 固定 csv + `mocker: cta` 回测跑出 trades/closes/funds；二次运行 sha256 一致；容器 `network none` 下外连必然失败 |
| VAL-11 | 禁单断言 | `scripts/60_trading_sim.sh` | `tdtraders/executers` 全 `active: false`；trading 容器 `network_mode=none`；日志无报单/成交记录 |
| VAL-12 | 日志 Traceback 检查 | `tools/scan_logs.py` | 所有容器日志 + 卷内日志 0 条 `Traceback (most recent call last)` |
| VAL-13 | 停止与子进程清理 | `scripts/70_stop_cleanup.sh` | `compose stop` 在 grace 内退出；`compose ps` 无残留；无遗留 `WtMonSvr|python.*run_` 进程；容器退出码 0/143 |
| VAL-14 | volume 备份/恢复 | `scripts/80_backup_restore.sh` | 备份 tar 可解；恢复后 sha256 与备份清单一致 |
| VAL-15 | 旧镜像回滚 | `scripts/90_rollback.sh` | 记录被替换镜像 digest，回滚后 `/hasbt` 200 且 digest 与基线一致 |
| VAL-16 | 命名卷根属主 + 非 root 真实写入（硬门） | `scripts/65_volume_permissions.sh` | 7 个卷根与 `.keep` 的 uid 均为 10001；容器内以 euid=10001 用 `mkstemp` 真实写入并删除成功；卷集合不超出 `${VAL_PROJECT}_` 预期清单 |
| VAL-17 | monitor token 认证：签发/校验 + 非法 key（硬门） | `scripts/55_monitor_auth.sh` | 16 字节测试 key 启动成功且 `/hasbt` 200；登录返回 token 且该 token 被 `/bt/qrybars` 接受（非 -999）；篡改 token 被拒；非法 15 字节 key 启动即以非零码退出；合法与非法 key 均不出现在日志 |

## 5. 执行顺序

~~~bash
# 0) 只读环境核查（今天即可跑，不需要 docker 权限）
bash deploy/validation/scripts/00_preflight.sh

# 1) 源码打包（Windows/MSYS 侧） -> 传输 -> 远程准备
bash deploy/validation/scripts/10_package_source.sh
bash deploy/validation/scripts/15_remote_prepare.sh

# 2) 构建与自检
bash deploy/validation/scripts/20_build.sh
bash deploy/validation/scripts/30_image_verify.sh
bash deploy/validation/scripts/40_native_py314.sh

# 3) 运行时验收（monitor -> trading -> 清理 -> 备份 -> 回滚）
bash deploy/validation/scripts/50_monitor_accept.sh
bash deploy/validation/scripts/55_monitor_auth.sh
bash deploy/validation/scripts/60_trading_sim.sh
bash deploy/validation/scripts/65_volume_permissions.sh
bash deploy/validation/scripts/70_stop_cleanup.sh
bash deploy/validation/scripts/80_backup_restore.sh
bash deploy/validation/scripts/90_rollback.sh

# 全流程（fail-fast）
bash deploy/validation/scripts/run_all.sh
~~~

每个脚本都写 `$VAL_REPORT_DIR/steps.jsonl`（结构化证据）与 `$VAL_REPORT_DIR/<name>.log`，
最后打印 `PASS/FAIL/BLOCKED` 汇总。

**VAL-16 是硬门**（对应 docker-runtime 的 `.keep` + uid 10001 改造）：镜像内 6 个挂载目录加了受控 `.keep`、
属主改为 uid/gid 10001，`verify_runtime.py` 也增加了 `.keep`/属主/`mkstemp` 检查。验收侧不依赖镜像自检，
而是在**真实命名卷**上复核：卷根 uid=10001、`.keep` 存在且同属主、容器以非 root 身份真实写入成功。
任一不满足即 fail；卷未创建（服务尚未起）记 blocked，不冒充通过。

**VAL-17 是 monitor token 认证硬门**（实现见 `wtpy/monitor/WtMonSvr.py`）：`enable_token(seckey)` 要求 seckey 为 str、
UTF-8 可编码且长度为 **16/24/32 字节**，否则 `raise ValueError`（进程启动即失败）；`POST /mgr/login` 校验
`md5(loginid+passwd)`，成功且启用 token 时返回 AES 加密的 tokeninfo；受保护接口（如 `/bt/qrybars`）把 body 里的
`token` 交给 `check_auth` 解密校验，失败/结构非法一律 `result=-999`。

验收约定：**只用明确写死的验收专用测试 key**（16B `valmonitortest16`、32B 备用、15B 用于非法用例），
不写、不读任何生产密钥；`55_monitor_auth.sh` 自己 export `WTPY_MONITOR_TOKEN`，结束时 `unset` 恢复“不启用 token”的基线。
非法 key 用例断言两件事：进程非零退出、日志既不出明文字节又必须带 16/24/32 的解释信息。

## 6. 数据与回滚边界

- 备份对象：本验收 project 的 6 个基础卷 + `bt-sim-data`，以及 `deploy/docker/config`。
- 恢复校验：`tar -tzf` + 逐文件 sha256 比对备份清单。
- 回滚：先在构建前把**当前在跑镜像**（若存在）记录 digest 并打 `wtpy:prod-snapshot-<run>` 标签；
  新镜像验收失败时把 compose 的 `WTPY_IMAGE` 指回该标签并复验 `/hasbt`。
  若生产侧当前无镜像，则以"本 run 上一次成功构建"作为回滚基线，并在报告里明确说明。
- **禁止**：`docker compose down -v`、删除任何非 `wtpy-val-*` 前缀的卷/网络/镜像、修改 `~/wt-linux-verify`。

## 7. 基础镜像 digest 核验（不依赖 daemon）

`tools/registry_digest.py` 通过 `/etc/docker/daemon.json` 里配置的 http(s) proxy（本机为
`http://127.0.0.1:10810`）直接查 Docker Registry API，核对 `WTPY_BASE_IMAGE` 的 digest 与 CPython 版本；
`00_preflight.sh` 的 VAL-01i 调用它：通过=pass、digest/版本不符=fail、registry 不可达=blocked。

2026-11-29 在 ryzen 实测（daemon 不可用时也能跑）：

```
ref            python:3.14-slim-bookworm
header_digest  sha256:e60ad028afdcdd14772a3d46decf0eaf616720f9102aeb4397a2045ff6718c3d
computed_digest sha256:e60ad028afdcdd14772a3d46decf0eaf616720f9102aeb4397a2045ff6718c3d
media_type     application/vnd.oci.image.index.v1+json
amd64_digest   sha256:59f6892d5620527923071f2ae8c374f90a9208728b70ff6e72e80d75ae2dc8ff
amd64_version  3.14.10-slim-bookworm      (created 2026-11-24T04:52:59Z)
amd64_base     debian:bookworm-slim
python_env     PYTHON_VERSION=3.14.10     (config created 2026-11-24T05:03:27Z)
```

结论：该 digest 与 3.14.10 的对应关系已在 ryzen 本机可复现，无需先有 docker daemon。

注意：宿主到 `auth.docker.io` / `registry-1.docker.io` 的**直连失败**（DNS 返回 IPv6 且不可达），
必须走 daemon.json 的 proxy/mirror；这也解释了为什么 `docker buildx imagetools inspect` 在无 daemon 时会挂住。

## 8. 原生 .so 运行态探测（与 linux-integration 协作）

`tools/probe_linux_native.sh <wtpy>/wtpy/wrapper/linux [python]`：只读探测，不写文件、不启动引擎。
判据：ldd 无 `not found`、`readelf --version-info` 的最高 `GLIBC_*` 符号版本（与 bookworm glibc 2.36 比较）、
`nm -D` 导出符号数、**指定解释器进程内** `ctypes.CDLL` 全部 dlopen、`libWtPorter.get_version()`。
宿主缺 binutils 时 GLIBC/导出列显示 `n/a`（脚本会先报告 `binutils: readelf=no nm=no`），
可用 micromamba 往隔离前缀补装 binutils，无需 sudo。

2026-11-29 ryzen 实测（CPython 3.14.10 conda-forge 前缀 `~/wt-validation/py314`，对既有 `~/wtpy/wtpy/wrapper/linux` 只读）：

```
interpreter  3.14.10 /home/ubuntu/wt-validation/py314/bin/python3.14
ldd          13/13 ok（无 not found）
dlopen       13/13 成功（真实 3.14 进程内 ctypes.CDLL）
get_version  UNIX v0.9.9 Build@Dec 31 2023 22:48:20
get_last_error  libWtPorter.so 未导出该符号（脚本已改为探测存在性后跳过）
```

证据存档：ryzen `~/wt-validation/evidence-linux-native-probe.txt`。
局限：这证明 ELF/glibc 兼容 + 3.14 进程内 dlopen，**不**证明 pip 安装后的 `import wtpy`、
也不证明引擎实例化——后者由容器内 `deploy/docker/verify_runtime.py` 与固定数据回测覆盖。

## 9. 与 linux-integration 的分工

| 范围 | 负责 | 说明 |
| --- | --- | --- |
| WSL2 侧 C++ ABI static_assert、probe 脚本、tests/integration 门禁 | linux-integration | 不碰 ryzen |
| ryzen 原生运行态（dlopen/ldd/get_version、容器内 verify_runtime、最小引擎、固定数据回测） | 本代理 | 只读既有目录，产物只进 `~/wt-validation` |
| ryzen 隔离 Compose 验收（构建/健康检查/WS/交易模拟/备份回滚） | 本代理 | 见第 4 节 |

不会并发修改同一远程目录：本代理只用 `~/wt-validation/src-<run>`；`~/wtpy`（既有 checkout）与
`~/wt-linux-verify`（C++ 构建）一律只读。

## 10. 宿主既有目录（只读，勿覆盖）

| 路径 | 内容 | 本方案的处理 |
| --- | --- | --- |
| `~/wtpy` | 既有 checkout（HEAD 45afe76，含未跟踪 Dockerfile/compose.yaml/deploy/） | 只读；不改、不 `git clean` |
| `~/wt-linux-verify` | WonderTrader C++ 构建与 micromamba | 只读借用 micromamba 二进制 |
| `~/wt-validation` | 本验收的隔离根目录 | 可写（新建） |

## 11. 离线 Compose 合并校验（本机 CLI，无需 daemon）

`compose config` 不联系 daemon，因此可以在任意装有 compose CLI 的机器上预演"仓库 compose.yaml + 本覆盖层"的合并结果，
提前发现覆盖层写错（而不是等构建时才发现）。2026-11-29 已在 Windows 侧（docker CLI 29.8.2 / compose v5.5.1）对**真实仓库文件**跑通：

~~~bash
COMPOSE_PROJECT_NAME=wtpy-valdry WTPY_IMAGE=wtpy:0.9.9.3-py314-dry WTPY_MONITOR_HOST_PORT=18099 \
  docker compose --env-file deploy/validation/validation.env \
  --profile trading --profile validation \
  -p wtpy-valdry -f compose.yaml -f deploy/validation/mock/compose.val.yaml config --format json
~~~

渲染结果（摘要）：

| 检查项 | 结果 |
| --- | --- |
| project name | `wtpy-valdry`（覆盖仓库顶层 `name: wtpy`） |
| services | monitor / datakit / cta / val-sim（4 个都在） |
| 端口 | monitor 仅 `127.0.0.1:18099 -> 8080`；其余三个服务无 ports |
| 网络 | datakit / cta / val-sim 全部 `network_mode: none`；仅 `default` 网络 |
| 标签 | 四个服务都带 `com.wtpy.validation.isolated=true`；datakit/cta 带 `no-real-order=network-none`；val-sim 带 `no-real-order=mocker-no-counter` |
| 卷 | monitor-data / monitor-deploy / datakit-data / cta-data / runtime-data / market-data / bt-sim-data（7 个） |
| 健康检查 | monitor healthcheck 命中 `/hasbt` |
| 镜像 | 全部指向 `${WTPY_IMAGE}` 覆盖值 |

**关键坑（已修）**：`docker compose config` 默认**裁掉带 profiles 的服务**，连同它们引用的卷一起消失，
于是"断言通过"其实漏检了 datakit/cta/val-sim。`15_remote_prepare.sh` 与 `20_build.sh` 现在强制带 `--profile trading --profile validation`。

`15_remote_prepare.sh` 内嵌的断言脚本已做正/负对照自测：正确配置 → `problems: []` 且退出 0；
把 project 改错 → 报 `project name ... != ...` 且退出 1；把端口改错 → 报 `does not publish expected port`。

本次渲染的完整 JSON 已留档：[evidence/compose-merge-dryrun.json](evidence/compose-merge-dryrun.json)。

## 12. Linux 原生验收结果（2026-11-29，ryzen，非 Docker）

完整证据与原始日志索引见 [evidence/linux-native-run-20261129.md](evidence/linux-native-run-20261129.md)。

| 项目 | 结果 |
| --- | --- |
| C++ ABI static_assert（WonderTrader v0.9.9 头文件，gcc 16.2.0 conda） | **PASS** 编译+运行 |
| tests/abi · analytics · integration · monitor · monitor_auth | **PASS** 130 / 24 / 75(10 skip) / 10 / 65 |
| tests/docker_runtime | **PASS** 124 passed / 12 skipped（补 parsers+traders 后） |
| forkserver 子进程探针（normal/exception/fail-fast/无残留） | **PASS**，`start_method=forkserver` |
| tests/optimizer_ga_hft | **FAIL**：真实 GA 优化挂死（spawn 与 forkserver 都挂，14min 仅 1s CPU，子进程被反复重建） |
| tests/optimizer_cta | **FAIL** 5 项（real go / fail-fast / worker 异常传播 / workers>groups / 重复运行） |
| tests/optimizer_cta_review | **FAIL** 3 项，`Worker exitcode=6`(SIGABRT)，`WtCtaOptimizer.py:689` |
| tests/optimizer_ga_hft_review | **FAIL** 1 项 `test_wait_failure_reaps_workers_and_raises` |
| tests/datahelper | **FAIL** 4 项（`test_module_import_is_clean` ×1、`test_dmp_code_list_file_is_utf8` ×3） |

**不能覆盖（准确记录）**：`verify_runtime.py` 的 state-dir 检查可用受控目录替换，但 C++ 引擎自身硬编码
`/var/lib/wtpy/cta`，无 root 时 `boost::filesystem::create_directories` 直接 `Permission denied` → core dump；
宿主 uid≠10001，卷属主/卷拷贝语义也只能在容器内验证。Docker 侧（构建、镜像内自检、`/hasbt`、真实 WS、
trading 模拟、VAL-16/17）因 B1 全部未执行。

**环境观察（非仓库缺陷）**：全新 venv 里按 `deploy/docker/constraints.txt` 安装会 `ResolutionImpossible`
（`pydantic-core==2.50.5` 在该环境无可用发行版）；复用 venv（43 包）安装成功，本次验收使用后者。

### 12.1 pip 网络韧性（VAL-04 宿主原生腿）

弱网下 pip 默认 `--timeout 15 --retries 5` 会把索引页读截断，表现为**假的** `ResolutionImpossible`（本次 ryzen 实测遇到过）。
`40_native_py314.sh` 现在：

- `export PIP_DEFAULT_TIMEOUT=180 PIP_RETRIES=10`，且每次 `pip install` 显式带 `--timeout 180 --retries 10`（取环境变量，便于调试覆盖）；
- 可选 wheelhouse：设 `VAL_WHEELHOUSE=<dir>` 时改用 `--no-index --find-links <dir>`，完全不访问网络；
  目录不存在直接 `VAL-04h fail`，若有 `wtpy-*.whl` 则直接安装该 wheel 而不是源码目录；
- 判据/断言一条未删，VAL-04a..VAL-04g 保持原样。

`docker_runtime` 复核：`test_native_validation_install_is_resilient_to_a_slow_index` 1 passed；`test_runtime_gaps.py` 11 passed；
整套 `tests/docker_runtime` **134 passed, 5 skipped**；`bash -n` 通过。

## 13. 最终 Docker 验收实跑（2026-11-29，ryzen）

完整记录与缺陷复现见 [evidence/docker-acceptance-run-20261129.md](evidence/docker-acceptance-run-20261129.md)，
原始逐项证据 [evidence/docker-run-20261129/steps.jsonl](docker-run-20261129/steps.jsonl)（86 个 case，机器可解析）。

**环境变化**：用户授权后 `usermod -aG docker ubuntu` 已生效（`getent group docker` → `docker:x:988:ubuntu`），
但既有 SSH 会话仍持旧组；用 `sg docker -c` 在同一会话内获得有效组（不改任何权限配置、不需重新登录）。

**运行方式**：`~/wt-validation/final-20261129T0852Z/tree` 的 `cp -a` 副本 + 隔离 project `wtpy-val-20261129t1020z`、
端口 `127.0.0.1:18099`、7 个 `${project}_*` 卷；镜像 `wtpy:0.9.9.3-py314-val-20261129t1020z`（`--no-cache --pull`，容器内 `Python 3.14.10`）。

| 阶段 | 结果 |
| --- | --- |
| 00 环境/隔离前置 | **PASS 10 / FAIL 0**（daemon 29.10.0；18099 空闲；生产 8099 未触碰） |
| 15 compose 离线断言 | **PASS 4 / FAIL 0** |
| 20 无缓存构建 | **PASS 4 / BLOCKED 1**（构建成功；无旧镜像可作回滚基线） |
| 30 镜像内自检 | **FAIL 1 / PASS 3**（verify_runtime abort，缺陷 A） |
| 50 monitor `/hasbt` + 真实 WS | **PASS 10 / FAIL 0** |
| 55 VAL-17 token 认证 | **PASS 12 / FAIL 0**（16B 合法、15B 非法启动失败、32B、篡改/错误密码拒绝、日志无明文） |
| 60 trading 固定数据模拟 | **PASS 9 / FAIL 7**（datakit/cta 无法建容器，缺陷 B） |
| 65 VAL-16 卷属主/非 root 写 | **PASS 8 / FAIL 0**（6 个生产卷 root=10001、`.keep` 同属主、`mkstemp` 成功） |
| 70 停止/子进程清理 | **PASS 6 / FAIL 0** |
| 80 卷备份/恢复 | **PASS 19 / FAIL 0**（恢复树 sha256 与原件一致） |
| 90 旧镜像回滚 | **BLOCKED 1**（环境内无基线镜像，不伪造） |

聚合（run_all 末段判定，latest-per-case）：**pass 78 / fail 7 / blocked 1**，`would_exit=1`（有 fail 即非零）。

### 缺陷 A（产品级，阻断 30）

容器内 `verify_runtime.py` 实例化第二个引擎时 abort：
`terminate called after throwing an instance of 'spdlog::spdlog_ex'  what(): logger with name 'root' already exists`。
归属 docker-runtime；与宿主 3.14 原生腿无关。

### 缺陷 B（产品级，阻断 60，需改生产 compose/Dockerfile）

`compose.yaml` 先挂 `./deploy/docker/config:/etc/wtpy:ro`，再挂 `./demos/common:/etc/wtpy/common:ro`；
第二层挂载点要在第一层只读挂载内创建 → `mkdirat .../merged/etc/wtpy/common: read-only file system`，
datakit/cta 容器创建即失败，`exchange.membin` 因此不存在。**未改生产文件**；修复方向：
(1) Dockerfile 预建 `/etc/wtpy/common`（chown 10001）；或 (2) 改挂非嵌套路径并同步 `WTPY_COMMON_DIR`。

### 本轮修掉的验收脚本缺陷（不改任何断言阈值）

- `50`：healthcheck 有 20s start_period，改为轮询至 healthy（原来 1 次即判）；
- `55`：认证探针改用 `/mgr/qrygrp`（`/bt/*` 未配置回测时是 404）；非法 token 断言接受 `restarting`+非零退出码，并在之后 stop 掉重启循环；
- `60`：禁单断言改为 YAML 结构级（不再把嵌套 `riskmon.active` 误判为交易通道）；先跑 `val-sim` 以创建 `bt-sim-data`；
- `65`：产品门限定为 6 个镜像 seed 过 `.keep` 的卷；`bt-sim-data`（验收自建）改为 informational；
- `70`：停止后轮询至 0 容器；残留判定排除容器 cgroup 内进程（不再把容器内 `docker-init` 当宿主残留）；
- `80`：恢复解包改为 `--user 0:0`（新建空卷根属 root，非 root 解包必然失败）；
- `run_all`：末段按 `steps.jsonl` 的 latest-per-case 判定退出码（有 fail 即非零），修掉此前"全红也退 0"的问题；
- `common.sh` 增加 `val_http_code`（curl 异常时会写出 `200000` 这类串，导致 pypi 检查假红）。

### 13.1 产品修复后复跑：全绿（2026-11-29，最终结论）

两个产品缺陷修复后（verify_runtime 每引擎独立子解释器；compose 改平级只读挂载 + Dockerfile 预建挂载点并 chown），
在 `docker-fix-20261129t1050z/tree`（722 文件/132MB/11 套件，`Dockerfile b4a87031…`、`compose.yaml f8fc5544…`、
`verify_runtime.py 8f6705e1…`，`demos.sha256` 179 条全 OK）上复跑：

- 全量运行（含构建）：20 **PASS 4/BLOCKED 1**、30 **PASS 4/FAIL 0**，`verify_runtime status=ok`，
  `native_engines_loaded` 四个引擎 **pid 288/297/306/314 全部 ok**（独立子解释器生效）；
- 最终一轮（`--skip-build`）：**91 项全部 pass，0 fail，0 blocked，`EXIT=0`**；
- 60 关键项：datakit/cta `running`、`NetworkMode=none`、`exchange.membin` 非空、固定数据 CTA 模拟两次 `trades_sha256` 一致、
  模拟容器 `egress_blocked=true`、日志无 Traceback、无柜台交互标记；
- 90 回滚演练真实执行并全绿（基线 = 上一轮验证镜像 `sha256:e20a346d2ed1…`，**非生产稳定版**，已在证据中注明）。

证据：[evidence/docker-fix-acceptance-20261129.md](evidence/docker-fix-acceptance-20261129.md)、
[steps-final.jsonl](docker-run-20261129/steps-final.jsonl)（91 行）。

**构建镜像不可变身份**（`sg docker -c "docker image inspect … --format '{{.Id}}|{{json .RepoDigests}}'"`）：
tag `wtpy:0.9.9.3-py314-val-20261129t1050z`，**Id `sha256:ba650b0af0a519b69f0c6ded3ce97df0b1961f26a366f9991d2ada0d952e741e`**，
`RepoDigests: []`（本地构建未 push，无 registry digest；不可变标识即 Id），Size `835455383` B，
Created `2026-11-29T19:20:59.871373489+08:00`。回滚基线 `sha256:e20a346d2ed1…` 是上一轮验证镜像，两者不可互替。

## 14. 变更记录

| 日期 | 内容 |
| --- | --- |
| 2026-11-29 | 初版：环境只读复核完成；隔离矩阵、VAL-01..15 用例与脚本落地；记录 B1/B2 阻塞 |
| 2026-11-29 | 补 50-90 脚本与 tools（ws_probe/scan_logs/fixed_data_sim/registry_digest/probe_linux_native）；全部 `bash -n`/`py_compile` 通过；VAL-01i 增加基座 digest 核验 |
| 2026-11-29 | B2 解除：micromamba 建 `~/wt-validation/py314` = CPython 3.14.10 + binutils；3.14 进程内 13/13 dlopen、glibc≤2.17、nm 21..4239、5 porter `v0.9.9` 全部 PASS，证据见 `evidence/linux-native-probe-ryzen-py314.txt` |
| 2026-11-29 | 章节重排；记录宿主既有 `~/wtpy`/`~/wt-linux-verify` 只读约定与 linux-integration 分工 |
| 2026-11-29 | 离线校验真实 compose 合并：4 服务/7 卷/network none/仅 18099 端口；修正 `compose config` 不带 `--profile` 会漏服务的坑；断言脚本正负对照通过 |
| 2026-11-29 | `20_build.sh` 的基座复核改用 `registry_digest.py`（daemon 无关，buildx 无 daemon 会挂）；`fixed_data_sim.py` 支持 `VAL_SIM_COMMON_DIR`/`VAL_SIM_DATA_DIR` 环境名 |
| 2026-11-29 | 宿主重启后复核：本地文件齐全、语法全过、上一轮 8 处编辑全部落盘；Tabby MCP 断开且无 SSH 密钥 → 记 B0，未做任何远程写入 |
| 2026-11-29 | 新增 VAL-16 硬门 `65_volume_permissions.sh`（7 卷根属主/.keep/非 root 真实写入 + 卷集合核对），并入 `run_all.sh`；记录 docker-runtime 的 `.keep`+uid10001 与 verify_runtime 新增检查 |
| 2026-11-29 | B0 自行恢复：新增 `tools/tabby_mcp.py`、`tools/tabby_exec.py` 直连 Tabby 内置 MCP（127.0.0.1:3001，v1.8.0），新会话 `cefff3a3-…`；只读复核 B1 仍拒绝、`~/wt-validation`/py314/证据完好 |
| 2026-11-29 | 新增 VAL-17 monitor token 认证硬门：`scripts/55_monitor_auth.sh` + `tools/monitor_auth_probe.py` + `tools/monitor_seed_user.py`；16/24/32 字节规则、签发/校验路径、非法 key 启动失败与日志不泄密；仅用测试专用 key |
| 2026-11-29 | ryzen 非 Docker 原生验收实跑：ABI/abi/analytics/integration/monitor/monitor_auth/docker_runtime 通过；optimizer_cta(+review)、optimizer_ga_hft(挂死)、datahelper 失败；新增 `evidence/linux-native-run-20261129.md`、`tools/{forkserver_plugin,forkserver_probe,verify_runtime_isolated}.py` |
| 2026-11-29 | VAL-04 增加 pip 网络韧性（PIP_DEFAULT_TIMEOUT=180 / PIP_RETRIES=10 + 显式 --timeout/--retries，可选 `VAL_WHEELHOUSE` 走 `--no-index --find-links`）；docker_runtime 134 passed / 5 skipped |
| 2026-11-29 | 最终 Docker 验收：B1 仍拒绝（无 docker 组、socket root:docker、sudo 需密码）→ 全部容器门槛 BLOCKED；最终树 716 文件/132MB/11 套件 + demos 179 条校验通过；确认 `exchange.membin` 依赖共享卷而非 `ipc: host` |
| 2026-11-29 | 权限恢复后实跑：首轮 78 pass/7 fail/1 blocked（暴露产品缺陷 A/B）；产品修复后复跑 **91 pass / 0 fail / 0 blocked / EXIT=0**，30 四个引擎独立 pid 全 ok、60 全绿含 membin+确定性模拟、90 真实回滚全绿 |
| 2026-11-29 | B1 第 2 轮复核（09:44Z）：`/etc/group` 的 `docker` 组仍无成员，未加入、非会话未刷新 → 继续 BLOCKED，未做任何 Docker 动作 |