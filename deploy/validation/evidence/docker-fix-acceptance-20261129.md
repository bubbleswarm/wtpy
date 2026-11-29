# Docker 最终复跑（产品修复后）— 2026-11-29（ryzen）

## 结论

**Docker 部署目标达成**：最终一轮 `run_all.sh --skip-build` 全绿 ——
`latest-per-case: {"pass": 91}`、**0 fail、0 blocked、`EXIT=0`**。
（构建与镜像自检在紧接着的上一次全量运行中同样通过，见下。）

## 运行对象与校验

- 树：`~/wt-validation/docker-fix-20261129t1050z/tree`（`cp -a` 自已校验 final 树 + 覆盖当前 `Dockerfile/compose.yaml/deploy` **与** `tests/docker_runtime`）
- 覆盖文件哈希（与本地工作树一致）：`Dockerfile b4a870311f3a05e4…`、`compose.yaml f8fc5544ece69652…`、`deploy/docker/verify_runtime.py 8f6705e13627efbb…`
- 完整度：**722 文件 / 132 MB / 11 套件**；`demos.sha256` 在 `demos/` 下 **179 条全 OK**
- 隔离：project `wtpy-val-20261129t1050z`、端口 `127.0.0.1:18099`、7 个 `${project}_*` 卷；生产 8099 与 `~/wtpy` 未触碰
- 权限：`sg docker -c`（组已加入，未再 sudo）
- 镜像：`wtpy:0.9.9.3-py314-val-20261129t1050z`（`--no-cache --pull`；容器内 `Python 3.14.10`）

## 全量运行（含构建）关键结果

| 阶段 | 结果 |
| --- | --- |
| 20 无缓存构建 | **PASS 4 / BLOCKED 1**（构建成功；无运行中旧镜像可快照） |
| 30 镜像自检 | **PASS 4 / FAIL 0** —— `python -VV` 3.14.10、ctypes LP64、`pip check` clean、`verify_runtime status=ok` |

### 30 的 native_engines_loaded（四个独立子解释器，PID 互不相同）

```
live_engine      status=ok factory=WtEngine    released=true  pid=288
backtest_engine  status=ok factory=WtBtEngine  released=true  pid=297
datakit_engine   status=ok factory=WtDtEngine  released=false pid=306
data_servo       status=ok factory=WtDtServer? released=false pid=314
```
（`data_servo` 的 factory 字段见原始日志；四者 pid 全部不同，证明"每引擎独立子解释器"修复生效）

## 最终一轮（`--skip-build`，91 项）

| 阶段 | 结果 |
| --- | --- |
| 00 环境/隔离 | PASS 10 / FAIL 0 |
| 15 compose 离线断言 | PASS 4 / FAIL 0 |
| 50 monitor `/hasbt` + 真实 WS | PASS 10 / FAIL 0 |
| 55 VAL-17 token（16B/15B/32B、签发/校验、日志不泄密） | PASS 12 / FAIL 0 |
| 60 trading：datakit+cta 启动、membin、固定数据模拟、network none | **PASS 16 / FAIL 0** |
| 65 VAL-16 卷属主 + 非 root 写（6 个生产卷） | PASS 8 / FAIL 0 |
| 70 停止/子进程清理 | PASS 6 / FAIL 0 |
| 80 卷备份/恢复（sha256 一致） | PASS 19 / FAIL 0 |
| 90 旧镜像回滚演练 | **PASS 6 / FAIL 0** |

`steps.jsonl`：**91 行全部 pass**；`EXIT=0`。

### 60 的关键证据

- `VAL-09b datakit started` / `VAL-09e-datakit running`、`VAL-09d cta started` / `VAL-09e-cta running`
- `VAL-09c exchange.membin present in runtime-data volume`（非空）
- `VAL-11b/11c` 两个服务 `NetworkMode=none`
- `VAL-10a/10b/10c`：固定数据 CTA 模拟跑两遍，`trades_sha256=fe6cdb7e99b7ffdd…` **两次完全一致**
- `VAL-11d` 模拟容器 `egress_blocked=true`；`VAL-12b` datakit/cta 日志无 Traceback；`VAL-11e` 无柜台交互标记

### 90 回滚演练（真实执行）

- 基线：`wtpy:prod-snapshot-20261129t1050z` = 上一轮验证镜像 `sha256:e20a346d2ed1…`（其 monitor 已通过）
- **明确声明：它是"上一轮验证镜像"，不是旧生产稳定版**，不得当作生产稳定基线
- `VAL-15c` 新镜像健康 → `VAL-15d` 切到基线 → `VAL-15e` 运行中镜像 digest == 基线 digest → `VAL-15f` 前滚 → `VAL-15g` 再次健康

## 本轮修复的验收脚本问题（不改断言阈值）

- 60：`cta` 用 `--force-recreate`（否则旧容器日志里的历史 Traceback 会污染判断）；日志改为只读**当前容器** `docker logs`；
  并新增验收专用最小策略 `deploy/validation/mock/strategy/strategy.py` + overlay 只读挂载（仓库本身不自带可运行策略，cta 默认启动必然 FileNotFoundError）
- 90：回滚前先 `up -d monitor`（70 已停服，否则"新镜像健康"必然失败）
- 00：复跑需重新应用 `VAL_ALLOW_EXISTING_SRC=1` 补丁（覆盖同步会还原该文件）
- 09e/12b：同一 case id 记录 pass/fail，避免历史失败行残留成"最新状态"

## 构建镜像的不可变身份（2026-11-29 只读复核）

获取命令（`sg docker`，只读、未重新构建）：

```bash
sg docker -c "docker image inspect wtpy:0.9.9.3-py314-val-20261129t1050z --format '{{.Id}}|{{json .RepoDigests}}|{{json .RepoTags}}'"
```

| 字段 | 值 |
| --- | --- |
| tag | `wtpy:0.9.9.3-py314-val-20261129t1050z` |
| **Id（不可变）** | `sha256:ba650b0af0a519b69f0c6ded3ce97df0b1961f26a366f9991d2ada0d952e741e` |
| RepoTags | `["wtpy:0.9.9.3-py314-val-20261129t1050z"]` |
| RepoDigests | `[]`（本地构建、从未 push 到 registry，故无 registry digest） |
| Size | `835455383` bytes（≈796.7 MiB） |
| Created | `2026-11-29T19:20:59.871373489+08:00` |

说明：该镜像的**唯一不可变标识是上面的 `Id`**（内容寻址的配置+层摘要）。`RepoDigests` 为空是正常的——
镜像只在本地构建、未推送仓库，推送后才会出现 `repo@sha256:…` 形式的 digest。
它与回滚基线 `sha256:e20a346d2ed1…`（上一轮验证镜像）**不同**，两者不可互相替代。

## 产物

- 本轮 steps：[evidence/docker-run-20261129/steps-final.jsonl](docker-run-20261129/steps-final.jsonl)（91 行全 pass）
- 上一轮（含构建+30）：[evidence/docker-run-20261129/steps.jsonl](docker-run-20261129/steps.jsonl)
- ryzen 原始日志：`~/wt-validation/run-20261129t1050z/{report,logs}`（含 `verify-runtime.log` 的 engines 明细）、`~/wt-validation/logs/accept_final.log`、`accept_final2.log`
