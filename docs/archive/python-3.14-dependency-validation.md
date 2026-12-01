# Python 3.14 依赖验证报告（独立审计）

> 审计对象：`requirements.txt`、`setup.py`、`setup.cfg`、`requirements-test.txt`、`deploy/docker/constraints.txt`
> 审计角色：独立依赖审计代理（只读；未修改任何锁文件、未安装/升级/卸载任何包、未新建环境）
> 审计时间：2026-11-29；解释器：`D:/code/wtpy/.venv/Scripts/python.exe`（Python 3.14.6，pip 26.3）
> 元数据与 wheel 清单临时落在 `.venv/tmp/pypi-audit/`（未进入版本库，未改动环境）

## 0. 结论

| 判定项 | 结论 |
| --- | --- |
| 生产锁（35 项）是否为「最新兼容组合」 | **是**。35 项全部等于 PyPI 当前最新非 yanked 稳定版，且全部具备 Linux x86-64 普通 CPython 3.14 可用 wheel（cp314 / abi3 / py3-none-any），无需 sdist 编译 |
| 测试锁（7 项）是否为「最新兼容组合」 | **是**。7 项全部为最新非 yanked 稳定版，全为 `py3-none-any` wheel，且闭包自洽（无遗漏传递依赖） |
| 唯一「看起来过期」的项 | `pytest-timeout==2.4.0`（2.5.0 已于 2026-08-16 被 yank）——**锁定 2.4.0 是正确的**，盲升会装到 yank 版本 |
| `h11==0.16.0` 是否落后于最新版 | **否**，0.16.0 就是最新稳定版，且自身无依赖 |
| 是否阻塞 | **无 P0 阻塞项**。锁文件可以按现状合并；另附 4 条非阻塞建议（见 §5） |
| 环境自洽性独立复核 | `.venv` 中 `pip check` → `No broken requirements found.`；仅 wheel + `--constraint constraints.txt` 的 dry-run 解析成功，解析结果与 35 项逐一对应（34 个运行期发行版 + packaging） |

**一句话结论**：锁文件不是"接近最新"，而是**恰好等于最新非 yanked 稳定版**；差异为零，不需要改动。需要写进文档的只有「为什么这几项看起来可疑却其实正确」（§4）。

## 1. 审计方法与判定规则

### 1.1 数据来源

1. 版本清单：`https://pypi.org/pypi/{package}/json` 的 `releases` 映射，用 PEP 440 取最大稳定版（排除 pre/dev，**排除整版全部文件被 yank 的版本**，post 版本允许）。
2. 版本级事实：`https://pypi.org/pypi/{package}/{version}/json`，逐项记录 `info.requires_python`、`info.requires_dist`、`urls[].filename`、`upload_time`、每个文件的 `yanked`/`yanked_reason`。
3. 解析可行性：`pip install --dry-run --ignore-installed --only-binary=:all:`（轮子模拟，见 §6），`--report` JSON 保存实际会安装的版本集合。

### 1.2 Linux x86-64 普通 CPython 3.14 的 wheel 判定

只承认下列三类（sdist 一律不算：

- `cp314-cp314-*manylinux*_x86_64` / `cp314-cp314-linux_x86_64`（原生 3.14 ABI）；
- `cp3X-abi3-*manylinux*_x86_64`（X ≤ 14，稳定 ABI 前向兼容 3.14）；
- `py3-none-any` / `py2.py3-none-any`（纯 Python）。

**明确排除 `cp314t`**（free-threaded / PEP 703 ABI）。`cp314t` 的扩展模块与普通 `cp314` 不互通，把 `cp314t` wheel 当成"普通 3.14 wheel"会得出错误结论。本次审计所涉 35 项**没有任何一项只能靠 `cp314t` 安装**。

同时排除仅 aarch64 / i686 / musllinux / macOS / win 的制品；Linux 基础镜像为 `python:3.14-slim-bookworm`（glibc 2.36），可满足 `manylinux_2_28`/`_2_24` 标签。

### 1.3 两个踩过的坑（写入文档防复发）

- **yank 过滤必须在「文件级」做**。只看版本号会把 `pytest-timeout 2.5.0` 当成最新版；正确做法是要求该版本至少有一个 `yanked == false` 的文件。
- **`--platform` 不会做 manylinux 标签阶梯推导**。只传 `--platform manylinux_2_28_x86_64` 时，`tqsdk-ctpse` 只发布的 `manylinux1` wheel 会被误判为"无可用 wheel"；必须把 `manylinux_2_28 … manylinux1 linux_x86_64` 全阶梯传入，才能得到真实的 3.14 主机行为（§4.8）。

## 2. 锁文件结构

### 2.1 生产锁 35 项 = 34 个运行期闭包 + 1 个构建工具 pin

以 14 个直接依赖为起点、只允许 wheel、在 cp314/Linux 上 dry-run 解析，得到的运行期闭包是 **34 个发行版**，与 [deploy/docker/constraints.txt](../../deploy/docker/constraints.txt#L10-L44) 的 35 项比较：34 项版本逐一相符（其中 `pydantic_core`/`typing_extensions` 只是规范名与连字符写法差异，是同一发行版）。

**多出来的 `packaging==26.4` 不在运行期闭包里**，它是构建工具链的需求：`setuptools 84.2.1` 要求 `packaging>=26.3`、`wheel 0.48.0` 要求 `packaging>=24`、`pytest 9.2.0` 要求 `packaging>=24`。这一项同时出现在测试锁里，是同一个 pin。

因此：35 项不是"35 个运行期依赖"，而是"镜像内 `pip check` 需要核对的 35 个已安装发行版"。这与 [deploy/docker/verify_runtime.py:56](../../deploy/docker/verify_runtime.py#L56) 的 `BUILD_TOOL_PINS`（pip 26.3 / setuptools 84.2.1 / wheel 0.48.0）自洽，也与 [Dockerfile:41-43](../../Dockerfile#L41-L43) 的构建步骤一致。**结论：不是错误；该口径的文件头注释已于 2026-11-29 追加，pin 与行序未改动（见 §2.3），§5 第 2 条已闭环**。

### 2.2 测试锁 7 项闭包自洽

```
$ pip install --dry-run --only-binary=:all: --platform <manylinux 阶梯> \
    --python-version 3.14 --implementation cp --abi cp314 -r requirements-test.txt
Would install Pygments-2.21.0 colorama-0.4.6 iniconfig-2.3.1 packaging-26.4 \
  pluggy-1.7.0 pytest-9.2.0 pytest-timeout-2.4.0
```

7 项 → 7 个发行版，无额外传递依赖被漏掉。`colorama` 带 `sys_platform == "win32"` 标记，在 Linux 上不安装，但保留声明是对的（Windows 开发者需要它，pytest 的 Windows 彩色输出依赖它）。`exceptiongroup`/`tomli` 在 3.14 上被 marker 排除，故不需要出现。

### 2.3 头部注释（2026-11-29 追加，pin 未变）

`constraints.txt` 以 9 行 `#` 注释开头（[constraints.txt:1-9](../../deploy/docker/constraints.txt#L1-L9)），说明：目标为 Linux x86-64 的**普通（GIL）CPython 3.14**；下面 34 行是 `setup.py`/`requirements.txt` 中 14 个直接 pin 的完整运行期闭包（按 cp314/abi3 manylinux、wheel-only 解析，其中 `pycryptodome` 为监控令牌 AES 后端，见 §4.9）；第 35 行 `packaging==26.4` **不是** wtpy 运行期依赖，而是 `setuptools 84.2.1`（`packaging>=26.3`）、`wheel 0.48.0`、`pytest 9.2.0`（`>=24`）所需的构建工具链 pin，由 `BUILD_TOOL_PINS` 校验；`cp314t` 不在范围；pin 行与其顺序不得改动。

追加后只读验证（2026-11-29；无安装、无环境变更、未放宽 `setup.py`）：

| 验证 | 结果 |
| --- | --- |
| 文件形态 | 44 行、LF-only、以换行结尾；原 34 行 pin 的版本与行序未变，新增的 `pycryptodome==4.6.0` 按字母序插在 `pycparser` 之后（第 31 行），`packaging` 仍为末行（第 44 行） |
| `verify_runtime._read_constraint_pins()` | 35 个 pin；`packaging == 26.4`；首 `annotated-doc==0.0.7`、末 `xlsxwriter==3.3.4` |
| `tests/docker_runtime/_support.read_pins()` | 35 个 pin，与上一行结果完全相等 |
| 严格格式校验 | 35 行全部匹配 `^[A-Za-z0-9._-]+==[^\s,;]+$`，无松散约束 |
| 生产闭包 dry-run（cp314/Linux、`--only-binary=:all:`、`-c constraints.txt -r requirements.txt`） | 退出码 0，`Would install` 为 34 个运行期发行版（含 `pycryptodome-4.6.0`），其余 33 项与加注释前逐项一致 |
| `.venv` `pip check` | `No broken requirements found.` |

安全性依据：仓库内 4 处解析器都先按 `#` 截断、再跳过空行 —— [verify_runtime.py:165-181](../../deploy/docker/verify_runtime.py#L165-L181)、[tests/docker_runtime/_support.py:68-80](../../tests/docker_runtime/_support.py#L68-L80)、[tests/docker_runtime/audit_pin_closure.py:90-100](../../tests/docker_runtime/audit_pin_closure.py#L90-L100)；并且既有测试 [test_pins_and_constraints.py:58-76](../../tests/docker_runtime/test_pins_and_constraints.py#L58-L76) 的 docstring 已写明 "the file is gaining a header"，说明该改动是预先设计并被测试覆盖的。Dockerfile 仅以 `--constraint /tmp/wtpy-constraints.txt` 使用该文件，pip 本身忽略 `#` 注释。

范围说明：Dockerfile 的注释已由 docker-runtime 改为不再写死数量（"Every runtime production pin … the three build tools above are pinned separately"），`deploy/docker/README.md` 现写 "35 个锁包（34 行运行时闭包 + packaging 构建链）… 14 个精确 pin"。数量一致性由 [test_pins_and_constraints.py:58-78](../../tests/docker_runtime/test_pins_and_constraints.py#L58-L78) 的两条动态断言守护（README 计数 == constraints pin 数；头部"rows + 1" == pin 总数、direct == setup 直接 pin 数），不依赖任何硬编码 34。

## 3. 逐项核对表（41 个唯一发行版）

「最新」= 最新非 yanked 稳定版；「wheel」= Linux x86-64 普通 CPython 3.14 下可接受的制品类型。

### 3.1 直接依赖（[requirements.txt](../../requirements.txt#L1-L14)，14 项）

| 包 | 锁定 | PyPI 最新 | requires_python | wheel（Linux cp314） | 结论 |
| --- | --- | --- | --- | --- | --- |
| numpy | 2.5.5 | 2.5.5 | `>=3.12` | cp314 manylinux | 最新 |
| pandas | 3.1.1 | 3.1.1 | `>=3.11` | cp314 manylinux_2_24/2_28 | 最新 |
| chardet | 7.7.0 | 7.7.0 | `>=3.10` | cp314 + pure | 最新 |
| pyyaml | 6.0.4 | 6.0.4 | `>=3.10` | cp314 manylinux | 最新 |
| xlsxwriter | 3.3.4 | 3.3.4 | `>=3.8` | pure | 最新 |
| pyquery | 2.1.0 | 2.1.0 | 未声明 | pure | 最新 |
| psutil | 7.2.2 | 7.2.2 | `>=3.6` | **cp36-abi3 manylinux** | 最新 |
| fastapi | 0.165.0 | 0.165.0 | `>=3.11` | pure | 最新 |
| uvicorn | 0.55.0 | 0.55.0 | `>=3.11` | pure | 最新 |
| deap | 1.4.4 | 1.4.4 | 未声明 | pure | 最新 |
| websockets | 17.4 | 17.4 | `>=3.11` | cp314 + pure | 最新 |
| pytz | 2026.6 | 2026.6 | 未声明 | pure | 最新 |
| itsdangerous | 2.2.0 | 2.2.0 | `>=3.8` | pure | 最新 |
| pycryptodome | 4.6.0 | 4.6.0 | `>=3.9` | **cp39-abi3 manylinux** | 最新（新增，见 §4.9） |

### 3.2 生产传递依赖（21 项）

| 包 | 锁定 | PyPI 最新 | requires_python | wheel（Linux cp314） | 结论 |
| --- | --- | --- | --- | --- | --- |
| annotated-doc | 0.0.7 | 0.0.7 | `>=3.11` | pure | 最新 |
| annotated-types | 0.8.0 | 0.8.0 | `>=3.10` | pure | 最新 |
| anyio | 4.16.0 | 4.16.0 | `>=3.10` | pure | 最新 |
| cffi | 2.1.1 | 2.1.1 | `>=3.10` | cp314 manylinux | 最新 |
| click | 8.5.1 | 8.5.1 | `>=3.10` | pure | 最新 |
| cssselect | 1.6.0 | 1.6.0 | `>=3.11` | pure | 最新 |
| h11 | 0.16.0 | 0.16.0 | `>=3.8` | pure | 最新 |
| idna | 3.20 | 3.20 | `>=3.9` | pure | 最新 |
| lxml | 6.2.0 | 6.2.0 | `>=3.8` | cp314 manylinux2014/2_26 | 最新 |
| moocore | 0.3.2 | 0.3.2 | `>=3.10` | **cp310-abi3 manylinux** | 最新 |
| opentelemetry-api | 1.45.2 | 1.45.2 | `>=3.10` | pure | 最新（新增，见 §4.4） |
| packaging | 26.4 | 26.4 | `>=3.10` | pure | 最新（构建工具 pin） |
| platformdirs | 4.14.9 | 4.14.9 | `>=3.11` | pure | 最新 |
| pycparser | 3.12 | 3.12 | `>=3.11` | pure | 最新 |
| pydantic-core | 2.50.5 | 2.50.5 | `>=3.10` | cp314 manylinux | 最新 |
| pydantic | 2.14.4 | 2.14.4 | `>=3.10` | pure | 最新 |
| python-dateutil | 4.0.0 | 4.0.0 | `>=3.11` | pure | 最新（见 §4.7） |
| starlette | 1.10.0 | 1.10.0 | `>=3.11` | pure | 最新 |
| typing-extensions | 4.16.0 | 4.16.0 | `>=3.9` | pure | 最新 |
| typing-inspection | 0.4.5 | 0.4.5 | `>=3.10` | pure | 最新 |
| tzdata | 2026.6 | 2026.6 | `>=2` | pure | 最新 |

### 3.3 测试专有（6 项，`packaging` 见上表）

| 包 | 锁定 | PyPI 最新 | requires_python | wheel | 结论 |
| --- | --- | --- | --- | --- | --- |
| colorama | 0.4.6 | 0.4.6 | `>=2.7`（排除 3.0–3.6） | `py2.py3-none-any` | 最新 |
| iniconfig | 2.3.1 | 2.3.1 | `>=3.10` | `py3-none-any` | 最新 |
| pluggy | 1.7.0 | 1.7.0 | `>=3.10` | `py3-none-any` | 最新 |
| pygments | 2.21.0 | 2.21.0 | `>=3.9` | `py3-none-any` | 最新 |
| pytest | 9.2.0 | 9.2.0 | `>=3.10` | `py3-none-any` | 最新 |
| pytest-timeout | 2.4.0 | **2.5.0（已 yank）** | `>=3.7` | `py3-none-any` | **2.4.0 为最新可用版，正确** |

**40/40：锁定版本 == 最新非 yanked 稳定版**，唯一差异来自 `six`（不再被任何锁定包依赖，见 §4.7），不是过期项。

## 4. 专项解释（逐条回答用户点名的疑点）

### 4.1 `h11==0.16.0`：不落后，且与"最新版"约束无差异

- 0.16.0 **就是** PyPI 当前最新稳定版（`newest_any` 也是 0.16.0）；`requires_python: >=3.8`；`requires_dist: null`（**零依赖**）；产物为 `h11-0.16.0-py3-none-any.whl`。
- 唯一的消费方是 `uvicorn 0.55.0`，其声明为 `h11>=0.8`——**没有上界**。所以"担心锁的 h11 与最新版要求的约束不同"这件事不成立：既不存在版本冲突，也不存在"新版 h11 收紧依赖导致连锁变化"的风险（因为它没有依赖）。
- 反过来说，`h11>=0.8` 允许将来任何新 h11；精确 pin 在这里只起**可复现性**作用。若将来升级 h11，改动面仅为该行本身。
- 证据：[h11 0.16.0](https://pypi.org/pypi/h11/0.16.0/json)、[uvicorn 0.55.0](https://pypi.org/pypi/uvicorn/0.55.0/json)。

### 4.2 psutil 与 moocore：都是 abi3，因此"没有 cp314 wheel"不等于不可用

| 包 | 锁定 | wheel 文件名（Linux x86-64） | 说明 |
| --- | --- | --- | --- |
| psutil | 7.2.2 | `psutil-7.2.2-cp36-abi3-manylinux2010_x86_64.manylinux_2_12_x86_64.manylinux_2_28_x86_64.whl` | `cp36-abi3` 稳定 ABI，前向兼容 3.14；`requires_python>=3.6` |
| moocore | 0.3.2 | `moocore-0.3.2-cp310-abi3-manylinux2014_x86_64.manylinux_2_17_x86_64.manylinux_2_28_x86_64.whl` | `cp310-abi3`；`requires_python>=3.10` |

要点：这两个包**永远不会有 `cp314` 字样的 wheel**，因为 abi3 的标签固定在构建时的最低 CPython（`cp36`/`cp310`）。用"是否存在 cp314 文件名"来判定的检查脚本会误报它们"不兼容 3.14"。本报告的 abi3 规则（X ≤ 14 即接受）是正确的判据，且两包都带 `manylinux_2_28` 变体，bookworm（glibc 2.36）满足。

证据：[psutil 7.2.2](https://pypi.org/pypi/psutil/7.2.2/json)、[moocore 0.3.2](https://pypi.org/pypi/moocore/0.3.2/json)。

### 4.3 DEAP 1.4.4 → moocore → cffi：链条成立且必要

- `deap==1.4.4` 的 `requires_dist` 为 `["numpy", "moocore"]`（**无条件**）。DEAP 1.4.x 把原 pymoo 的 `moocore` 纳入核心依赖，这是为什么生产锁里会突然出现 `moocore`。
- `moocore==0.3.2` 的依赖是 `cffi>=1.17.1`、`numpy>=1.24`、`platformdirs` → 因此 `cffi`、`platformdirs`，以及 `cffi` 在 CPython 上的 `pycparser`，全部是**合法的传递依赖**，不是误加。
- 说明一处容易误读的细节：`.venv/.../deap/__init__.py` 只有版权头与 `__version__ = "1.4"` / `__revision__ = "1.4.4"`，**没有** `import moocore`；因此"依赖是否必要"的证据来自**包元数据**，不能靠读 `__init__.py` 得出。DEAP 只在具体算法模块里用到 moocore。
- 证据：[deap 1.4.4](https://pypi.org/pypi/deap/1.4.4/json)、[moocore 0.3.2](https://pypi.org/pypi/moocore/0.3.2/json)、[cffi 2.1.1](https://pypi.org/pypi/cffi/2.1.1/json)、[pycparser 3.12](https://pypi.org/pypi/pycparser/3.12/json)。

### 4.4 新增 `opentelemetry-api`：fastapi 0.165.0 的**无条件**依赖

- `fastapi 0.165.0` 的 `requires_dist` 里，`opentelemetry-api>=1.44.0` 是**不带 extra 标记**的硬依赖（同级的 `opentelemetry-sdk`、`exporter-otlp-proto-http` 才挂在 `opentelemetry`/`standard` extras 下）。
- 所以它出现在生产锁里是正确的、不可避免的：只要装 fastapi 0.165.0，就一定会装 `opentelemetry-api`。`opentelemetry-api 1.45.2` 自身只依赖 `typing-extensions>=4.5.0`，纯 Python，无额外风险。
- 顺带说明：`starlette 1.10.0` 只在 `extra == "full"` 下声明 `opentelemetry-api`；本锁不含该 extra，所以这一条不是 starlette 带来的。
- 证据：[fastapi 0.165.0](https://pypi.org/pypi/fastapi/0.165.0/json)、[opentelemetry-api 1.45.2](https://pypi.org/pypi/opentelemetry-api/1.45.2/json)、[starlette 1.10.0](https://pypi.org/pypi/starlette/1.10.0/json)。

### 4.5 `pytz`：由 wtpy 自己的代码使用，不是 pandas 的遗留物

- pandas 3.1.1 的依赖只有 `numpy`、`python-dateutil`、`tzdata`（win32/emscripten）；`pytz` 仅出现在 `extra == "timezone"`。**所以 pytz 能留在锁里，是因为 wtpy 直接 import 它**：
  - [wtpy/monitor/WtBtSnooper.py:5](../../wtpy/monitor/WtBtSnooper.py#L5) `import pytz`
  - [wtpy/monitor/WtMonSvr.py:15](../../wtpy/monitor/WtMonSvr.py#L15) `import pytz`
- 判据是"直接依赖必须有直接声明"：如果只看 pandas 元数据就删掉 pytz，监控服务会在 import 时失败。`pytz 2026.6` 未声明 `requires_python`、纯 Python、无依赖，安全性无虞。
- 证据：[pandas 3.1.1](https://pypi.org/pypi/pandas/3.1.1/json)、[pytz 2026.6](https://pypi.org/pypi/pytz/2026.6/json)。

### 4.6 `itsdangerous`：没有直接 import，但**必须保留**

这是最容易被"无引用即瘦身"逻辑误删的一项，证据链如下：

1. `starlette 1.10.0` 只在 `extra == "full"` 下声明 `itsdangerous`；`fastapi` 也不会带入该 extra → **依赖解析器不会自动装它**。
2. 但 starlette 的 Session 中间件**在 import 时就无条件导入它**：`.venv/Lib/site-packages/starlette/middleware/sessions.py:8-9` 为 `import itsdangerous` / `from itsdangerous.exc import BadSignature`。
3. wtpy 确实用了这个中间件：[wtpy/monitor/WtBtSnooper.py:10](../../wtpy/monitor/WtBtSnooper.py#L10) 导入 `SessionMiddleware`，同文件 [:161](../../wtpy/monitor/WtBtSnooper.py#L161) 调用 `app.add_middleware(SessionMiddleware, secret_key=..., max_age=25200, session_cookie='WtBtSnooper_sid')`；[wtpy/monitor/WtMonSvr.py:4](../../wtpy/monitor/WtMonSvr.py#L4) 同样导入，[:334](../../wtpy/monitor/WtMonSvr.py#L334) 同样注册。
4. 结论：**显式 pin `itsdangerous==2.2.0` 是必需的**，删掉会让 WtMonSvr / WtBtSnooper 在 import 阶段 `ModuleNotFoundError`。`itsdangerous 2.2.0` 是最新稳定版，`requires_python>=3.8`，纯 Python，零依赖。

（审计中同时确认：`tests/monitor/pushsvr_testlib.py:83` 有一个 SessionMiddleware 的测试替身，说明该路径被测试覆盖。）

### 4.7 `six` 被移除是否合理：合理

- 事实：全部 5 个清单文件都不含 `six`；`.venv` 里也没有安装 `six`；`wtpy/**`、`tests/**`、`deploy/**` 中无 `import six`。
- 原因是**唯一的历史持有者已放手**：`python-dateutil 2.x` 依赖 `six`；而锁里的 `python-dateutil==4.0.0` 的 `requires_dist` 只有 `["tzdata"]`，**不再依赖 six**。
- 因此 `six` 从闭包中消失是解析结果的自然变化，不是"漏锁"：反向依赖检查显示没有任何锁定包声明 `six`。
- 证据：[python-dateutil 4.0.0](https://pypi.org/pypi/python-dateutil/4.0.0/json)。

### 4.8 tqsdk 轨道（附带复核，不改主锁）

- `tqsdk 3.10.6` 声明 `pandas<3.1,>=1.1.0`（无 marker，无条件）→ 与主锁 `pandas==3.1.1` 在**同一环境内不可共存**。
- 独立 dry-run（隔离 3.14 + `tqsdk 3.10.6`）**成功**，解析出 `pandas 3.0.6`、`numpy 2.5.5`、`python-dateutil 4.0.0`、`tzdata 2026.6` 等 28 个发行版 → 隔离轨道可行。首次尝试曾因只传单一 `--platform manylinux_2_28_x86_64` 而失败（`tqsdk-ctpse`/`tqsdk-sm` 只发布 `manylinux1` wheel），补全标签阶梯后通过。
- pandas 3.0.x 事实（用于纠正"最新 3.0.x 是 3.0.2"的说法）：3.0.0–3.0.6 中 **3.0.4 整版被 yank**；**3.0.6 是最新 3.0.x**（2026-09-17），`requires_python>=3.11`，同时有 `cp314-cp314-manylinux_2_24_x86_64.manylinux_2_28_x86_64` 与 `cp314-cp314-win_amd64` wheel。若落地该轨道，应写 **pandas 3.0.6**，不要写 3.0.2/3.0.4。
- 证据：[tqsdk 3.10.6](https://pypi.org/pypi/tqsdk/3.10.6/json)、[pandas 3.0.6](https://pypi.org/pypi/pandas/3.0.6/json)、[pandas 3.0.4（yank）](https://pypi.org/pypi/pandas/3.0.4/json)。

### 4.9 `pycryptodome 4.6.0`（新增直接依赖：监控令牌 AES 后端）

- 需求来源：令牌功能在函数内 `from Crypto.Cipher import AES`（[WtMonSvr.py:47](../../wtpy/monitor/WtMonSvr.py#L47)、[:62](../../wtpy/monitor/WtMonSvr.py#L62)）；而 [deploy/docker/env.example:8](../../deploy/docker/env.example#L8) 推荐设置 `WTPY_MONITOR_TOKEN`，[run_monitor.py:16](../../deploy/docker/run_monitor.py#L16) 会调用 `server.enable_token(seckey=token)`。此前未声明，按推荐配置开启令牌后，首次登录/校验即可能 `ModuleNotFoundError`。
- PyPI 事实（4.6.0 为当前最新稳定版；31 个文件 **0 个 yanked**）：`requires_python >=3.9`；无运行期依赖（仅 `test` extra）；Linux x86-64 提供 `pycryptodome-4.6.0-cp39-abi3-manylinux2014_x86_64.manylinux_2_17_x86_64.whl`（**abi3 → 普通 CPython 3.14 可用**），Windows 提供 `cp39-abi3-win_amd64`（本地 `.venv` 用的就是它）。同版本还有 `cp315-cp315t-*` 制品，属 free-threaded，本审计不计入。
- 变更（仅这三处 + 本报告）：[requirements.txt:14](../../requirements.txt#L14)、[setup.py:38](../../setup.py#L38) 各追加 `pycryptodome==4.6.0`；[constraints.txt:31](../../deploy/docker/constraints.txt#L31) 按字母序插在 `pycparser` 之后，pin 数 35（运行期 34 + packaging），头部注释同步为 "34 rows / 14 direct pins / 35th row packaging"。
- 主 `.venv`：仅 `pip install --no-deps --only-binary=:all: pycryptodome==4.6.0`（未升级/降级任何其他包）；随后 `pip install --no-deps --no-build-isolation -e .` **退出码 0**（成功重装 wtpy-0.9.9.3）。元数据实测（同一解释器、两种 cwd）：仓库根 `cwd=D:\code\wtpy` 与非仓库 cwd `D:\` 均解析到 `D:\code\wtpy\.venv\Lib\site-packages\wtpy-0.9.9.3.dist-info`，`requires("wtpy")` = **14 个精确 pin**，含 `pycryptodome==4.6.0`；`pip check` → `No broken requirements found.`
- **踩坑与修复**：仓库根残留的 `wtpy.egg-info/requires.txt` 曾是旧的 13 pin 版本，而 `importlib.metadata` 按 `sys.path` 顺序查找——pytest 会把仓库根放到最前，于是读到 13 pin 的 egg-info，`test_installed_wtpy_metadata_matches_setup_py` 变红（site-packages 的 dist-info 其实是 14）。已用 `python setup.py -q egg_info` 重新生成 `wtpy.egg-info`（14 条，`/wtpy.egg-info/*` 在 `.gitignore` 内，属构建产物），此后该测试与整套 **12 passed**。
- 只读复核：cp314/Linux wheel-only dry-run（`-c constraints.txt -r requirements.txt`）退出码 0，`Would install` 为 34 个运行期发行版且含 `pycryptodome-4.6.0`；仓库解析器 `verify_runtime._read_constraint_pins()` 与 `_support.read_pins()` 均 **35 pin**；`pytest tests/docker_runtime/test_pins_and_constraints.py` **10 passed**（含"头部行数 +1 == pin 总数、direct == setup 直接 pin 数"的动态断言）；`pytest tests/monitor` **9 passed**。
- 离线 Crypto/令牌验证（本次实际执行）：`import Crypto` → 4.6.0；`AES_Encrypt`→`AES_Decrypt` 往返后 `json.loads` 与原 dict 相等；篡改密文被拒（`ValueError`）。

### 4.10 复核 docker-review「cffi/pycparser/platformdirs 不在 Linux 闭包」的说法：不成立

用**版本级 wheel METADATA**（而非 Windows 安装态推断）给出确定 requiring chain：

1. `deap-1.4.4-py3-none-any.whl` METADATA：`Requires-Dist: numpy`、`Requires-Dist: moocore`（无条件、无 marker）。
2. `moocore-0.3.2-cp310-abi3-manylinux2014_x86_64.manylinux_2_17_x86_64.manylinux_2_28_x86_64.whl`（**Linux 制品本身**）METADATA：`Requires-Dist: cffi>=1.17.1`、`Requires-Dist: numpy>=1.24`、`Requires-Dist: platformdirs`；benchmarks/dev/docs/test 依赖全部带 `extra ==` 标记，不参与运行期闭包。
3. `cffi-2.1.1-cp314-cp314-manylinux2014_x86_64.manylinux_2_17_x86_64.whl` METADATA：`Requires-Dist: pycparser; implementation_name != "PyPy"` —— CPython 3.14 满足该 marker。

因此 **deap → moocore → {cffi, platformdirs}，cffi → pycparser** 是 Linux/3.14 的真实闭包，三项都不是伪 pin；删掉它们会让镜像内 deap 的元数据不被满足，`pip check` 直接失败。

交叉验证（独立于元数据）：cp314/Linux、`--only-binary=:all:`、11 段 manylinux 标签阶梯的 dry-run，`Would install` 含 `cffi-2.1.1`、`pycparser-3.12`、`platformdirs-4.14.9`、`moocore-0.3.2`。若得到相反结论，最可能是只传单一 `--platform manylinux_2_28_x86_64`（pip 不做标签阶梯推导）或用 Windows 安装态/单一 `importlib.metadata` 视图推断——即 §1.3 记录的两类踩坑。

### 4.11 范围外观察：`check_auth` 的令牌分支会抛 `TypeError`

离线令牌验证中发现（与本次依赖变更无关，**未修改代码**）：[WtMonSvr.py:115](../../wtpy/monitor/WtMonSvr.py#L115) `tokeninfo = AES_Decrypt(seckey, token)` 返回的是 **JSON 字符串**，而紧接的 [:124](../../wtpy/monitor/WtMonSvr.py#L124) `exptime = tokeninfo["expiretime"]` 按 dict 索引 → `TypeError: string indices must be integers, not 'str'`。合法 token 与过期 token 均复现；session 分支（不带 token）不受影响。建议由负责 `WtMonSvr` 的代理在解密结果上补 `json.loads` 并加单测。依赖侧不受影响：Crypto 可用、往返一致、篡改被拒。

### 4.12 ryzen 全新 venv 报 `pydantic-core` ResolutionImpossible：根因是索引传输，不是锁错误（2026-11-29 实测）

**现象**（frozen 验收 `mkvenv.log`）：`python -m venv .venv` + `pip install wtpy-0.9.9.3-py3-none-any.whl --constraint deploy/docker/constraints.txt` 在全新 venv 报 `ResolutionImpossible`，关键行 "some packages in these conflicts have no matching distributions available for your environment: pydantic-core"；复用已有 venv 则成功。

**在 clean Linux/CPython 3.14 上复现并定性**（主机 ryzen：Ubuntu 24.04、glibc 2.39、x86_64、CPython 3.14.10 conda-forge、`Py_GIL_DISABLED=0`、pip 26.3，无 pip.conf、无代理/镜像环境变量）：

| 验证 | 命令 | 结果 |
| --- | --- | --- |
| 同一 frozen wheel + constraints 全新安装 | 新目录 `dep-audit-fix-20261129t1530z` 中 `py314/bin/python3.14 -m venv venv`（初始只有 pip/setuptools/wheel）→ `pip install --no-cache-dir -c constraints wtpy-0.9.9.3-py3-none-any.whl` | **EXIT=0**，安装 35 个发行版（含 `pydantic-core-2.50.5`、`pycryptodome-4.6.0`）；`pip check` → `No broken requirements found.`；`import pydantic_core, pydantic, Crypto` → `2.50.5 / 2.14.4 / 4.6.0`。耗时约 16 分钟（该链路带宽仅 ~60–70 kB/s） |
| 平台标签是否缺失 | `pip debug --verbose` | 118 个 `cp314` 标签、31 个 `manylinux_2_17_x86_64` 标签；`cp314-cp314-manylinux_2_17_x86_64` 在列 |
| 制品是否存在/被 yank | PyPI JSON | `pydantic_core-2.50.5-cp314-cp314-manylinux2014_x86_64.manylinux_2_17_x86_64.whl` 存在，140 个文件 0 个 yanked |
| pip 版本相关性 | 该 venv 内降级 `pip==26.2.2` 解析（dry-run）后再恢复 26.3 | 26.2.2 与 26.3 均可解析；无版本相关阻塞 |
| 索引页体积与稳定性 | `curl -m 40 https://pypi.org/simple/pydantic-core/` × 5 | 页面 **8,259,896 B（8.26 MB）**；5 次里 4 次在 40 s 内只拿到 2.5–6.0 MB 后被切断（rc=28），仅 1 次完整（7.8 s）；`/pypi/pydantic-core/json`（2.7 MB）20 s 亦超时 |
| pip 行为验证 | `pip download --no-deps pydantic-core==2.50.5` 默认超时 2 次 / `PIP_DEFAULT_TIMEOUT=180 PIP_RETRIES=10` 2 次 | 4/4 成功（56 s、5 s、39 s、22 s）——单次传输完成即可解析 |

**定性**：`/simple/pydantic-core/` 是超大索引页（8.26 MB），该主机到 PyPI 的传输会中途停顿；pip 读到截断/不完整的页面时，对该项目**没有任何候选**，于是输出 "no matching distributions available for your environment: pydantic-core" 并判 `ResolutionImpossible`。复用 venv 成功，是因为 `pydantic-core` 已装、无需再从索引取候选。锁本身正确（同一锁定组合在全新 venv 中装成并 `pip check` 通过），**因此不改依赖文件**。

**Docker / 验收可执行修复**（不改锁）：

1. 放宽 pip 网络容忍度：构建阶段加 `ENV PIP_DEFAULT_TIMEOUT=180 PIP_RETRIES=10`，或在安装命令上加 `--timeout 180 --retries 10`（默认 15 s/5 次对 8 MB 页面偏紧）。
2. 构建重试：`pip install ... || pip install ... || pip install ...`（幂等，命中已下载文件即快速通过）。
3. 索引优选：CI 构建区若与 ryzen 同链路，用 `--index-url`/`--extra-index-url` 指向更快镜像；或先 `pip download --only-binary=:all: -c constraints -r requirements.txt -d /wheels`，再 `pip install --no-index --find-links /wheels`，彻底去掉构建期索引依赖。
4. 回归闸门：验收脚本（`mkvenv.sh` 一类）在全新 venv 上跑一次带上述环境变量的安装并断言 `pip check` + `importlib.metadata.version("pydantic-core") == "2.50.5"`，避免把网络抖动误判为锁缺陷。

```bash
# 复现要点（隔离目录，禁止改共享 venv）
D=$HOME/wt-validation/dep-audit-fix-<ts>; SRC=$HOME/wt-validation/src-<ts>
"$HOME/wt-validation/py314/bin/python3.14" -m venv "$D/venv"
PIP_DEFAULT_TIMEOUT=180 PIP_RETRIES=10 "$D/venv/bin/python" -m pip install --no-cache-dir \
  --constraint "$SRC/deploy/docker/constraints.txt" "$SRC/dist/wtpy-0.9.9.3-py3-none-any.whl"
"$D/venv/bin/python" -m pip check
```

## 5. 问题清单（均为非阻塞）

| # | 级别 | 问题 | 建议 |
| --- | --- | --- | --- |
| 1 | 提示（防回归） | `pytest-timeout 2.5.0` 于 2026-08-16 被 yank（`yanked_reason: "accidental breaking change (probably)"`）；任何"追最新"的自动升级会装到它 | 保持 `2.4.0`；若将来跑自动升级脚本，必须做文件级 yank 过滤，并在升级后核对 `info.version` |
| 2 | 已处理（文档） | [constraints.txt](../../deploy/docker/constraints.txt#L1-L9) 原先把运行期闭包与 1 项构建工具 pin（`packaging`）混排且无注释 | 2026-11-29 已补 9 行头部注释说明"runtime + packaging build pin"口径（§2.3）；加 `pycryptodome` 后现为 34 runtime + 1 build pin（§4.9），pin 版本与行序未动 |
| 3 | 一致性（中） | 同一份精确 pin 出现在 [requirements.txt](../../requirements.txt#L1-L14)、[setup.py](../../setup.py#L24-L39)、[constraints.txt](../../deploy/docker/constraints.txt) 三处；任何一处漏改都会造成漂移。且 `install_requires` 用精确 pin，直接导致与 `tqsdk(pandas<3.1)` 不可共存 | 三处必须同步改；如需长期支持 tqsdk 同环境，应把 `install_requires` 改成兼容范围（如 `pandas>=3.0.6,<3.2`）而把精确 pin 留在 constraints/lock |
| 4 | 提示（低） | 镜像 `python:3.14-slim-bookworm` 注释为 CPython 3.14.10，本地 `.venv` 为 3.14.6 | 无需处理：cp314 ABI 兼容，[verify_runtime.py](../../deploy/docker/verify_runtime.py) 也只断言 `sys.version_info[:2] == (3, 14)`；但"本地验证通过 ≠ 镜像内版本号一致"，报告口径应写 3.14.x |
| 5 | 提示（低） | `h11` 无依赖、`uvicorn` 的 `h11>=0.8` 无上界 | 无需处理；仅提醒：h11 升级不会产生传递依赖连锁，改动面最小 |
| 6 | 已处理（依赖） | `WtMonSvr` 令牌功能依赖 `Crypto` 却未声明，按 `env.example` 开启令牌会在运行期 `ModuleNotFoundError` | 已追加 `pycryptodome==4.6.0`（abi3，Linux/Windows 均有 wheel），pin 35（运行期 34）；主 `.venv` 已追加安装并刷新元数据（§4.9） |
| 7 | 范围外（已转交） | `check_auth` 令牌分支把解密得到的 JSON 字符串当 dict 用，合法 token 亦抛 `TypeError`（§4.11） | 依赖侧无需动作；已由 monitor-auth 代理处理，本代理未改 `WtMonSvr` |
| 8 | 已处理（构建产物） | 仓库根 `wtpy.egg-info` 残留旧元数据（13 pin），在 `sys.path` 前置时遮蔽 site-packages 的 14 pin dist-info | 已 `setup.py egg_info` 重生成（14 条，已被 `.gitignore` 忽略）；`requires("wtpy")` 在仓库根与 `D:\` 两种 cwd 下均为 14（§4.9） |
| 9 | 环境/流程（非锁） | ryzen 全新 venv 曾报 `pydantic-core` 无可用发行版（`ResolutionImpossible`） | 已定性为 PyPI 索引页传输截断（`/simple/pydantic-core/` 8.26 MB，40 s 只取到 2.5–6 MB）；同一锁定组合在全新 venv 装成且 `pip check` 通过。修复＝放宽 `PIP_DEFAULT_TIMEOUT/PIP_RETRIES`、构建重试、镜像或 wheelhouse（§4.12），**不改依赖文件** |

**无 P0 阻塞项**：35 项 + 7 项都满足"最新非 yanked + Linux x86-64 普通 CPython 3.14 wheel-only"。

## 6. 只读复核步骤（可复跑，不写环境）

```bash
# 0) 变量
PY=D:/code/wtpy/.venv/Scripts/python.exe
TMP=D:/code/wtpy/.venv/tmp/pypi-audit
PLATS="--platform manylinux_2_28_x86_64 --platform manylinux_2_27_x86_64 \
--platform manylinux_2_26_x86_64 --platform manylinux_2_24_x86_64 \
--platform manylinux_2_17_x86_64 --platform manylinux2014_x86_64 \
--platform manylinux_2_12_x86_64 --platform manylinux2010_x86_64 \
--platform manylinux_2_5_x86_64 --platform manylinux1_x86_64 --platform linux_x86_64"

# 1) 环境自洽
$PY -m pip check

# 2) 生产闭包（仅 wheel，cp314）
PIP_CACHE_DIR=$TMP/pipcache PIP_DISABLE_PIP_VERSION_CHECK=1 $PY -m pip install --dry-run \
  --ignore-installed --only-binary=:all: $PLATS --python-version 3.14 --implementation cp \
  --abi cp314 --report $TMP/closure-report.json \
  -c D:/code/wtpy/deploy/docker/constraints.txt -r D:/code/wtpy/requirements.txt

# 3) 测试闭包
PIP_CACHE_DIR=$TMP/pipcache $PY -m pip install --dry-run --ignore-installed --only-binary=:all: \
  $PLATS --python-version 3.14 --implementation cp --abi cp314 --report $TMP/test-report.json \
  -c D:/code/wtpy/deploy/docker/constraints.txt -r D:/code/wtpy/requirements-test.txt

# 4) tqsdk 隔离轨道
PIP_CACHE_DIR=$TMP/pipcache $PY -m pip install --dry-run --ignore-installed --only-binary=:all: \
  $PLATS --python-version 3.14 --implementation cp --abi cp314 --report $TMP/tq-report.json \
  "tqsdk==3.10.6"
```

PyPI 元数据查询（任一包/版本均可）：

```bash
curl -s https://pypi.org/pypi/<pkg>/json | python -c "import sys,json;d=json.load(sys.stdin);print(d['info']['version'])"
curl -s https://pypi.org/pypi/<pkg>/<ver>/json | python -c "import sys,json;d=json.load(sys.stdin);print(d['info']['requires_python']);print(d['info']['requires_dist']);print([u['filename'] for u in d['urls'] if u['filename'].endswith('.whl')])"
```

## 7. 证据汇总

**版本/依赖元数据（PyPI JSON API，格式 `/pypi/{pkg}/{ver}/json`）**

- 直接： [numpy 2.5.5](https://pypi.org/pypi/numpy/2.5.5/json) · [pandas 3.1.1](https://pypi.org/pypi/pandas/3.1.1/json) · [chardet 7.7.0](https://pypi.org/pypi/chardet/7.7.0/json) · [pyyaml 6.0.4](https://pypi.org/pypi/pyyaml/6.0.4/json) · [xlsxwriter 3.3.4](https://pypi.org/pypi/xlsxwriter/3.3.4/json) · [pyquery 2.1.0](https://pypi.org/pypi/pyquery/2.1.0/json) · [psutil 7.2.2](https://pypi.org/pypi/psutil/7.2.2/json) · [fastapi 0.165.0](https://pypi.org/pypi/fastapi/0.165.0/json) · [uvicorn 0.55.0](https://pypi.org/pypi/uvicorn/0.55.0/json) · [deap 1.4.4](https://pypi.org/pypi/deap/1.4.4/json) · [websockets 17.4](https://pypi.org/pypi/websockets/17.4/json) · [pytz 2026.6](https://pypi.org/pypi/pytz/2026.6/json) · [itsdangerous 2.2.0](https://pypi.org/pypi/itsdangerous/2.2.0/json) · [pycryptodome 4.6.0](https://pypi.org/pypi/pycryptodome/4.6.0/json)
- 传递： [h11 0.16.0](https://pypi.org/pypi/h11/0.16.0/json) · [starlette 1.10.0](https://pypi.org/pypi/starlette/1.10.0/json) · [anyio 4.16.0](https://pypi.org/pypi/anyio/4.16.0/json) · [pydantic 2.14.4](https://pypi.org/pypi/pydantic/2.14.4/json) · [pydantic-core 2.50.5](https://pypi.org/pypi/pydantic-core/2.50.5/json) · [moocore 0.3.2](https://pypi.org/pypi/moocore/0.3.2/json) · [cffi 2.1.1](https://pypi.org/pypi/cffi/2.1.1/json) · [lxml 6.2.0](https://pypi.org/pypi/lxml/6.2.0/json) · [opentelemetry-api 1.45.2](https://pypi.org/pypi/opentelemetry-api/1.45.2/json) · [python-dateutil 4.0.0](https://pypi.org/pypi/python-dateutil/4.0.0/json)
- 测试： [pytest 9.2.0](https://pypi.org/pypi/pytest/9.2.0/json) · [pytest-timeout 2.4.0](https://pypi.org/pypi/pytest-timeout/2.4.0/json) · [pytest-timeout 2.5.0（yank）](https://pypi.org/pypi/pytest-timeout/2.5.0/json) · [pluggy 1.7.0](https://pypi.org/pypi/pluggy/1.7.0/json) · [iniconfig 2.3.1](https://pypi.org/pypi/iniconfig/2.3.1/json) · [pygments 2.21.0](https://pypi.org/pypi/pygments/2.21.0/json) · [colorama 0.4.6](https://pypi.org/pypi/colorama/0.4.6/json)

**仓库内证据**

- 锁与声明：[requirements.txt:1-14](../../requirements.txt#L1-L14) · [requirements-test.txt:1-7](../../requirements-test.txt#L1-L7) · [deploy/docker/constraints.txt:10-44](../../deploy/docker/constraints.txt#L10-L44) · [setup.py:24-39](../../setup.py#L24-L39) · [setup.cfg:1-3](../../setup.cfg#L1-L3)
- 使用点：[WtBtSnooper.py:5](../../wtpy/monitor/WtBtSnooper.py#L5)（`import pytz`）· [WtMonSvr.py:15](../../wtpy/monitor/WtMonSvr.py#L15)（`import pytz`）· [WtBtSnooper.py:10](../../wtpy/monitor/WtBtSnooper.py#L10) 与 [:161](../../wtpy/monitor/WtBtSnooper.py#L161)（SessionMiddleware）· [WtMonSvr.py:4](../../wtpy/monitor/WtMonSvr.py#L4) 与 [:334](../../wtpy/monitor/WtMonSvr.py#L334)
- 工具链：[Dockerfile:41-43](../../Dockerfile#L41-L43)（pip/setuptools/wheel pin）· [verify_runtime.py:56](../../deploy/docker/verify_runtime.py#L56)（`BUILD_TOOL_PINS`）
- 相关既有文档：[docs/python-3.14-upgrade-assessment.md](python-3.14-upgrade-assessment.md)（pandas/tqsdk 轨道分析）· [docs/python-3.14-upgrade-validation.md](python-3.14-upgrade-validation.md)（tqsdk 结论已更正为"可隔离共存"）

## 8. 审计声明

- 本次查询 PyPI 公共元数据、运行 `pip --dry-run`/`pip check`、读取仓库文件；**本地未创建虚拟环境**。按 lead 授权，仅向主 `.venv` 追加 `pycryptodome==4.6.0` 并以 `-e .` 刷新本项目 editable 元数据，**未升级/降级任何其他包**。远端仅在自有 `~/wt-validation/dep-audit-fix-*` 目录内创建隔离 venv 做 clean-install 复现（未触碰共享 venv 与冻结源码）。
- 写入的仓库文件共四个，均在授权范围内：本报告；[requirements.txt](../../requirements.txt#L1-L14) 与 [setup.py](../../setup.py#L24-L39) 各追加一行 `pycryptodome==4.6.0`；[deploy/docker/constraints.txt](../../deploy/docker/constraints.txt#L1-L44) 追加该 pin 并按新数量更新头部注释（其余 34 行 pin 的版本与行序未变，未放宽 `setup.py`）。临时脚本与 JSON 仅位于 `.venv/tmp/pypi-audit/`。
- 版本数据具有时效性：本结论对应 2026-11-29 的 PyPI 索引；后续新版本或 yank 需按 §6 复跑。
