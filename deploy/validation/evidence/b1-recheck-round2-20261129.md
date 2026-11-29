# B1 复核（第 2 轮）— 2026-11-29

远程时间: 2026-11-29T09:44:52Z

## 结论：**仍拒绝**（用户未被加入 docker 组，非"已加但未重新登录"）

```
$ id -nG
ubuntu adm cdrom sudo dip plugdev lxd          # 不含 docker
$ getent group docker
docker:x:988:                                  # 成员列表为空 → 用户尚未被加入
$ ls -l /var/run/docker.sock
srw-rw---- 1 root docker 0 Nov 23 01:32 /var/run/docker.sock
$ docker ps
permission denied while trying to connect to the docker API at unix:///var/run/docker.sock
$ docker info --format "{{.ServerVersion}}"
permission denied while trying to connect to the docker API at unix:///var/run/docker.sock
$ docker compose version
Docker Compose version v5.8.0                # CLI 可用，daemon 不可用
$ sudo -n true
sudo: a password is required
$ sg docker -c "docker ps -q"
(无输出/无权限，未产生容器列表)
```

判定依据：`/etc/group` 里 `docker` 组**没有任何成员**，所以不是"已加组但当前 SSH 会话未刷新"的情形；
重连会话也不会有帮助。

## 因此本轮未执行任何 Docker 动作

未 build、未 compose up、未打标签、未操作镜像/卷；未 sudo、未改组、未改 socket 权限、未绕过。
最终树 `~/wt-validation/final-20261129T0852Z/tree` 仍在（只读确认存在），待 B1 解除后直接用于 `run_all.sh`。

## 解除方式（需用户侧操作）

1. `sudo usermod -aG docker ubuntu`（用户自己执行，需密码）并重新登录/重连会话；或
2. 提供已授权的 socket 代理 / rootless docker / 允许的免密 sudo 白名单。
