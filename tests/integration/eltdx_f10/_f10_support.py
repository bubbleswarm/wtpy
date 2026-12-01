"""eltdx F10 集成测试的共享辅助。

模块名带 f10 前缀是刻意的：pytest 的 prepend 导入模式会把测试目录放进
sys.path，若这里叫 _support，就会和 tests/docker_runtime/_support.py 撞名
（同一 join 联合收集时先导入者胜出）。唯一模块名让两套测试可以一起收集。


全部离线：不安装 eltdx、不访问真实主站、不依赖网络；SQLite 是唯一后端。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
TESTS_ROOT = HERE.parents[1]
REPO_ROOT = HERE.parents[2]
FIXTURES_DIR = TESTS_ROOT / "fixtures" / "eltdx"

if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from wtpy.apps.EltdxConfig import EltdxStorage  # noqa: E402
from wtpy.apps.eltdx_f10 import F10Store  # noqa: E402

#: 五个冻结 F10 数据集与对应夹具文件。
F10_FIXTURES = {
    "profile": "f10_profile_sample.json",
    "financial": "f10_financial_sample.json",
    "dividend": "f10_dividend_sample.json",
    "theme": "f10_theme_sample.json",
    "announcement": "f10_announcement_sample.json",
}

ADJ_FACTOR_FIXTURE = "adj_factor_sample.json"
ATTACHMENT_FIXTURE = "f10_attachment_index_sample.json"


def load_fixture(name: str) -> dict[str, Any]:
    with (FIXTURES_DIR / name).open("r", encoding="utf-8") as handle:
        return json.load(handle)


def fixture_path(name: str) -> Path:
    return FIXTURES_DIR / name


def fixture_records(name: str) -> list[dict[str, Any]]:
    return list(load_fixture(name)["records"])


def make_store(root: Any) -> F10Store:
    return F10Store.open(root)


def make_storage(root: Any) -> EltdxStorage:
    return EltdxStorage.from_root(root)


def run_cli(root: Any, *argv: str, report: Any = None) -> tuple[int, dict[str, Any] | None]:
    """在进程内调用 CLI 主入口，返回 (退出码, JSON 报告)。"""
    from wtpy.apps.eltdx_f10.cli import main

    args = [*argv, "--root", str(root), "--quiet"]
    if report is not None:
        args.extend(["--report", str(report)])
    code = main(args)
    payload: dict[str, Any] | None = None
    if report is not None and Path(report).is_file():
        payload = json.loads(Path(report).read_text("utf-8"))
    return code, payload
