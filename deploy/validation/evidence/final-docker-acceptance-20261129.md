# 最终 Docker 验收状态 — 2026-11-29（ryzen）

## 结论

**BLOCKED（B1 未解除）**：全部 Docker 门槛未执行。按指令未 sudo、未改组/权限、未绕过 socket。

## B1 最新只读复核（2026-11-29 17:3x UTC+8，Tabby 直连 MCP，session `cefff3a3-2c3c-4e28-a0ec-34bbd443d76f`）

```
$ id -nG
ubuntu adm cdrom sudo dip plugdev lxd          # 不含 docker
$ docker ps
permission denied while trying to connect to the docker API at unix:///var/run/docker.sock
$ ls -l /var/run/docker.sock
srw-rw---- 1 root docker 0 Nov 23 01:32 /var/run/docker.sock
$ getent group docker
docker:x:988:                                  # 成员为空
$ sudo -n true
sudo: a password is required
$ docker images   /   docker volume ls
permission denied while trying to connect to the docker API ...
```

说明：复核中途 SSH 通道一度挂起（`exec_command` 返回 Command timeout，`activeCommands` 为空），
用 `reconnect_session` 重连后恢复（`reconnected: true`），非权限变化。

## 最终源码树完整性（只读校验，未修改）

- 路径：`~/wt-validation/final-20261129T0852Z/tree`
- 规模：**716 个文件 / 132 MB**；`tests/` 下 **11 个套件**；`deploy/validation/scripts` 14 个、`tools` 20 个
- 关键文件存在：`Dockerfile`(4446B)、`compose.yaml`(2943B)、`deploy/docker/verify_runtime.py`(25010B)、
  `tests/integration/run_repo_acceptance.sh`(4571B)、`deploy/validation/README.md`(24480B)、`requirements-test.txt`(7 条测试锁)
- payload 校验：`demos.sha256` 在 `demos/` 下 **179 条全部 OK、0 失败**
- 该树的整库验收日志（`final_linux_acceptance.log`）末尾：`all required suites green and the ABI is compiler-verified` / `EXIT=0` / `ELAPSED_S=125`

## 逐项状态（本应执行的门槛）

| 门槛 | 脚本 | 状态 |
| --- | --- | --- |
| 无缓存构建 `--no-cache --pull` + 基座 digest 复核 | `20_build.sh` | **BLOCKED(B1)** |
| 镜像内 `python -VV`/ctypes/`pip check`/`verify_runtime.py` | `30_image_verify.sh` | **BLOCKED(B1)** |
| monitor `/hasbt` + 真实 WebSocket | `50_monitor_accept.sh` | **BLOCKED(B1)** |
| VAL-17 token 认证（合法/非法 key、签发/校验、日志不泄密） | `55_monitor_auth.sh` | **BLOCKED(B1)** |
| trading：datakit/CTA 固定数据模拟（`network_mode: none`，禁真实订单） | `60_trading_sim.sh` | **BLOCKED(B1)** |
| VAL-16 命名卷 uid 10001 + `.keep` + 非 root 写入 | `65_volume_permissions.sh` | **BLOCKED(B1)** |
| 停止/子进程清理（无 Exit 137、无残留） | `70_stop_cleanup.sh` | **BLOCKED(B1)** |
| 卷备份/恢复 + sha256 比对 | `80_backup_restore.sh` | **BLOCKED(B1)** |
| 旧镜像回滚 + digest 复验 | `90_rollback.sh` | **BLOCKED(B1)** |

未产生 `steps.jsonl`（脚本在 `val_require_docker` 处即记 blocked 退出），因此也没有可同步的容器日志。

## 专项确认：`exchange.membin` 是否需要 `ipc: host`？

**结论：不需要 `ipc: host`。** 依据（最终树内文件，只读）：

1. `compose.yaml` 给 datakit 与 cta **都挂载了同一个命名卷** `runtime-data:/var/lib/wtpy/run`（约 60 行与 87 行）。
2. 两侧配置指向同一个**文件路径**：
   - `deploy/docker/config/datakit/dtcfg.yaml:16-18` → `shmcaster.path: /var/lib/wtpy/run/exchange.membin`（写方）
   - `deploy/docker/config/cta/tdparsers.yaml:12-13` → `module: ParserShm; path: /var/lib/wtpy/run/exchange.membin`（读方）
3. 这是**文件后备的内存映射**（普通文件 + mmap），不是 POSIX `/dev/shm` 共享内存对象，也不是 System V shm，
   所以跨容器只需要**共享卷**，不依赖 IPC namespace；`network_mode: none` 也不影响卷内文件共享。

唯一需要主代理留意（属于生产 compose，我未改）：卷内文件的**创建顺序/属主**由先启动的 datakit 决定；
若 datakit 以 10001 创建该文件、cta 也是 10001，则正常。反之若两服务 uid 不一致或文件由 root 创建，会有权限问题——
这正是 VAL-16 要在容器内验证的内容（当前 BLOCKED）。

## 边界

- 未执行任何 `docker build` / `docker compose up` / 镜像打标 / 卷操作；未触碰生产 `~/wtpy`、未覆盖旧镜像或生产卷。
- 未改任何生产文件（含 compose/Dockerfile/config）；`exchange.membin` 相关若需生产修复，仅在此报告。
