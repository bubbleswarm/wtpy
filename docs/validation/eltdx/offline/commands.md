# T07 离线回归命令原文（第 2 轮，可重放）

工作目录 `D:\code\wtpy`，Windows 11 + MSYS bash，全程离线。证据：第 2 轮 → `outputs/eltdx/offline/evidence/round2/`；第 1 轮证据保留在 `.../round1/`。

```bash
P=.venv/Scripts/python.exe
E=outputs/eltdx/offline/evidence/round2
mkdir -p $E docs/validation/eltdx/offline
```

## 0. 环境

```bash
$P -VV                                    # Python 3.14.6 (MSC v.1944 64bit)
$P -m pytest --version                     # pytest 9.2.0
git rev-parse HEAD                         # edd559160d09f40f3405e4c1818688b03a7da2f5
$P -c "import eltdx"                       # ModuleNotFoundError（未安装）
docker version --format '{{.Server.Version}}'   # 本轮不可达（仅探测，不构建）
```

## 1. 六目录联合 pytest（两个结果集）

```bash
DIRS="tests/integration/eltdx_parser tests/integration/eltdx_history tests/integration/eltdx_f10 \
      tests/integration/eltdx_end_to_end tests/unit/eltdx_common tests/docker_runtime"

# ① 含既有 loopback 端口用例：676 收集 / 669 通过 / 1 失败 / 6 跳过
$P -m pytest $DIRS -q -rA -p no:cacheprovider > $E/joint_with_loopback.log 2>&1

# ② 剔除该用例：669 通过 / 6 跳过 / 1 反选
$P -m pytest $DIRS -q -rA -p no:cacheprovider \
  --deselect tests/docker_runtime/test_compose_contract.py::test_ports_are_published_on_loopback_only \
  > $E/joint_without_loopback.log 2>&1
```

## 2. 既有回归

```bash
$P -m pytest tests/abi -q -rA -p no:cacheprovider > $E/reg_abi.log 2>&1                    # 137 passed
$P -m pytest tests/integration/offline -q -rA -p no:cacheprovider > $E/reg_integration_offline.log 2>&1   # 4 passed
$P -m pytest tests/datahelper -q -rA -p no:cacheprovider > $E/reg_datahelper.log 2>&1       # 124 passed, 1 skipped, 4 xfailed
$P -m pytest tests/integration -q -rA -p no:cacheprovider > $E/reg_integration_all.log 2>&1 # 320 passed, 1 skipped
```

## 3. 全仓库

```bash
$P -m pytest tests -q -p no:cacheprovider --collect-only > $E/repo_collect_all.log 2>&1
# 1242 collected, 2 errors（analytics pytest_plugins；tests/abi 与 tests/integration/abi 同名）

$P -m pytest tests -q -rA -p no:cacheprovider \
  --ignore=tests/analytics --ignore=tests/integration/abi \
  > $E/repo_run_minus_blockers.log 2>&1
# 1 failed, 1197 passed, 11 skipped, 4 xfailed in 383.77s
```

## 4. D1 最小复现

```bash
PYTHONIOENCODING=utf-8 $P -m pytest tests/docker_runtime/test_compose_contract.py -q \
  -p no:cacheprovider -k loopback > $E/repro_loopback_failure.log 2>&1
# 1 failed, 15 deselected
```

## 5. 静态检查（不写 __pycache__）

```bash
$P - <<'PY'
import os
roots = ["wtpy/apps","tests/integration/eltdx_parser","tests/integration/eltdx_history",
         "tests/integration/eltdx_f10","tests/integration/eltdx_end_to_end",
         "tests/unit/eltdx_common","tests/docker_runtime","demos/datakit_eltdx",
         "tests/fixtures","deploy/docker"]
files=[]
for r in roots:
    if os.path.isfile(r) and r.endswith(".py"): files.append(r); continue
    for dp,dn,fn in os.walk(r):
        dn[:] = [d for d in dn if d != "__pycache__"]
        files += [os.path.join(dp,f) for f in fn if f.endswith(".py")]
bad=[]
for f in sorted(set(files)):
    try: compile(open(f,"rb").read(), f, "exec")
    except SyntaxError as e: bad.append((f,str(e)))
print("COMPILED", len(set(files)), "FILES; SYNTAX_ERRORS", len(bad))
PY
# -> COMPILED 111 FILES; SYNTAX_ERRORS 0
```

## 6. diff 与写范围

```bash
git status --porcelain=v1 | sort > /tmp/gs_round2_start.txt   # 跑前
# ... 跑测试 ...
git status --porcelain=v1 | sort > /tmp/gs_round2_end.txt     # 跑后
diff /tmp/gs_round2_start.txt /tmp/gs_round2_end.txt           # rc=0，无新增/修改
git diff --stat HEAD                                           # 13 files changed, +339/−2308
```
