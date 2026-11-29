# Linux (ryzen) 验收复跑矩阵 — 已通过，保留为复跑手册

**结论（2026-11-29）**：同一 `run_repo_acceptance.sh` 在 Windows 3.14.6（732 passed / 10 skipped / 4 xfailed，350 s）
与 ryzen 3.14.10（728 passed / 14 skipped / 4 xfailed，125 s）**均 EXIT=0**。下面保留初始基线
（最初为 7 绿 / 4 红；datahelper、CTA/CTA-review、GA/HFT 修复后转绿）作为对照与复跑依据
（原始证据：`deploy/validation/evidence/linux-native-run-20261129.md`；远程日志 `~/wt-validation/logs/`；
冻结源码 `~/wt-validation/src-20261129t0621z`；解释器 `~/wt-validation/venv-0621z` = CPython 3.14.10）。

## 基线（2026-11-29，未改断言、未放宽 timeout）

| 套件 | ryzen 3.14.10 结果 | 责任模块 | 关键日志 |
| --- | --- | --- | --- |
| tests/abi（`_layout_='ms'` 修复后） | **137 passed**（Windows 与 ryzen 3.14.10 隔离副本均绿；旧包 5 条 warning → 新源码 0；sizeof/dtype 不变） | — | `abi_static_assert2.log` / `suites_matrix.log` |
| tests/analytics | 24 passed | — | `suites_matrix.log` |
| tests/integration | 75 passed, 10 skipped | — | `suites_matrix.log` |
| tests/monitor | 10 passed | — | `suites_matrix.log` |
| tests/monitor_auth | 65 passed | — | `suites_matrix.log` |
| tests/docker_runtime | 124 passed, 12 skipped | — | `suites_matrix.log` |
| C++ ABI static_assert | 编译+运行 OK（gcc/g++ 16.2.0, conda-forge） | — | `abi_static_assert2.log` |
| 13 个 .so 的 3.14 进程内 dlopen | 13/13 OK（GLIBC≤2.17，5 库自报 v0.9.9） | — | probe 证据 |
| forkserver 子进程探针 | PASS（normal/exception/fail-fast 三例，无残留） | — | `forkserver_ga_report.json` |
| tests/datahelper（修复后） | **124 passed, 1 skipped, 4 xfailed**（原 4 红已修；六处 JSON 显式 UTF-8 + 字节级读回；`module_import_clean` 按告警来源归因 + 子进程取证） | — | `fail_summary.log`（修复前） |
| WtCoreDefs `_layout_='ms'` | **已修复**：五结构 `_layout_="ms"`+`_pack_=8` 前移，warning-as-error + AST 守卫，ABI 137 绿；**3.19 移除该选择前需改默认布局**（未验证） | native-abi | — |
| tests/optimizer_ga_hft（修复后） | **Windows 42 passed + 2 skip（×3 次）、ryzen 44 passed**；GA/HFT forkserver 聚焦通过。根因：原生 `WtBtEngine` 同进程二次构造 SIGSEGV(exit 11)，Pool 第二次 map 丢任务重建 worker；改为"一评估一进程"显式 process map | — | `ga_spawn2.log` / `ga_forkserver.log`（修复前） |
| tests/optimizer_cta（修复后） | **Windows 35 / ryzen spawn 35 / ryzen forkserver 35 passed** | — | `fail_summary.log`（修复前） |
| tests/optimizer_cta_review（修复后） | **Windows 34 / ryzen 34 passed**，原 `exitcode=6`（SIGABRT）消失、无残留 | — | `fail_summary.log`（修复前） |
| tests/optimizer_ga_hft_review（修复后） | **36 passed**（HFT 清理 `wait` 异常已修）；新实现**最终独立复审进行中** | ga-hft-review | `fail_summary.log`（修复前） |

## clean-install（已闭环，复跑时照此执行）

从零 venv + 同一锁已验证可装（ryzen，35 包，`pip check`/import 通过）。40 s 内报 `ResolutionImpossible`
是 `pydantic-core` simple 页面（8.26 MB）被截断导致，不是依赖无解；锁未改。稳定参数：

```bash
python -m venv ~/wt-validation/venv-<new-run>
~/wt-validation/venv-<new-run>/bin/python -m pip install --upgrade pip==26.3
~/wt-validation/venv-<new-run>/bin/python -m pip install <wheel> \
  --constraint deploy/docker/constraints.txt --timeout 180 --retries 10
~/wt-validation/venv-<new-run>/bin/python -m pip check
```

## 复跑顺序（每次一条，记录退出码与汇总行）

```bash
cd ~/wt-validation/src-<new-run>
PY=~/wt-validation/venv-0621z/bin/python

# 0) ABI 门与 Linux 加载（必须绿）
bash tests/integration/native/run_abi_static_assert.sh
$PY tests/integration/libs/probe_linux_native.sh ... # 见 probe 用法

# 1) 已绿的套件（回归，不允许变红）
for s in abi analytics integration monitor monitor_auth docker_runtime datahelper; do
  $PY -m pytest tests/$s -q -p no:cacheprovider --no-header; echo "rc=$? suite=$s"
done

# 2) 修复中的套件（逐个跑，先看是否还挂）
$PY tests/... # GA 必须加 timeout，避免再次 14 分钟挂死：--timeout=300
$PY -m pytest tests/optimizer_ga_hft -q --timeout=300
$PY -m pytest tests/optimizer_cta -q --timeout=300
$PY -m pytest tests/optimizer_cta_review -q --timeout=300
$PY -m pytest tests/optimizer_ga_hft_review -q --timeout=300
$PY -m pytest tests/datahelper -q

# 3) 真实 forkserver（不是仅探针）
$PY -m pytest tests/optimizer_ga_hft -q -p forkserver_plugin --timeout=300
```

## 判定规则

- 只有 **11 个套件全绿 + C++ 门通过** 才可再谈整库验收；任何 skip 必须是条件集成并逐条解释。
- **GA 修复后必须按当前完整树整跑**：先等 ga-hft-review 对新实现的最终复审结论，再一次性重跑
  本地 11 套件（`run_repo_acceptance.sh`）、ryzen 11 套件（本文件命令）与 C++ 门；不能沿用修复前的绿色记录。
- 不得删除断言、不得放宽 timeout 来"修绿"；GA 的 `--timeout` 只用于把挂死变成可见失败，不改变断言。
- 失败归属按上表"责任模块"转交，复跑必须在新目录 `~/wt-validation/<module>-fix-*`，禁止改 `~/wtpy` 与共享运行目录。
- 每次复跑记录：套件、通过/失败/skip/xfail、退出码、耗时、日志路径。

## 仍无法在宿主验证的项

- `verify_runtime` 非容器路径：C++ 引擎硬编码 `/var/lib/wtpy/cta`，无 root 时 `Permission denied` → `Aborted`；
  容器内自检与卷属主（uid 10001）仍需 B1 解除。
- Docker 全部（build/digest、镜像内自检、WebSocket、trading profile、token、卷）。
