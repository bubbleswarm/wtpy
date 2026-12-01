# T09 执行命令与环境记录

采样日期：2026-11-30（周一，连续竞价时段；当日为交易日）。
宿主：Windows，仓库 D:\\code\\wtpy，git HEAD edd5591（eltdx 集成分支工作区，含 T01–T08 变更）。

## 1. 隔离环境（不污染仓库 .venv）

```bash
mkdir -p outputs/eltdx/live
C:/Python314/python.exe -m venv outputs/eltdx/live/venv
outputs/eltdx/live/venv/Scripts/python.exe -m pip install --only-binary=:all: eltdx==3.3.7
outputs/eltdx/live/venv/Scripts/python.exe -m pip install --only-binary=:all: numpy pyyaml
outputs/eltdx/live/venv/Scripts/python.exe -c "import eltdx;print(eltdx.__version__, eltdx.__file__)"
```

结果：eltdx 3.3.7（cp310-abi3-win_amd64 wheel，`_native.pyd`）、numpy 2.5.5、pyyaml 6.0.4。
仓库 `.venv` 只以只读方式加入 PYTHONPATH（提供 wtpy 自身依赖：pandas/chardet 等），未安装任何包。

Parser 模式运行环境（复用仓库纯 Python wtpy 源码 + 隔离 venv 的 eltdx）：

```bash
export PYTHONPATH='D:/code/wtpy;D:/code/wtpy/.venv/Lib/site-packages'
export PYTHONIOENCODING=utf-8
outputs/eltdx/live/venv/Scripts/python.exe outputs/eltdx/live/scripts/live_sample.py --mode parser ...
```

## 2. 网络与主站探测

```bash
for hp in 119.147.212.81:7709 124.71.187.122:7709 180.153.18.170:7709 122.51.120.217:7709 218.108.98.244:7709; do
  (echo > /dev/tcp/${hp%%:*}/${hp##*:}) >/dev/null 2>&1 && echo "OPEN $hp" || echo "CLOSED/TIMEOUT $hp"
done
```

结果：124.71.187.122 / 180.153.18.170 / 122.51.120.217 OPEN；119.147.212.81、218.108.98.244 超时。
主站信息仅使用公开文档/上游内置默认列表（eltdx `hosts.FALLBACK_HOSTS`，端口 7709），未做端口扫描。

## 3. 原始行情采样（raw）

```bash
# 冒烟
.../python.exe outputs/eltdx/live/scripts/live_sample.py --mode raw --run-id smoke_raw \
  --codes sh600000,sz000001 --duration 45

# 长时间：5 只，13:56–15:06，14:21 注入链路失效并恢复
.../python.exe outputs/eltdx/live/scripts/live_sample.py --mode raw --run-id raw_close \
  --codes sh600000,sh600519,sz000001,sz000858,sh601318 --duration 4200 \
  --inject-after 1500 --recover-seconds 180

# 100 只规模
.../python.exe outputs/eltdx/live/scripts/live_sample.py --mode raw --run-id scale100_raw \
  --codes <50 只 sh + 50 只 sz> --duration 60
```

## 4. Parser 采样（真实 eltdx + 假引擎，不经过原生引擎回调）

```bash
.../python.exe outputs/eltdx/live/scripts/live_sample.py --mode parser --run-id parser_close \
  --codes sh600000,sh600519,sz000001,sz000858,sh601318 --duration 4250 \
  --inject-after 1800 --dynamic 600,900

.../python.exe outputs/eltdx/live/scripts/live_sample.py --mode parser --run-id scale100_parser \
  --codes <同上 100 只> --duration 60
```

## 5. 腾讯行情逐字段对照（同一服务器时间对齐）

```bash
.../python.exe outputs/eltdx/live/scripts/cross_source_aligned.py --run-id cross_aligned_1411
.../python.exe outputs/eltdx/live/scripts/cross_source_aligned.py --run-id cross_host_sh  --hosts 180.153.18.170:7709 --poll-seconds 5
.../python.exe outputs/eltdx/live/scripts/cross_source_aligned.py --run-id cross_host_hw  --hosts 124.71.187.122:7709 --poll-seconds 5
```

可信源：腾讯行情 `https://qt.gtimg.cn/q=...`（公开 HTTP，GBK），字段含义按公开字段序（3=现价、4=昨收、5=今开、6=累计量(手)、9..18=买一..买五、19..28=卖一..卖五、30=服务器时间、33/34=最高/最低、37=成交额(万元)）。

## 6. 目标集合清空 / 重新订阅

```bash
.../python.exe outputs/eltdx/live/scripts/parser_empty_targets.py --run-id empty_targets
```

## 7. 数据分析

```bash
.../python.exe outputs/eltdx/live/scripts/analyze_live.py --run <run-id>
```

## 8. DSB 可行性排查（阻塞证据）

```bash
# 仓库内没有任何原生扩展
outputs/eltdx/live/venv/Scripts/python.exe -c "import wtpy.wtcore"   # ModuleNotFoundError
# PyPI 官方 wheel 是纯 Python（py3-none-any），不含 wtcore
C:/Python314/python.exe -m pip download wtpy==0.9.9.3 --no-deps --only-binary=:all: -d outputs/eltdx/live/wheels
C:/Python314/python.exe -m zipfile -l outputs/eltdx/live/wheels/wtpy-0.9.9.3-py3-none-any.whl | grep -c -E 'wtcore|\.pyd'   # 0
# T08 构建的本地镜像同样没有 wtcore
docker run --rm --entrypoint python wtpy-eltdx:eltdx-qa-20261130T132035 -c "import wtpy.wtcore"   # ModuleNotFoundError

## 9. T02 修复后修订复测（R3/R4）

```bash
# R3（sha256 4172c8df…）
.../python.exe outputs/eltdx/live/scripts/live_sample.py --mode parser --run-id parser_rev6 \
  --codes sh600000,sh600519,sz000001,sz000858,sh601318 --duration 150 \
  --inject-after 90 --dynamic 30,60

# R4（sha256 ed1a4ebf…，byref(tick)）：假引擎支持 POINTER(WTSTickStruct)
.../python.exe outputs/eltdx/live/scripts/live_sample.py --mode parser --run-id r4_parser --duration 120 --dynamic 20,50
.../python.exe outputs/eltdx/live/scripts/live_sample.py --mode raw    --run-id r4_raw    --duration 120
.../python.exe outputs/eltdx/live/scripts/compare_parser_vs_raw.py --run r4_parser --raw-run r4_raw
.../python.exe outputs/eltdx/live/scripts/parser_empty_targets.py --run-id r4_empty
.../python.exe outputs/eltdx/live/scripts/live_sample.py --mode parser --run-id r4_inject --duration 70 --inject-after 30
```

R4 实测 `push_quote_from_extended_parser` 的 tick 实参为 `ctypes.CArgObject`（`byref(WTSTickStruct)`）；假引擎按指针解引用后 45 条 join / 450 个五档字段 0 不一致。

## 10. 汇总

```bash
.../python.exe outputs/eltdx/live/scripts/final_facts.py
.../python.exe outputs/eltdx/live/scripts/summarize_runs.py
```
```
