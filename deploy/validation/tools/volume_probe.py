#!/usr/bin/env python3
"""在容器内（以镜像默认非 root 用户）检查命名卷根目录的属主与真实可写性。

判据（对应 docker-runtime 的 .keep + uid 10001 改造）：
  1) 进程 euid 必须是期望的非 root uid；
  2) 卷根目录 uid 必须是期望 uid；
  3) 根目录下 .keep 存在且属主同为期望 uid；
  4) 以当前非 root 身份 mkstemp 真实写入并删除成功。

用法: volume_probe.py --root /mnt [--expect-uid 10001] [--json]
退出码: 0 全通过 / 1 有失败项。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default="/mnt")
    ap.add_argument("--expect-uid", type=int, default=10001)
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)

    expect = args.expect_uid
    root = args.root
    out = {"root": root, "expect_uid": expect, "problems": []}

    try:
        st = os.stat(root)
    except OSError as exc:
        out["problems"].append("cannot stat %s: %s" % (root, exc))
        st = None
    if st is not None:
        out["root_uid"] = st.st_uid
        out["root_gid"] = st.st_gid
    out["euid"] = os.geteuid()

    if out["euid"] != expect:
        out["problems"].append("euid=%s (expected %s; probe must run non-root)" % (out["euid"], expect))
    if st is not None and st.st_uid != expect:
        out["problems"].append("root uid=%s (expected %s)" % (st.st_uid, expect))

    keep = os.path.join(root, ".keep")
    out["keep_exists"] = os.path.exists(keep)
    if out["keep_exists"]:
        out["keep_uid"] = os.stat(keep).st_uid
        if out["keep_uid"] != expect:
            out["problems"].append(".keep uid=%s (expected %s)" % (out["keep_uid"], expect))
    else:
        out["problems"].append(".keep missing under %s" % root)

    try:
        fd, path = tempfile.mkstemp(dir=root, prefix=".valwrite-")
        os.write(fd, b"volume-probe\n")
        os.close(fd)
        os.unlink(path)
        out["write_ok"] = True
    except Exception as exc:
        out["write_ok"] = False
        out["problems"].append("non-root write failed: %s: %s" % (type(exc).__name__, exc))

    out["ok"] = not out["problems"]
    print(json.dumps(out, ensure_ascii=False))
    return 0 if out["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
