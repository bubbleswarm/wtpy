#!/usr/bin/env python3
"""非容器方式跑 deploy/docker/verify_runtime.py 的检查项。

镜像里 STATE_DIRECTORIES 指向 /var/lib/wtpy/*，本机没有 root，不能创建这些路径。
因此这里只做**受控目录**替换：把模块级 STATE_DIRECTORIES 指向 ~/wt-validation/state-<pid>
下自建的 6 个目录（含 .keep，属主为当前用户），再调用同一个 main()。
不能覆盖的部分（真实 /var/lib/wtpy 路径、uid 10001 属主、Docker 卷拷贝语义）在报告里显式列出。
"""
from __future__ import annotations

import importlib.util
import json
import os
import pathlib
import sys
import tempfile

NAMES = ("monitor", "deploy", "datakit", "cta", "run", "storage")


def load_module(path):
    spec = importlib.util.spec_from_file_location("verify_runtime_under_test", path)
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(mod)
    return mod


def main() -> int:
    src = pathlib.Path(sys.argv[1] if len(sys.argv) > 1 else ".").resolve()
    vr_path = src / "deploy" / "docker" / "verify_runtime.py"
    root = pathlib.Path(tempfile.mkdtemp(prefix="val-state-", dir=str(src.parent)))
    dirs = []
    for name in NAMES:
        d = root / name
        d.mkdir(parents=True, exist_ok=True)
        (d / ".keep").write_text("keep\n", encoding="utf-8")
        dirs.append(str(d))

    report = {"verify_runtime": str(vr_path), "state_root": str(root),
              "original_state_dirs": None, "patched_state_dirs": dirs,
              "limitations": [
                  "real /var/lib/wtpy/* paths are not exercised (no root on this host)",
                  "runtime uid 10001 ownership is not exercised (host uid differs)",
                  "Docker named-volume ownership copy semantics cannot be covered without a daemon",
              ]}
    os.chdir(src)
    mod = load_module(vr_path)
    report["original_state_dirs"] = list(getattr(mod, "STATE_DIRECTORIES", ()))
    mod.STATE_DIRECTORIES = tuple(dirs)
    try:
        rc = mod.main() if hasattr(mod, "main") else 1
    except SystemExit as exc:
        rc = int(exc.code or 0)
    report["returncode"] = rc
    report["ok"] = rc == 0
    print(json.dumps(report, ensure_ascii=False, indent=1))
    return 0 if rc == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
