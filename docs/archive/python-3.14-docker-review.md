# Python 3.14 / Docker 运行时 独立审查（第二轮：交叉核对 + 修复验证）

审查对象（只读）：Dockerfile、compose.yaml、deploy/docker/verify_runtime.py、deploy/docker/README.md、
deploy/docker/constraints.txt、deploy/docker/env.example、deploy/docker/run_*.py、.dockerignore、
setup.py、requirements.txt、requirements-test.txt。
本轮新增/更新仅限 tests/docker_runtime/ 与本报告；未修改任何生产文件。

## 0. 结论摘要

- D1 撤销：cffi / pycparser / platformdirs 确实是 Linux 运行时闭包成员，dependency-audit 的
  manylinux dry-run 结论正确；我上一轮基于本地 .wheels 缓存得出的“伪 pin”判断错误，
  原因是本地缺 moocore 的 wheel，其 requires_dist 不可见（证据链见第 2 节）。
- 上一轮的 D2（命名卷属主）、D3（构建上下文缓存）、D4（token 依赖 pycryptodome）、
  D5（logcfg 相对路径）、D6（abi_spec 缺失仍报 ok）、D7（env.example 不一致）在当前快照中均已修复，
  并由 tests/docker_runtime/ 的独立测试固定（第 3 节）。
- 构建期网络鲁棒性（ryzen 实测 ResolutionImpossible 的定性）：索引页截断导致的假冲突，不是锁错误；
  Dockerfile 已加 PIP_DEFAULT_TIMEOUT=180 / PIP_RETRIES=10 + 显式 --timeout/--retries + 一次整体重试，
  deploy/validation/scripts/40_native_py314.sh 也已按同一策略加固（含可选 wheelhouse），见 4.4。
- 最终本地复跑（无 daemon）：tests/docker_runtime 134 passed / 0 failed / 5 skipped；
  tests/monitor_auth 65 passed；tests/monitor 10 passed；audit_pin_closure OK；compose config exit 0。
- 本地放行结论见第 8 节：功能与验证脚本侧均无红项，可放行到容器验证阶段。

## 1. 审查边界

- Docker 客户端 29.8.2 存在，但 daemon 不可达（npipe 连接失败），因此 docker build / run / compose up
  一律未执行；docker compose --profile trading config 属客户端解析，已执行且退出码 0。
- 解释器固定 D:/code/wtpy/.venv/Scripts/python.exe（CPython 3.14.6），未创建环境、未安装任何包。
- 判断依据是发行版元数据（本地 wheel METADATA + PyPI JSON 快照），不是本机已安装的包。

## 2. D1 撤销记录：cffi / pycparser / platformdirs 的正确归属

上一轮审计只看 .wheels/ 的 44 个 wheel，得到“闭包 32 项、3 个伪 pin”。问题出在
moocore==0.3.2 没有本地 wheel：它由 deap 1.4.4 依赖，是真实闭包成员，但缺少元数据时
其下游依赖不可见，于是 cffi / platformdirs（以及 pycparser）被误判为“无人依赖”。

补充 PyPI JSON API 的权威元数据后（快照保存于 tests/docker_runtime/data/pypi_metadata.json，
含检索日期与 API 源）：

| 包 | 版本 | requires_dist（原文） |
| --- | --- | --- |
| moocore | 0.3.2 | cffi>=1.17.1, numpy>=1.24, platformdirs |
| cffi | 2.1.1 | pycparser; implementation_name != "PyPy" |
| pycparser | 3.12 | 无 |
| platformdirs | 4.14.9 | 无 |
| packaging | 26.4 | 无（由 wheel 0.48.0 的 packaging>=24.0 引入） |
| pip | 26.3 | 无 |

闭包链：setup.py 直接 pin -> deap -> moocore -> {cffi -> pycparser, platformdirs}，
再加 packaging（build toolchain）与 pip/setuptools/wheel，与 constraints.txt 的
35 行（34 行运行时闭包 + packaging）完全一致：

~~~text
$ python tests/docker_runtime/audit_pin_closure.py
target: Linux x86_64, CPython 3.14.10 (markers evaluated for the container)
build tool pins (Dockerfile): {'pip': '26.3', 'setuptools': '84.2.1', 'wheel': '0.48.0'}
direct pins (setup.py): 14
constraints pins:       35
resolved closure:       38
external metadata:      6 entries (https://pypi.org/pypi/<name>/<version>/json)
OK: constraints.txt equals the closure of setup.py direct pins plus the Dockerfile build toolchain, with matching versions.
~~~

完整 44 个本地 wheel 清单、6 条外部元数据、38 项闭包（含 required_by 与元数据来源）
已生成到 tests/docker_runtime/data/pin-closure-evidence.md（113 行）。

方法学教训（已固化进测试）：缺少某个发行版元数据时，不能把“没看到依赖边”当成“没有依赖边”。
审计工具在没有本地 wheel 时退化到外部元数据，两者都没有才标记 unresolved；
test_every_constraint_pin_is_reachable_from_the_declared_roots 要求每个 pin 都有可追溯的
requiring chain，任何未来的孤立 pin 都会被指名报错。

## 3. 已修复并由测试固定（本轮逐项审查）

### 3.1 命名卷占位与真实写入探测（D2）

Dockerfile 现在对 6 个状态目录逐一创建 .keep，并且顺序正确：

~~~text
RUN mkdir -p /var/lib/wtpy/{storage,run,datakit,cta,monitor,deploy} \
 && touch /var/lib/wtpy/storage/.keep  (同样 6 条) \
 && chown -R wtpy:wtpy /var/lib/wtpy /opt/wtpy
USER 10001:10001
~~~

- touch 在 chown 之前 → 占位文件最终属主为 wtpy(10001)；
- USER 在 chown 之后 → chown 以 root 执行，不会因权限失败；
- verify_runtime.check_state_directories() 三重断言：目录存在、.keep 存在且 st_uid == 运行时 uid、
  并以 tempfile.mkstemp 做真实写入后删除；任一失败即 RuntimeError（旧卷 root:root 会响亮失败）。
- STATE_DIRECTORIES 与 compose 的 6 个命名卷目标集合一致（测试交叉校验，防止两边漂移）。

固定测试：test_state_directories_are_seeded_for_fresh_named_volumes、
test_self_check_watches_the_same_state_directories_as_compose、
test_keep_markers_are_chowned_after_creation_and_before_dropping_privileges。

### 3.2 引擎日志配置（D5）

check_engines 先解析 source_root = Path(__file__).resolve().parents[2]，用绝对 Path 拼出
deploy/docker/config/cta/logcfg.yaml 与 demos/cta_fut_bt/logcfgbt.yaml，先校验文件存在，
再 os.chdir(source_root) 让原生 porter 按相对路径打开，输出到临时目录并在 finally 中
os.chdir(previous_cwd) + 清理临时目录。即日志配置不再依赖调用者的 cwd。

固定测试：test_engine_log_profiles_ship_inside_the_image（AST 重建 Path 拼接链，逐个断言存在于
构建上下文）、test_check_engines_does_not_depend_on_the_caller_working_directory。

### 3.3 abi_spec 缺失必须失败（D6）

check_struct_layouts 仍返回 status=unavailable（保持可读诊断），但 main() 在 status != ok 时
直接抛 RuntimeError("required ABI struct layout verification is unavailable")，因此
「缺 spec 仍报 status ok」的路径已被堵住；README 第 33 行同步声明该 spec 是必需项。

固定测试：test_missing_abi_spec_fails_the_self_check（把前置检查全部桩掉后调用 main()，断言抛错，
证明是 main 级失败而不是被其它检查掩盖）、test_struct_layout_status_reports_the_degradation。

### 3.4 构建上下文排除（D3）

.dockerignore 现含 .venv/、.venv-tqsdk314/（含根路径变体）、.pylibs*/、.wheels/、.pytest_cache/、
pytest-of-*/、pip-*/、tmp*/、.tmp*/、sa4*/、*.py[cod]、*.egg-info/、__pycache__/、
wtpy/wrapper/{x64,x86}/、*.db、.env、.git/；同时不排除构建必需项。

固定测试：test_no_virtual_env_enters_the_build_context（.venv 与 .venv-tqsdk314 两个参数）、
test_no_local_cache_or_scratch_directory_enters_the_build_context（聚合断言，失败时列出全部泄漏项）、
test_required_build_inputs_survive_dockerignore（16 个必需路径逐条存在且未被忽略）、
test_non_linux_wrappers_are_excluded、test_vcs_and_secret_material_is_excluded、
test_linux_native_libraries_are_not_excluded。

### 3.5 token 后端的安装路径（D4）

pycryptodome==4.6.0 现为第 14 个直接 pin（setup.py REQUIRED 与 requirements.txt 同步），
并进入 constraints.txt；PyPI 侧确认存在 cp39-abi3-manylinux2014_x86_64 wheel（requires_python>=3.9），
因此 cp314 Linux 安装无需编译器、无运行期依赖。

固定测试：test_requirements_txt_mirrors_setup_py、test_every_direct_pin_is_mirrored_by_constraints、
test_token_backend_is_installed_by_an_install_path（关键：只写进 constraints 不算安装，必须出现在
setup.py / requirements.txt / Dockerfile 显式安装之一）、
test_monitor_uses_pycryptodome_for_token_protection。

### 3.6 数量与文档漂移护栏

- test_constraints_header_matches_setup_py：头部「34 rows / 14 direct pins」必须等于
  实际 pin 数 - 1 与 setup.py 直接 pin 数（当前 constraints 35 行、setup 14 项，已一致）。
- test_documented_pin_counts_match_constraints：README 的「35 个锁包」必须等于实际 35。
- test_self_check_verifies_every_pin：桩掉 pip check 与元数据后，断言
  constraints_pins_verified == 35 且 wtpy_metadata_pins_verified == 14（端到端比对数量）。
- test_test_tooling_does_not_leak_into_the_production_lock：requirements-test.txt 的
  colorama/iniconfig/packaging/pluggy/pygments/pytest/pytest-timeout 不得进生产锁
  （packaging 是唯一允许的例外，因 wheel 0.48.0 依赖它）。
- test_pin_closure 的 test_every_constraint_pin_is_reachable_from_the_declared_roots：
  每个 pin 都必须有 requiring chain（本次 D1 误判的根因已被这条固化）。

## 4. 仍存在的问题与必须容器验证项

### 4.1 三项历史红项均已闭环（本地无红项）
1. 消费方 token 分支 TypeError（已由 monitor-auth 修复，责任项：monitor / WtMonSvr）
   旧的 check_auth 把 AES_Decrypt() 返回的 JSON 字符串当 dict 索引；现为
   tokeninfo = json.loads(AES_Decrypt(seckey, token))（WtMonSvr.py:148），并新增了
   密钥长度前置校验：enable_token 要求 UTF-8 后 16/24/32 字节，否则启动即 ValueError（:411-419）；
   内置默认密钥同步改为 16 字节，README 记录「换密钥即作废旧 token」。
   我保留的回归测试 test_check_auth_decodes_the_token_payload_before_indexing 现已转绿。
2. 本地元数据陈旧（已解决，转为永久护栏，责任项：本地 editable 安装）
   仓库根 wtpy.egg-info/requires.txt 是旧构建产物（13 pin），pytest 把仓库根放在 sys.path 最前，
   importlib.metadata 因而命中 egg-info 而非 site-packages 的 14 pin dist-info。重生成后：
   cwd=D:/code/wtpy 与 cwd=D:/ 两种情形 requires("wtpy") 均为 14 且含 pycryptodome，
   pip check = No broken requirements found。
   固化为两条护栏：test_installed_wtpy_metadata_matches_setup_py 与
   test_repo_egg_info_metadata_matches_setup_py（后者会指名提示重新生成 egg-info）。
   egg-info 是被 .gitignore 忽略的构建产物，不属于生产文件；引用本地自检报告前须确认
   wtpy_metadata_pins_verified=14。
3. validation 脚本的 pip 传输韧性（已由 ryzen-deployment 修复，责任项：validation scripts）
   现 export PIP_DEFAULT_TIMEOUT（默认 180）与 PIP_RETRIES（默认 10），并构造 PIP_NET 数组，
   toolchain 与 wtpy 两次 pip install 都带 --timeout/--retries；VAL_WHEELHOUSE=<dir> 时改走
   --no-index --find-links（完全不联网），目录不存在直接 VAL-04h fail（不会偷偷回退联网），
   目录内有 wtpy-*.whl 时安装 wheel 而非源码目录；validation.env 与 README 12.1 已记录原因。
   我把测试收紧为可回归的形式：必须 export 两个变量、显式带 --timeout/--retries、每一条
   -m pip install 都带 PIP_NET 或 --timeout，且 wheelhouse 必须 --no-index --find-links + 目录缺失即失败。

### 4.2 必须容器验证（本机无 daemon，不做断言）

1. 全新命名卷首次挂载时 Docker 是否把 .keep 属主复制进卷（机制确定，需实测；
   已提供 test_container_verification 的复现命令）。
2. docker compose run --rm --no-deps monitor 的自检退出码是否为 0（尤其 check_state_directories
   与 check_engines 在容器内的实际表现）。
3. 带 WTPY_MONITOR_TOKEN 时 /hasbt 健康检查是否仍 healthy，且鉴权接口返回 200（该路由不校验 token；
   token 分支已修复为 json.loads(AES_Decrypt(...)) 并加了密钥长度校验，需容器内复验端到端）。
4. datakit/cta 共享 /var/lib/wtpy/run/exchange.membin 是否需要 ipc: host（README 已声明待验证）。
5. 基座镜像镜像层面事实：digest 与 python:3.14.10-slim-bookworm 的对应关系、滚动 tag 是否仍指向
   同一 index、slim 镜像内 ldd 是否存在、pip 26.3 / setuptools 84.2.1 / wheel 0.48.0 /
   packaging 26.4 的可获取性。

### 4.3 仍存在的小问题

- D8（低）：COPY . . 仍在 pip install . 之后，源码进镜像两次，多一层且缓存失效代价变大；
  功能无影响（安装副本与源码一致）。
- 可选加固（非缺陷）：monitor 可加 read_only: true + tmpfs；可加 pids_limit/mem_limit；
  verify_runtime 可在非 Linux 上显式拒绝运行（现在会以 ldd is not available 失败）。

### 4.4 构建期索引传输韧性（ryzen 实测的 ResolutionImpossible 定性）

结论：那不是锁错误，是索引页传输截断；不改 constraints.txt。证据（ryzen，CPython 3.14.10、
pip 26.3、glibc 2.39、无代理）：

1. 用 frozen 源目录的 wheel + deploy/docker/constraints.txt 在全新 venv 安装：EXIT=0，装成 35 个发行版
   （含 pydantic-core-2.50.5、pycryptodome-4.6.0），pip check 干净，import 版本符合预期 —— 证明锁本身可解、
   不依赖预装包。
2. https://pypi.org/simple/pydantic-core/ 索引页 8,259,896 B；curl -m 40 连续 5 次中 4 次在 2.5–6.0 MB 处
   被切断（rc=28），仅 1 次完整。pip 读到截断页时该项目零候选，于是报
   "no matching distributions available for your environment: pydantic-core" → ResolutionImpossible。
3. 平台/发布侧已排除：118 个 cp314 标签、31 个 manylinux_2_17_x86_64；pydantic-core 2.50.5 的 140 个文件
   0 yanked 且含 cp314 manylinux2014_x86_64 wheel；pip 26.2.2 与 26.3 均可解析。
4. 本机实机核对 pip 26.3 默认值（读 pip._internal.cli.cmdoptions）：--timeout 15 s、--retries 5、
   --resume-retries 5 —— 与 8.26 MB 的索引页组合确实容易被截断。

Docker/镜像侧现状（已落地）：Dockerfile ENV 加 PIP_DEFAULT_TIMEOUT=180、PIP_RETRIES=10；项目安装命令加
--only-binary=:all: --timeout 180 --retries 10，并对整条安装命令叠加一次整体重试；README 记录
"先判定传输、不要改锁"与 wheelhouse（pip download → --no-index --find-links）预案。
仍缺：deploy/validation/scripts/40_native_py314.sh（ryzen 原生验证链路）没有同样设置，对应测试
test_native_validation_install_is_resilient_to_a_slow_index 仍红，责任项为 validation scripts。

## 5. 实测证据（最终复跑，无 daemon）

~~~text
$ docker compose --profile trading config      # 客户端解析，无需 daemon
exit 0；monitor/datakit/cta、6 个命名卷、healthcheck、127.0.0.1:8099->8080 展开正确

$ python tests/docker_runtime/audit_pin_closure.py
OK: constraints.txt equals the closure（14 direct + 35 constraints + 38 resolved off wheel-only dry-run）

$ python -m pytest tests/docker_runtime -q
134 passed, 5 skipped
  跳过：4 项需要 Docker daemon + 1 项 posix-only LP64 断言

$ python -c "from pip._internal.cli.cmdoptions import timeout, retries; ..."  # 实机核对 pip 26.3 默认值
pip 默认：--timeout 15 s，--retries 5，--resume-retries 5（pydantic-core 索引页 8.26 MB，易被截断）

$ python -m pytest tests/monitor_auth -q        # 认证交叉验证
65 passed

$ python -m pytest tests/monitor -q             # PushSvr 交叉验证
10 passed
~~~

静态断言（无需容器，全部通过）：

- 39 个 wtpy/wrapper/linux/**/*.so 均为 ELF64 / x86-64 / ET_DYN；DT_NEEDED 只含 bookworm 提供的
  soname 加 libssl.so.10 / libcrypto.so.10，且只有两个 USTP 库需要这两个，恰好等于
  verify_runtime 的豁免集合；4 个 porter 均导出 get_version。
- ldd 豁免的行为测试 6 项：多缺一个依赖 / rc!=0 / 其他库缺依赖 / 仅含 not found 字样但不可解析
  → 全部按预期失败（豁免不会误放行）。
- abi_spec：5 个结构体共 106 字段（62+12+12+10+10）、PACK=8，且缺失即自检失败。
- constraints 解析忽略注释（含行内注释）与空行，拒绝宽松写法；运行期路径由 COPY . . 提供
  /opt/wtpy/src/deploy/docker/constraints.txt，/tmp 回退路径亦有测试。
- 离线 pip wheel 构建（上一轮，仍有效）：wheel 235 项，含 monitor/static 45 个文件与
  wrapper/linux 39 个 .so（4 个 porter），证明 site-packages 副本足以支撑 check_assets /
  check_ctypes_porters / check_native_libraries。

## 6. 测试资产与复现

| 文件 | 职责 |
| --- | --- |
| _support.py | 常量、pin 解析、.dockerignore 匹配、verify_runtime 的 stub 装载夹具 |
| audit_pin_closure.py | 离线闭包审计（本地 wheel + 外部元数据 + 证据输出） |
| elf_needed.py | ELF64 解析：DT_NEEDED / RUNPATH / 动态符号 |
| test_pins_and_constraints.py | 集合一致性、数量漂移、注释解析、14/35 端到端比对、测试锁隔离、本地元数据新鲜度 |
| test_pin_closure.py | constraints == 闭包、每个 pin 的 requiring chain、moocore 争议链、证据完整性 |
| test_dockerfile_contract.py | digest/tag、constraints 用法、非 root、CMD、层顺序、apt 清理 |
| test_dockerignore_context.py | venv/缓存不得入上下文；必需文件不得被排除 |
| test_verify_runtime_logic.py | ldd 解析与 USTP 豁免严格性、pin 校验、ABI 分支、路径可达性、Windows/Linux 边界 |
| test_native_so_deps.py | 39 个 .so 的 ELF 头、soname 白名单、豁免与现实一致、porter 导出 get_version |
| test_compose_contract.py | profile/端口/healthcheck/加固/挂载源存在/卷覆盖可写目录 |
| test_runtime_gaps.py | 状态目录占位与 compose 一致性、chown 顺序、logcfg 存在于构建上下文、cwd 独立性、abi_spec 必需、token 分支 |
| test_container_verification.py | 需要 daemon 的 4 项（skip + 复现命令） |
| data/pypi_metadata.json | 外部元数据快照（含 provenance） |
| data/pin-closure-evidence.md | 44 wheel 清单 + 外部元数据 + 38 项闭包 + 判定 |

复现命令：

~~~text
D:/code/wtpy/.venv/Scripts/python.exe -m pytest tests/docker_runtime -q
D:/code/wtpy/.venv/Scripts/python.exe tests/docker_runtime/audit_pin_closure.py
~~~

## 7. 快照（最终结论对应文件哈希，sha256 前 8 位）

~~~text
a2896a89  Dockerfile                         (PIP 超时/重试 + wheel-only + 一次整体重试)
0c153537  compose.yaml
4bf0642d  deploy/docker/constraints.txt      (35 pin：34 运行期 + packaging)
612600ea  deploy/docker/verify_runtime.py    (check_state_directories / logcfg / abi 必需)
c4afdab5  deploy/docker/README.md            (35 包 / 14 pin / token 认证 / 索引截断应急预案)
694f9524  deploy/docker/env.example          (镜像标签与基座示例对齐)
c4c626e8  deploy/docker/run_monitor.py
aef23fd5  wtpy/monitor/WtMonSvr.py           (json.loads 解密负载 + 密钥长度校验)
f00eb7d4  .dockerignore
b5aff20c  setup.py                           (14 直接 pin)
b91d2246  requirements.txt                   (14 直接 pin)
6c372fa6  requirements-test.txt
3836e226  deploy/validation/scripts/40_native_py314.sh  (已加固：超时/重试 + wheelhouse)
c6446386  deploy/validation/validation.env
d1d9f9b3  deploy/validation/README.md
~~~

## 8. 本地放行结论

可放行到容器验证阶段（本地侧无阻塞项）：

- 生产锁自洽：constraints 35（34 运行期闭包 + packaging）/ setup.py 与 requirements.txt 各 14 /
  importlib 元数据 14；wheel-only 闭包审计 OK；README、constraints 头部、Dockerfile 注释三者一致。
- 静态与离线测试全绿：docker_runtime 134 passed + 5 skipped（4 项需 daemon、1 项 posix-only），
  monitor_auth 65 passed，monitor 10 passed；4 项历史红（伪 pin 误判 / 元数据陈旧 / token TypeError /
  validation 传输韧性）全部闭环，其中伪 pin 属我的误判并已撤销。
- 构建期网络：镜像构建与 ryzen 原生验证两条链路都已是 PIP_DEFAULT_TIMEOUT=180 / PIP_RETRIES=10
  + 显式 --timeout/--retries；验证脚本还支持 VAL_WHEELHOUSE 走 --no-index --find-links（不联网）。
- D2/D3/D5/D6/D7 均已由独立测试固定，并有顺序/集合交叉校验（chown 在 touch 之后、USER 在其后、
  STATE_DIRECTORIES == compose 命名卷目标、logcfg 在构建上下文、abi 缺失即 main 级失败）。

放行条件（不得视为已通过，全部留给 ryzen 容器环境）：

1. docker build 成功且基座 digest 对应 CPython 3.14.10 / bookworm-slim；
2. docker compose run --rm --no-deps monitor 自检 exit 0，且报告 state_directories 全 writable、
   wtpy_metadata_pins_verified=14、struct_layouts.status=ok；
3. 全新命名卷首次挂载后 uid 10001 可写（.keep 属主被复制进卷）；
4. 带 WTPY_MONITOR_TOKEN 时 /hasbt 仍 healthy，鉴权接口不再 500；
5. datakit/cta 共享 exchange.membin 是否需要 ipc: host。


docker-runtime 若继续改动上述文件，需重跑第 6 节两条命令并更新本节哈希与结论。
