"""历史 K 线回补最小示例。

真实回补要连主站（需要 eltdx 与网络），因此这里只做参数转发，真正的实现在
wtpy.apps.EltdxHistory 的 CLI 里（分页/限速/断点/合并/原子替换/报告都已实现）：

    # 日线，回补到既有 market-data 卷（容器内路径）
    python demos/datakit_eltdx/run_history.py \
        --codes SSE.600000 --start 2024-01-01 --end 2026-11-29 --period day \
        --root /var/lib/wtpy/storage

    # 离线自测：用 --source-factory 指一个返回 BarSource 的工厂
    python demos/datakit_eltdx/run_history.py \
        --codes SSE.600000 --start 2026-01-01 --end 2026-01-31 --period 1m \
        --root ./storage --source-factory my_pkg.sources:make_source

其它参数（--resume/--dry-run/--report/--page-size/--max-rps/--period-dir 等）原样
透传给 wtpy.apps.EltdxHistory，见 `python -m wtpy.apps.EltdxHistory --help`。
"""

import argparse
import os

from wtpy.apps.EltdxHistory import run_cli


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="eltdx 历史 K 线回补示例")
    parser.add_argument("--codes", action="append", default=None, help="带市场信息的代码，可重复/逗号分隔")
    parser.add_argument("--start", required=True, metavar="YYYY-MM-DD")
    parser.add_argument("--end", required=True, metavar="YYYY-MM-DD")
    parser.add_argument("--period", default="day", metavar="1m|5m|day")
    parser.add_argument(
        "--root",
        default=os.getenv("WTPY_ELTDX_HISTORY_ROOT") or os.path.join(os.getcwd(), "storage"),
        help="DSB 根目录（默认 WTPY_ELTDX_HISTORY_ROOT 或 <cwd>/storage）",
    )
    args, extra = parser.parse_known_args(argv)

    forward = ["--start", args.start, "--end", args.end, "--period", args.period, "--root", args.root]
    for code in args.codes or ():
        forward.extend(["--codes", code])
    forward.extend(extra)
    return run_cli(forward)


if __name__ == "__main__":
    raise SystemExit(main())
