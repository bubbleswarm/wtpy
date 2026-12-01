# T07 独立离线回归验收报告（第 2 轮：修复后复核）

- 任务：`task-7`（T07 执行独立离线回归），owner `eltdx-qa-offline`，**未参与 T01–T06 及修复轮任何实现**。
- 本轮执行：2026-11-30 16:32–16:45 +08:00；仓库 `D:\code\wtpy`，HEAD `edd559160d09f40f3405e4c1818688b03a7da2f5`（修复均以未提交工作树形式存在）。
- 上一轮：2026-11-30 13:16–13:30（证据保留在 `outputs/eltdx/offline/evidence/round1/`）。
- 写范围：仅 `docs/validation/eltdx/offline/` 与 `outputs/eltdx/offline/`；产品代码、测试、compose、Dockerfile、文档正文均未改动（§7 有 git 快照核对）。
- **结论一句话**：修复轮新增 114 项测试后，六目录联合一次跑 **676 收集 / 669 通过 / 6 跳过 / 1 失败**；唯一失败仍是**既有 D1**（`compose.yaml` monitor 端口脱离 loopback，P1，非 eltdx 模块）。eltdx 自身 0 失败、0 跳过、0 新增缺陷，但 G3「无阻断/严重缺陷」因 D1 未清零仍**不通过**。报告完成 ≠ 缺陷不存在。

## 1. 环境（第 2 轮）

| 项 | 值 |
| --- | --- |
| 主机 | Windows 11 26100 / AMD64（MSYS bash） |
| 解释器 | `D:\code\wtpy\.venv\Scripts\python.exe`，CPython 3.14.6 (MSC v.1944 64bit) |
| pytest | 9.2.0（pytest-timeout 2.4.0） |
| 依赖 | numpy 2.5.5、pandas 3.1.1、PyYAML 6.0.4 |
| eltdx 轮子 | **未安装**（真实链路仍由 mock 覆盖） |
| Docker daemon | 本轮不可达（Docker Desktop Linux engine 管道缺失）；第 1 轮同机曾探测到 29.8.2 —— 这正好说明 D2 的硬编码 skip 与环境无关 |
| 网络 | 全程离线，未访问主站/上游行情/外网 |

采集：`outputs/eltdx/offline/evidence/round2/env.txt`。

## 2. 一次性联合 pytest（六目录，两个结果集）

```bash
P=.venv/Scripts/python.exe
DIRS="tests/integration/eltdx_parser tests/integration/eltdx_history tests/integration/eltdx_f10 \
      tests/integration/eltdx_end_to_end tests/unit/eltdx_common tests/docker_runtime"
$P -m pytest $DIRS -q -rA -p no:cacheprovider                      # ① 含既有 loopback 用例
$P -m pytest $DIRS -q -rA -p no:cacheprovider \
   --deselect tests/docker_runtime/test_compose_contract.py::test_ports_are_published_on_loopback_only   # ②
```

| 轮次/结果集 | 收集 | 通过 | 失败 | 跳过 | 反选 | 耗时 | 退出码 | 日志 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 第 1 轮 ① 含 loopback | 562 | 555 | 1 | 6 | 0 | 12.91s | 1 | `evidence/round1/joint_with_loopback.log` |
| 第 1 轮 ② 不含 | 561 | 555 | 0 | 6 | 1 | 13.98s | 0 | `evidence/round1/joint_without_loopback.log` |
| **第 2 轮 ① 含 loopback** | **676** | **669** | **1** | **6** | 0 | 23.70s | 1 | `evidence/round2/joint_with_loopback.log` |
| **第 2 轮 ② 不含** | **675** | **669** | 0 | **6** | 1 | 24.53s | 0 | `evidence/round2/joint_without_loopback.log` |

分目录通过数（第 2 轮 ①）：

| 目录 | 第 1 轮 | 第 2 轮 | 增量 | 跳过 |
| --- | --- | --- | --- | --- |
| `tests/integration/eltdx_parser` | 27 | **36** | +9（新增 native safety 等） | 0 |
| `tests/integration/eltdx_history` | 60 | **75** | +15 | 0 |
| `tests/integration/eltdx_f10` | 46 | **99** | +53（collector/downloads/真实形状/schema v2/source adapter） | 0 |
| `tests/integration/eltdx_end_to_end` | 22 | **26** | +4 | 0 |
| `tests/unit/eltdx_common` | 193 | **220** | +27（adjustment 等） | 0 |
| `tests/docker_runtime` | 207(+1 失败) | **213(+1 失败)** | +6（新增 dtcfg.eltdx 契约测试） | 6 |
| 合计 | 555(+1) | **669(+1)** | **+114** | 6 |

**关键跳过检查**：6 个 eltdx 目录 **0 跳过**；6 个 skip 全部来自 docker_runtime 的既有环境限制（4 个硬编码容器用例 D2、egg-info 缺失、posix-only LP64 D7）。修复轮没有用 skip/xfail 掩盖失败：eltdx 测试树中唯一 skip 路径是 `eltdx_history/conftest.py` 的原生库探测，本轮未触发。

**唯一失败**（两轮相同，D1）：

```text
FAILED tests/docker_runtime/test_compose_contract.py::test_ports_are_published_on_loopback_only
AssertionError: monitor publishes '${WTPY_MONITOR_HOST_PORT:-8099}:8080' beyond loopback
```

## 3. 既有回归（第 2 轮全绿）

| 套件 | 命令 | 结果 | 耗时 | 日志 |
| --- | --- | --- | --- | --- |
| ABI | `pytest tests/abi -q -rA` | **137 passed** | 4.49s | `evidence/round2/reg_abi.log` |
| integration/offline | `pytest tests/integration/offline -q -rA` | **4 passed** | 1.17s | `evidence/round2/reg_integration_offline.log` |
| datahelper | `pytest tests/datahelper -q -rA` | **124 passed, 1 skipped, 4 xfailed** | 3.91s | `evidence/round2/reg_datahelper.log` |
| integration 全树 | `pytest tests/integration -q -rA` | **320 passed, 1 skipped**（第 1 轮 239） | 23.13s | `evidence/round2/reg_integration_all.log` |

4 个 xfail 为既有已知缺陷（tushare 期货 trans_code 丢月份 ×2、rqdata dmp bars 取列错 ×2），已在测试中显式标记；1 个 datahelper skip 为 tqsdk 真实 SDK（需 `.venv-tqsdk314` 且联网，D4）；integration 1 个 skip 为无 C++ 编译器（D5）。

## 4. 全仓库 pytest tests（收集阻塞，按要求记录不修）

```bash
$P -m pytest tests -q --collect-only        # 1242 collected, 2 errors, exit 2
$P -m pytest tests -q -rA -p no:cacheprovider \
   --ignore=tests/analytics --ignore=tests/integration/abi   # 去阻塞实跑
# 1 failed, 1197 passed, 11 skipped, 4 xfailed in 383.77s  (第 1 轮 1083 passed)
```

两个既有收集阻塞（与 eltdx 无关，D3）：`tests/analytics` 的非顶层 `pytest_plugins`；`tests/abi/test_ctypes_layout.py` 与 `tests/integration/abi/test_ctypes_layout.py` 同名 import mismatch。去阻塞实跑后唯一失败仍是 D1；11 个 skip 明细与第 1 轮完全一致。

## 5. 静态检查与 diff 复核

- 对 `wtpy/apps`（含 `eltdx_f10`）、四个 eltdx 集成目录、`tests/unit/eltdx_common`、`tests/docker_runtime`、`demos/datakit_eltdx`、`tests/fixtures`、`deploy/docker` 共 **111** 个 `.py` 逐文件 `compile(src, path, "exec")` → **0 语法错误**（第 1 轮 95 个，本轮 +16）。用 `compile()` 而非 `compileall`，避免向产品树写 `__pycache__`。
- 抽查修复轮新增/改写的高风险面：`wtpy/apps/eltdx_f10/downloads.py` 具备附件白名单、禁重定向、大小上限与 enable 开关；`tests/integration/eltdx_f10/test_attachments.py` 覆盖 `../../etc/passwd`、`../exe` 等路径逃逸输入；F10 落库仍由 `EltdxStorage` 单写者锁约束。
- `git diff --stat HEAD` 全程不变（13 files changed, +339/−2308）。

## 6. 缺陷清单（本轮复核后状态）

| ID | 级别 | 状态 | 归属 | 摘要 |
| --- | --- | --- | --- | --- |
| **D1** | **P1** | **仍开放（两轮均复现）** | deploy/docker | `compose.yaml` monitor 端口 `0.0.0.0:8099`，既有守卫用例失败；管理控制台（内置超管）暴露到局域网 |
| D2 | P2 | 既有，未变 | T08 / docker_runtime | 4 个容器验收用例**硬编码** `@pytest.mark.skip`，与环境无关（本轮 daemon 不可达、上轮可达均 skip） |
| D3 | P2 | 既有，未变 | 测试基础设施 | 全仓 `pytest tests` 收集 2 个错误，无法一条命令跑完（收集数 1128→1242） |
| D4 | P3 | 既有（设计内） | datahelper | tqsdk 真实 SDK 用例按设计 skip |
| D5 | P3 | 既有 | ABI | 无 C++ 编译器，static_assert 未编译 |
| D6 | P3 | 既有 | docker_runtime | 模块 docstring 指向已归档的 `docs/python-3.14-docker-review.md` |
| D7 | P3 | 既有 | ABI | LP64 断言在 Windows 跳过 |
| **D8** | **P3** | **本轮新记录** | 修复轮执行者 | 仓库根残留 `f10-att-lh0cmdoa/`、`f10-att2-cp3m3kqu/`（含 SQLite 与 `.writer.lock`，未跟踪且未被 .gitignore 覆盖）；本轮 pytest 前后未跟踪集合 diff 为空，**不是测试产物**，系手工验证残留 |

详见 [defect-list.md](defect-list.md)。

## 7. 写范围与 Git 核对

- 本轮开始与结束时各取一次 `git status --porcelain=v1` 快照并 diff：**rc=0（无差异）**，即 QA 未新增/修改任何受跟踪文件，也未产生新的未跟踪路径（新增文件仅在 QA 两个目录内）。
- `git diff --stat HEAD` 两轮一致：13 files changed, 339 insertions(+), 2308 deletions(-)。
- 未修改产品代码、测试、compose、Dockerfile 或任何文档正文；`.gitignore` 未改。
- 证据目录命名注意：`.gitignore` 的 `Logs` 模式会忽略任意 `logs` 目录，因此证据放 `evidence/roundN/`。

## 8. 覆盖边界（未验证项，交 T08/T09/T10）

1. 未构建/运行任何镜像（`Dockerfile.eltdx`、`compose.eltdx.yaml`、容器自检、非 root/卷/网络隔离仅静态契约验证）→ T08。
2. `eltdx` 轮子未安装 → 真实 TdxClient、7709、主站切换、断线恢复的真实网络行为未验证 → T09。
3. 历史/F10 仅 mock + 本地 SQLite；真实上游分页、字段单位、业务日期、除权因子实际供数未对账 → T10。
4. 附件下载的真实 HTTP 只验证了策略与 mock 传输，未对真实站点验证 → T10。
5. Windows 主机限制：LP64 断言、C++ 静态断言、forkserver 用例未执行。

## 9. 判定与建议

- **G3 出口门：不通过（两轮一致）**。唯一原因 D1（P1）未清零；eltdx 交付本身 669/669 通过、0 跳过、修复轮无新增失败。
- 修复轮质量：新增 114 项测试全部通过，无新增失败、无新增 skip/xfail 掩盖，未见回归。
- 建议：
  1. D1 需 deploy/docker owner 定性（回退 loopback，或走安全评审后由 owner 同步用例与文档）；复测命令见 defect-list。
  2. D8 由修复轮执行者清理 `f10-att-*` 并在 `.gitignore` 增加忽略规则；不要留在仓库根。
  3. D2/D3 进 T11 或测试基础设施 backlog；D4–D7 登记为已知限制。
  4. T08 必须在真实 daemon 上把 4 个容器用例变为执行态。

## 10. 证据索引

| 路径 | 内容 |
| --- | --- |
| `outputs/eltdx/offline/evidence/round2/joint_with_loopback.log` / `joint_without_loopback.log` | 本轮联合 ①②完整 `-rA` |
| `evidence/round2/reg_{abi,integration_offline,datahelper,integration_all}.log` | 本轮既有回归 |
| `evidence/round2/repo_collect_all.log` / `repo_run_minus_blockers.log` | 全仓收集阻塞 / 去阻塞实跑 |
| `evidence/round2/repro_loopback_failure.log` | D1 最小复现 |
| `evidence/round2/env.txt` / `summary.json` | 环境与机器可读汇总（含轮次增量） |
| `evidence/round1/*` | 第 1 轮全部原始证据（保留对照） |
| [commands.md](commands.md) | 全部命令原文 |
