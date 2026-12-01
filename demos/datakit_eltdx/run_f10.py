"""F10 本地库最小示例：sync → verify → backup → 除权因子读回，全程离线。

默认把仓库里的脱敏夹具（tests/fixtures/eltdx）当作上游 JSON：

    python demos/datakit_eltdx/run_f10.py --root ./eltdx-f10-demo

换自己的 JSON 目录：

    python demos/datakit_eltdx/run_f10.py --root /tmp/f10 --fixtures /path/to/json

只依赖标准库 + wtpy，不导入 eltdx、不访问网络。
"""

import argparse
import os

HERE = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
DEFAULT_FIXTURES = os.path.join(REPO_ROOT, "tests", "fixtures", "eltdx")

#: 与 tests/fixtures/eltdx 对应的七个文档（五个 F10 数据集 + 附件索引 + 除权因子）。
INPUT_DOCUMENTS = (
    "f10_profile_sample.json",
    "f10_financial_sample.json",
    "f10_dividend_sample.json",
    "f10_theme_sample.json",
    "f10_announcement_sample.json",
    "f10_attachment_index_sample.json",
    "adj_factor_sample.json",
)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="eltdx F10 本地库示例")
    parser.add_argument("--root", default=os.path.join(os.getcwd(), "eltdx-f10-demo"), help="F10 数据根目录")
    parser.add_argument("--fixtures", default=DEFAULT_FIXTURES, help="上游 JSON 目录")
    args = parser.parse_args(argv)

    from wtpy.apps import EltdxDataLoader, EltdxStorage, backup_database
    from wtpy.apps.eltdx_f10.cli import main as f10_cli

    inputs = []
    for name in INPUT_DOCUMENTS:
        path = os.path.join(args.fixtures, name)
        if not os.path.isfile(path):
            raise SystemExit("缺少输入文档 %s；用 --fixtures 指向自己的 JSON 目录" % (path,))
        inputs.extend(["--input", path])

    # sync 持单写入者锁并快速失败；不要在实时 Parser 回调里调用。
    if f10_cli(["sync", *inputs, "--root", args.root]) != 0:
        return 1
    if f10_cli(["verify", "--root", args.root]) != 0:
        return 1

    storage = EltdxStorage.from_root(args.root)
    destination = os.path.join(storage.backups_dir, "demo.sqlite3")
    backup = backup_database(storage.db_path, destination, overwrite=True)
    print("备份：%s（%d 字节，sha256=%s）" % (backup["destination"], backup["bytes"], backup["sha256"]))
    print("注意：backup 只含 SQLite 库文件；raw JSON 在 %s，附件在 %s，迁移/备份必须一起搬。"
          % (storage.raw_dir, storage.attachments_dir))

    loader = EltdxDataLoader(root=args.root)

    def feeder(stdCode, dates, factors):
        print("因子：%s → %d 条，最新 %s=%s" % (stdCode, len(dates), dates[-1], factors[-1]))

    loaded = loader.load_adj_factors("SSE.600000", feeder)
    print("load_adj_factors 返回：%s" % (loaded,))
    return 0 if loaded else 1


if __name__ == "__main__":
    raise SystemExit(main())
