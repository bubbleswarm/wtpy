"""eltdx 全链路集成测试（T06）的共享辅助。

模块名刻意不叫 `_support`：pytest 默认 prepend 导入模式会把测试文件所在目录插入
sys.path，`tests/integration/eltdx_f10/_support.py` 与 `tests/docker_runtime/_support.py`
曾因同名互相覆盖（T04 已改名为 `_f10_support.py`），新增模块不得再引入同名模块。

全部离线：不安装 eltdx、不访问行情主站、不写仓库目录，只在 tmp_path 下建数据根。
"""

from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import os
import sys
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parents[2]
TESTS_ROOT = REPO_ROOT / "tests"
FIXTURES_DIR = TESTS_ROOT / "fixtures" / "eltdx"
DOCKER_DIR = REPO_ROOT / "deploy" / "docker"
PARSER_TESTS = TESTS_ROOT / "integration" / "eltdx_parser"

for _path in (REPO_ROOT, PARSER_TESTS):
    if str(_path) not in sys.path:
        sys.path.insert(0, str(_path))

from mock_eltdx import (  # noqa: E402
    MockClient,
    MockClock,
    MockEngine,
    MockFactory,
    load_quote_records,
    wait_until,
)

from wtpy.apps.EltdxHistory import BarPage  # noqa: E402

__all__ = [
    "ADJ_EVENT_FIXTURE",
    "ADJ_EVENT_SCHEMA",
    "ATTACHMENT_FIXTURE",
    "CONTAINER_DATA_ROOT",
    "F10_FIXTURES",
    "FIXTURES_DIR",
    "JsonDsbStore",
    "MockClient",
    "MockClock",
    "MockEngine",
    "MockFactory",
    "OfflineBarSource",
    "RecordingEngine",
    "REPO_ROOT",
    "fixture_path",
    "fixture_records",
    "load_fixture",
    "load_launcher",
    "load_quote_records",
    "run_f10_cli",
    "sync_all_f10",
    "wait_until",
    "write_parser_config",
]

#: 契约第十三节的容器内数据根；compose.eltdx.yaml 与 datakit/eltdx.yaml 必须一致。
CONTAINER_DATA_ROOT = "/var/lib/wtpy/storage/eltdx"

#: 五个冻结 F10 数据集与对应夹具（与 T04 的 `_f10_support.py` 同源，但只依赖夹具本身）。
F10_FIXTURES = {
    "profile": "f10_profile_sample.json",
    "financial": "f10_financial_sample.json",
    "dividend": "f10_dividend_sample.json",
    "theme": "f10_theme_sample.json",
    "announcement": "f10_announcement_sample.json",
}
#: 复权事件夹具是「上游形状」（responses[].items[]，四元组齐全）；CLI 的 --input 只收
#: records 数组，所以由 sync_all_f10 展平后再导入。legacy adj_factor_sample.json 已弃用。
ADJ_EVENT_FIXTURE = "adj_factor_event_sample.json"
ADJ_EVENT_SCHEMA = "eltdx.adj_factor_event.v1"
ATTACHMENT_FIXTURE = "f10_attachment_index_sample.json"


def fixture_path(name: str) -> Path:
    return FIXTURES_DIR / name


def load_fixture(name: str) -> dict[str, Any]:
    with fixture_path(name).open("r", encoding="utf-8") as handle:
        return json.load(handle)


def fixture_records(name: str) -> list[dict[str, Any]]:
    return [dict(record) for record in load_fixture(name)["records"]]


def write_parser_config(path: Any, **overrides: Any) -> Path:
    """写一份最小 `eltdx.yaml`，默认启用并订阅一只沪市股票。

    JSON 是 YAML 的子集，因此这里用 json.dumps 生成文档：既不依赖测试进程里的
    PyYAML 版本，也不会因为 Windows 反斜杠转义写坏 data_root。
    """
    target = Path(path)
    document: dict[str, Any] = {
        "parser_id": "eltdx",
        "enabled": True,
        "codes": ["SSE.600000"],
        "timeout": 3.0,
        "pool_size": 2,
        "lot_size": 100.0,
        "sec_type": "stock",
        "data_root": str(target.parent / "eltdx"),
    }
    document.update(overrides)
    text = "".join(
        "%s: %s\n" % (key, json.dumps(value, ensure_ascii=False))
        for key, value in document.items()
    )
    target.write_text(text, encoding="utf-8")
    return target


class RecordingEngine:
    """记录扩展解析器注册与 push 的引擎替身。

    不加载原生 `WtDtEngine`：T06 要验证的是启动器→配置→解析器→引擎入口这条
    Python 链路，原生引擎由 T07/T09 的真机验收覆盖。

    原生签名是 `push_quote_from_extended_parser(parser_id, WTSTickStruct*, proc_flag)`：
    解析器必须 `ctypes.byref(tick)` 传指针，按值传结构体会在真实引擎里踩栈（T02 原生
    矩阵：按值在 MainThread/worker 都 139，byref 均正常），因此这里记录 `is_pointer`
    与 `pointer_null`，字段断言统一走 `tick()` 解引用。
    """

    def __init__(self) -> None:
        self.parsers: list[Any] = []
        self.pushes: list[dict[str, Any]] = []

    def add_exetended_parser(self, parser: Any) -> bool:
        """名字与 WT 原生接口一致（原库拼写就是 exetended）。"""
        self.parsers.append(parser)
        return True

    def push_quote_from_extended_parser(self, parser_id: str, tick: Any, proc_flag: int) -> bool:
        is_pointer = hasattr(tick, "_obj")
        self.pushes.append(
            {
                "parser_id": parser_id,
                "tick": tick,
                "proc_flag": proc_flag,
                "is_pointer": is_pointer,
                # byref() 后的 CArgObject 恒为非空；NULL 指针只用于兜底断言。
                "pointer_null": is_pointer and not bool(tick),
            }
        )
        return True

    def tick(self, index: int = -1) -> Any:
        """返回解引用后的 WTSTickStruct（byref 传参时取 `_obj`）。"""
        pointer = self.pushes[index]["tick"]
        return getattr(pointer, "_obj", pointer)


class OfflineBarSource:
    """离线 BarSource：按 trade_date 过滤、按 page/page_size 分页。"""

    def __init__(
        self,
        bars: Iterable[Mapping[str, Any]] | None = None,
        *,
        source_version: str = "offline-eltdx-3.3.7",
        has_more: bool | None = None,
        fail: bool = False,
    ) -> None:
        self.source_version = source_version
        self.calls: list[dict[str, Any]] = []
        self._bars = [dict(bar) for bar in bars or ()]
        self._has_more = has_more
        self._fail = fail

    def fetch(
        self,
        full_code: str,
        period: str,
        start_date: int,
        end_date: int,
        page: int,
        page_size: int,
    ) -> BarPage:
        self.calls.append(
            {
                "full_code": full_code,
                "period": str(period).lower(),
                "start": int(start_date),
                "end": int(end_date),
                "page": int(page),
                "page_size": int(page_size),
            }
        )
        if self._fail:
            raise RuntimeError("injected upstream failure")
        rows = [
            row
            for row in self._bars
            if int(start_date) <= int(row["trade_date"]) <= int(end_date)
        ]
        chunk = rows[int(page) * int(page_size) : (int(page) + 1) * int(page_size)]
        if self._has_more is None:
            has_more = (int(page) + 1) * int(page_size) < len(rows)
        else:
            has_more = bool(self._has_more)
        return BarPage(bars=[dict(row) for row in chunk], has_more=has_more)


class JsonDsbStore:
    """不依赖原生库的 DSB 替身：把 K 线以 JSON 落到真实路径。

    仍然走 `commit_bars` 的「临时文件 → 读回校验 → os.replace」，因此原子替换与
    字段往返语义被真实文件系统检验；只有编码不是原生 DSB。
    """

    def __init__(self) -> None:
        self.writes: list[tuple[str, int, str]] = []

    def read(self, path: str) -> list[dict[str, Any]]:
        if not os.path.isfile(path):
            return []
        with open(path, "r", encoding="utf-8") as handle:
            return [dict(row) for row in json.load(handle)]

    def write(self, path: str, bars: Sequence[Mapping[str, Any]], wt_period: str) -> None:
        self.writes.append((path, len(bars), wt_period))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as handle:
            json.dump([dict(bar) for bar in bars], handle)


_LAUNCHER: Any = None


def load_launcher() -> Any:
    """按文件路径加载 `deploy/docker/run_datakit.py`（不执行 main()）。"""
    global _LAUNCHER
    if _LAUNCHER is None:
        path = DOCKER_DIR / "run_datakit.py"
        spec = importlib.util.spec_from_file_location("wtpy_run_datakit_e2e", path)
        if spec is None or spec.loader is None:  # pragma: no cover - 文件必存在
            raise RuntimeError("无法加载启动器：%s" % (path,))
        module = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = module
        spec.loader.exec_module(module)
        _LAUNCHER = module
    return _LAUNCHER


def run_f10_cli(
    root: Any,
    *argv: str,
    report: Any = None,
) -> tuple[int, dict[str, Any] | None]:
    """进程内调用 F10 CLI，返回 (退出码, JSON 报告)；不启动子进程、不碰网络。

    CLI 的 JSON 摘要打印到 stdout（`--quiet` 会关掉它），因此这里捕获 stdout 解析，
    并在给了 --report 时优先读报告文件——两条路径都验证到。
    """
    from wtpy.apps.eltdx_f10.cli import main

    args = [*argv, "--root", str(root)]
    if report is not None:
        args.extend(["--report", str(report)])
    buffer = io.StringIO()
    with contextlib.redirect_stdout(buffer):
        code = main(args)
    payload: dict[str, Any] | None = None
    if report is not None and Path(report).is_file():
        payload = json.loads(Path(report).read_text("utf-8"))
    if payload is None:
        printed = buffer.getvalue().strip()
        if printed:
            payload = json.loads(printed.splitlines()[-1])
    return code, payload


def adj_event_responses() -> list[dict[str, Any]]:
    """返回夹具里的上游 AdjustmentFactor 响应（每证券一组 items）。"""
    return [dict(response) for response in load_fixture(ADJ_EVENT_FIXTURE).get("responses", ())]


def adj_event_records() -> list[dict[str, Any]]:
    """把上游响应展平为记录数组；四个系数一个都不能少（缺 offset 视为脏数据）。"""
    records: list[dict[str, Any]] = []
    for response in adj_event_responses():
        security = str(response["security"])
        for item in response.get("items", ()):
            records.append(
                {
                    "security": security,
                    "event_date": item.get("event_date") or item.get("date"),
                    "event_time": item.get("event_time") or 150000,
                    "qfq_scale": item["qfq_scale"],
                    "qfq_offset": item["qfq_offset"],
                    "hfq_scale": item["hfq_scale"],
                    "hfq_offset": item["hfq_offset"],
                }
            )
    return records


def write_adj_event_document(root: Any) -> Path:
    """在数据根目录旁边写一份 records 形状的复权事件文档，供 `--input` 导入。"""
    target = Path(root).parent / "eltdx_adj_factor_event.records.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        json.dumps(
            {"schema": ADJ_EVENT_SCHEMA, "records": adj_event_records()},
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    return target


def sync_all_f10(root: Any, *, report: Any = None) -> tuple[int, dict[str, Any] | None]:
    """把五个 F10 数据集、附件索引与复权事件一次性 sync 进 root。"""
    inputs: list[str] = []
    for name in F10_FIXTURES.values():
        inputs.extend(["--input", str(fixture_path(name))])
    inputs.extend(["--input", str(fixture_path(ATTACHMENT_FIXTURE))])
    inputs.extend(["--input", str(write_adj_event_document(root))])
    return run_f10_cli(root, "sync", *inputs, report=report)
