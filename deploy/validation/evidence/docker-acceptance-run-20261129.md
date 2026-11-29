# 最终 Docker 验收实跑记录 — 2026-11-29（ryzen）

- 触发：用户授权 sudo 后已把 `ubuntu` 加入 docker 组（`getent group docker` → `docker:x:988:ubuntu`），
  新会话仍显示旧组，最终用 `sg docker -c` 在同一会话内获得有效组（幂等、不需重新登录）。
- 源码树：`/home/ubuntu/wt-validation/final-20261129T0852Z/tree`（只读原件，716 文件/132MB/11 套件）
- 运行副本：`~/wt-validation/src-20261129t1020z`（`cp -a` 原件 + 仅一处审计过的 preflight 复用开关 `VAL_ALLOW_EXISTING_SRC=1`）
- 隔离：project `wtpy-val-20261129t1020z`、端口 127.0.0.1:18099、7 个 `${project}_*` 卷；生产 8099 全程未触碰
- 镜像：`wtpy:0.9.9.3-py314-val-20261129t1020z`（`--no-cache --pull` 构建，id `sha256:e20a346d2ed1…`，容器内 `Python 3.14.10`）
- 产物：`~/wt-validation/run-20261129t1020z/{report,logs}`；本文件为脱敏摘要

## 逐阶段结果（真实输出）

| 阶段 | 结果 | 说明 |
| --- | --- | --- |
| `00_preflight` | **PASS 10 / FAIL 0** | docker daemon 29.10.0 可达；18099/18098 空闲；8099 被生产占用且未触碰 |
| `15_remote_prepare` | **PASS 4 / FAIL 0** | 离线渲染 compose：project 名、端口、7 卷、`network_mode:none`、label 全部符合 |
| `20_build`（全量那次） | **PASS 4 / BLOCKED 1** | `--no-cache --pull` 成功；无旧镜像可快照（基线缺失，故回滚演练记 blocked） |
| `30_image_verify` | **FAIL 1 / PASS 3** | 容器内 verify_runtime **abort**：见缺陷 A |
| `50_monitor_accept` | **PASS 10 / FAIL 0** | `/hasbt` 200（payload 带 result）；`/console`、`/mobile`、`/favicon` 200；healthcheck 轮询到 healthy；真实 5 客户端 WebSocket 通过 |
| `55_monitor_auth` | **PASS 12 / FAIL 0** | 16B 测试 key 启动；`/mgr/login` 签发 token；token 被 `/mgr/qrygrp` 接受；篡改 token→-999；错误密码→-1；15B 非法 key 启动即失败且日志不含明文、含 16/24/32 说明；32B key 可用；恢复无 token 基线 |
| `60_trading_sim` | **PASS 9 / FAIL 7** | datakit/cta 无法启动 → 见缺陷 B；val-sim 固定数据模拟与禁单断言在自身服务内通过 |
| `65_volume_permissions` | **PASS 6 / 0** | 6 个生产卷：root uid/gid=10001、`.keep` 同属主、非 root `mkstemp` 写入成功；`bt-sim-data` 为验收自建卷，单独记录（非产品门） |
| `70_stop_cleanup` | **PASS 6 / FAIL 0** | 停止后轮询至 0 容器；无 Exit 137；容器内同名进程不误判为宿主残留 |
| `80_backup_restore` | **PASS 19 / FAIL 0** | 6 卷 tar 备份→临时卷 root 解包→树 sha256 与原件一致；临时卷已删 |
| `90_rollback` | **BLOCKED 1** | 环境内无既有 wtpy 镜像可作基线（不伪造） |

## 缺陷 A（产品级，阻断 30）：verify_runtime 多引擎同进程 abort

```
[11.29 18:21:43 - info ] WonderTrader CTA production framework initialzied, version: UNIX v0.9.9 Build@Dec 31 2023 22:48:20
terminate called after throwing an instance of 'spdlog::spdlog_ex'
  what():  logger with name 'root' already exists
```

- 位置：容器内 `python /opt/wtpy/src/deploy/docker/verify_runtime.py`（第二个引擎实例化时）
- 影响：镜像自检直接 SIGABRT，`VAL-06e` fail；与宿主 3.14 原生腿无关
- 归属：`docker-runtime`（verify_runtime 的引擎序列化/日志初始化）

## 缺陷 B（产品级，阻断 60）：compose 嵌套只读挂载导致 datakit/cta 无法创建容器

```
error during container init: error mounting "/home/ubuntu/wt-validation/src-20261129t1020z/demos/common"
  to rootfs at "/etc/wtpy/common": create mountpoint for /etc/wtpy/common mount:
  make mountpoint "/etc/wtpy/common": mkdirat .../merged/etc/wtpy/common: read-only file system
```

- 根因：`compose.yaml` 先挂 `./deploy/docker/config:/etc/wtpy:ro`，再挂 `./demos/common:/etc/wtpy/common:ro`；
  第二层挂载点必须落在第一层只读挂载内，runc 无法在只读 rootfs 上创建该目录 → 容器起不来。
- 影响：`VAL-09b/c/d`、`VAL-09f-*`、`VAL-11b/c` 全红；`exchange.membin` 因此为空
- **未修改生产 compose/Dockerfile**（按指令只报告）。修复方向（供主代理决定）：
  1) Dockerfile 里预建 `/etc/wtpy/common` 空目录（`mkdir -p` 后 chown 10001），使挂载点已存在；或
  2) compose 改为把 `demos/common` 挂到 `/etc/wtpy-common` 之类非嵌套路径，并同步改 `WTPY_COMMON_DIR`。

## 使用 `sg docker` 的原因（非权限绕过）

`usermod -aG docker ubuntu` 后，已存在的 SSH 会话仍持有旧组（Linux 组在登录时快照）；新开的 Tabby 会话复用了旧连接。
用 `sg docker -c "…"` 以 `/etc/group` 中的既有成员身份启动子进程，是标准做法，未改任何权限配置，也未 sudo 扩权。

## 边界

- 未触碰生产容器（gitea/n8n 等）、生产 8099、`~/wtpy`；未真实下单；未下载真实行情。
- 未修改任何生产文件（Dockerfile/compose/config/源码）。验收脚本改动仅限 `deploy/validation/**`。
