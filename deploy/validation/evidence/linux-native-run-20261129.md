# Linux 原生验收（ryzen，非 Docker）— 2026-11-29

- 主机: ryzen / Ubuntu 24.04.5 / kernel 6.8.0-151-generic / x86_64 / 8 核
- 解释器: CPython **3.14.10** (conda-forge) `~/wt-validation/venv-0621z`（由 `~/wt-validation/py314` 创建）
- 隔离源码: `~/wt-validation/src-20261129t0621z`（当前工作树，含未跟踪 tests/、deploy/validation）
- C++: conda-forge `gxx_linux-64` → gcc/g++ 16.2.0（无 sudo）；`WONDERTRADER_SRC=/home/ubuntu/wt-linux-verify/wondertrader`
- 安装方式: `pip wheel` 构建 wheel → `pip install <wheel> --constraint deploy/docker/constraints.txt`（wheel-only），另有 pytest 9.2.0 + pytest-timeout 2.4.0
- 未执行: `docker build/up`（B1 未解除）；未下载真实行情；未连接任何柜台

## 1. 通过项

| 项目 | 结果 |
| --- | --- |
| C++ ABI static_assert（headers from WonderTrader v0.9.9） | 编译 + 运行 OK（gcc 16.2.0） |
| tests/abi | 130 passed |
| tests/analytics | 24 passed |
| tests/integration | 75 passed, 10 skipped |
| tests/monitor | 10 passed |
| tests/monitor_auth | 65 passed |
| tests/docker_runtime | 124 passed, 12 skipped（补齐 parsers/traders 后） |
| forkserver 子进程探针 | PASS：normal/exception/fail-fast 三例，`start_method=forkserver`，无残留 |
| 13 个 shipped .so 的 3.14 进程内 dlopen | 13/13 OK，GLIBC≤2.17，5 porter `v0.9.9`（见 `linux-native-probe-ryzen-py314.txt`） |

## 2. 失败项（真实 Linux 失败，未改断言）

### 2.1 tests/optimizer_ga_hft — 真实 GA 优化任务挂死

- 现象: `test_run_ga_optimizer_uses_spawn_workers` 打印“开始执行遗传算法优化…”后不再前进；pytest 进程 14 分钟仅 1s CPU，`multiprocessing.spawn` 子进程 0 CPU 且不断被重建。
- spawn 与 forkserver 两种上下文**都挂**（forkserver 下另加 `-p forkserver_plugin`：`test_spawn_context_is_spawn_and_cached` 因断言 spawn 而 FAILED，属预期；真实运行用例同样卡住直到 pytest-timeout 触发）。
- 清理: `pkill -TERM` 后 spawn 子进程与 pytest 进程归零（0/0），无残留；日志 `~/wt-validation/logs/ga_spawn2.log`、`ga_forkserver.log`。

### 2.2 tests/optimizer_cta — 5 failed

```
FAILED test_fail_fast.py::test_real_go_fails_fast_and_kills_the_busy_worker
FAILED test_go_failure.py::test_go_propagates_worker_exception
FAILED test_go_integration.py::test_go_runs_minimal_real_cta_optimization
FAILED test_go_integration.py::test_go_more_workers_than_groups
FAILED test_go_integration.py::test_go_repeated_runs_are_independent
```

### 2.3 tests/optimizer_cta_review — 3 failed（worker SIGABRT）

```
FAILED test_real_runs.py::test_repeated_go_on_the_same_instance
FAILED test_real_runs.py::test_marker_and_summary_csv_semantics
FAILED test_real_runs.py::test_review_owned_strategy_module_runs_under_spawn
原因: RuntimeError: 参数优化任务执行失败: Worker[1]异常退出(exitcode=6)  # SIGABRT，wtpy/apps/WtCtaOptimizer.py:689
```

### 2.4 tests/optimizer_ga_hft_review — 1 failed

```
FAILED test_review_hft_cleanup.py::test_wait_failure_reaps_workers_and_raises
```

### 2.5 tests/datahelper — 4 failed

```
FAILED test_dh_baostock.py::test_module_import_is_clean
FAILED test_dh_baostock.py::test_dmp_code_list_file_is_utf8
FAILED test_dh_rqdata.py::test_dmp_code_list_file_is_utf8
FAILED test_dh_tushare.py::test_dmp_code_list_file_is_utf8
```

## 3. 受限/不能覆盖（准确记录）

- **verify_runtime 非容器运行不可完成**: `state-dir` 检查可被受控目录替换，但 C++ 引擎自身硬编码 `/var/lib/wtpy/cta`，
  无 root 时直接 `boost::filesystem::create_directories: Permission denied` → `Aborted (core dumped)`。
  已记录，容器内自检仍需等 B1；本机 uid≠10001，卷属主语义也无法在宿主验证。
- **Docker 侧全部未执行**（B1: docker.sock permission denied）：无缓存构建、镜像内 verify_runtime、`/hasbt`、真实 WebSocket、
  trading profile 固定数据模拟、VAL-16 卷属主、VAL-17 token 认证。
- 观察（非仓库缺陷）: 在**全新** venv 里 `pip install wheel --constraint deploy/docker/constraints.txt` 报
  `ResolutionImpossible`（`pydantic-core==2.50.5` 在该环境无可用发行版），而同版本依赖在复用 venv 中安装成功；
  本次验收使用后者（43 个包，pydantic 2.14.4 / pydantic-core 2.50.5）。

## 4. 原始日志位置（ryzen）

```
~/wt-validation/logs/abi_static_assert2.log      ABI 编译+运行
~/wt-validation/logs/suites_matrix.log          10 个套件汇总（含 abi/analytics/integration/monitor/monitor_auth）
~/wt-validation/logs/fail_summary.log           失败用例清单
~/wt-validation/logs/ga_spawn2.log              GA spawn 挂死现场
~/wt-validation/logs/ga_forkserver.log          GA forkserver 对照
~/wt-validation/logs/forkserver_ga_report.json  插件替换证据（start_method / children）
~/wt-validation/logs/details.log                forkserver 探针 + verify_runtime 受限输出
~/wt-validation/logs/venv_install.log           生产约束安装（复用 venv）
~/wt-validation/logs/repo_acceptance2.log       整库 harness（因 GA 挂死未跑完）
```
