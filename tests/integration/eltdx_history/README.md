# eltdx 历史 K 线回补集成测试（T03）

覆盖 `wtpy/apps/EltdxHistory.py`：分页/批量/限速、周期与时间映射、量额单位、未复权基准、
旧 DSB 合并排序去重、临时文件校验与原子替换、断点续传、CLI 与报告。

**全部离线**：不安装 eltdx、不访问真实主站、不联网（`tests/integration/offline/test_offline_smoke.py`
会机械校验本目录不 import 任何网络模块）。

## 运行

    .venv/Scripts/python.exe -m pytest tests/integration/eltdx_history -q
    # 只看需要原生库的 DSB 往返
    .venv/Scripts/python.exe -m pytest tests/integration/eltdx_history -q -m native_dsb
    # 只看纯离线（无原生库也能全绿）
    .venv/Scripts/python.exe -m pytest tests/integration/eltdx_history -q -m "not native_dsb"

## 测试替身与边界

| 替身 | 用途 | 边界 |
| --- | --- | --- |
| `_real_shapes.py` | 真实 eltdx 3.3.7 的 `KlineBar`/`KlineSeries` 形状（`__slots__`、tz-aware `time`） | 形状取自 `outputs/eltdx/data/probe_bars_api.json`，不联网 |
| `FakeBarSource` | 导入器内部的分页/窗口/失败注入 | 绕过适配层，只测导入器本身 |
| `MemoryStore` | 不依赖原生库的 DSB 替身 | 把 K 线以 JSON 落到真实路径，仍走临时文件 + `os.replace` |
| `native_store` | 真实 `WtDataHelper.store_bars`/`read_dsb_bars` | 缺原生库时 `pytest.skip`，不会误报通过 |

真实 API 形状已按 T10 实测证据适配（`bars.get(code, *, period, start, count, adjust, ...)`、
count<=800、最新向历史、空页终止、无 has_more/日期窗口）；真实主站调用本身仍由 T10 复测，
本套件不发起网络请求。生产 CLI 默认创建真实 client，`--source-factory` 只是可选覆盖。

## 完成证据对应

| T03 完成证据 | 用例 |
| --- | --- |
| DSB 往返与输入夹具一致 | `test_atomic_commit.py::test_native_read_dsb_bars_roundtrip_matches_fixture` |
| 增量不丢旧数据 | `test_merge_dsb.py::test_import_keeps_existing_history` |
| 重复执行幂等 | `test_merge_dsb.py::test_second_run_is_idempotent`、`test_atomic_commit.py::test_native_second_run_does_not_rewrite_file` |
| 异常不写坏正式文件 | `test_atomic_commit.py::test_verify_failure_keeps_official_file`/`test_write_failure_keeps_official_file` |
| 断点续传 | `test_checkpoint_resume.py` |
| 分页/批量/限速 | `test_paging_batch_rate.py` |
| 周期、时间、量额、未复权 | `test_period_time_units.py` |
| CLI 与报告 | `test_history_cli.py`（默认真实 client 路径 + 可选工厂覆盖） |
| 真实 KlineBar/KlineSeries 归一化 | `test_client_source.py`（`_real_shapes.py` slots 替身；start/count 分页、u16 start 上限、空页终止、adjust=none） |
| 真实返回采样冻结 | `real_bars_sample.json` + `test_client_source.py::test_real_t10_samples_normalize_to_frozen_mapping`（取自 T10 `probe_bars_api.json` 的 day/1m/5m 采样，断言公共映射 date/time/vol/money） |

## 真实小样本复核（2026-11-30，sh600000）

T10 的真实 eltdx 3.3.7 装在该隔离解释器里（`outputs/eltdx/live/venv`，未安装进仓库 `.venv`）。
它缺 `chardet`（`wtpy` 包导入需要），因此用仓库 `.venv`（同为 CPython 3.14.6）借其 site-packages 运行，
**不修改任何 venv**：

    export PYTHONPATH=D:/code/wtpy/outputs/eltdx/live/venv/Lib/site-packages
    .venv/Scripts/python.exe -m wtpy.apps.EltdxHistory --codes SSE.600000         --start 2026-11-24 --end 2026-11-30 --period day         --root <scratch>/dsb --report <scratch>/day.json --page-size 200
    # period=day codes=1 fetched=5 added=5 ... source_version=eltdx:3.3.7 adjustment=none

    .venv/Scripts/python.exe -m wtpy.apps.EltdxHistory --codes SSE.600000         --start 2026-11-30 --end 2026-11-30 --period 1m         --root <scratch>/dsb --report <scratch>/m1.json --page-size 100
    # period=1m codes=1 fetched=240 added=240 pages=3

DSB 读回与 `outputs/eltdx/data/probe_bars_api.json` 的真实采样逐字段一致：
day 首根 2026-11-24 open 10.62/close 10.69、vol 72450360.0、money 771751360.0；
末根 2026-11-30 close 10.23、vol 135666432.0、money 1392568704.0；1m 240 根 09:31–15:00。
