#!/usr/bin/env python3
"""只读探测 shipped Linux .so 的运行态证据（与 linux-integration 的逐库判据一致）。

判据: ldd 无 not found；readelf GLIBC_* 最大值 ≤ 目标 glibc；nm -D 导出符号数非零；
      指定解释器进程内 ctypes.CDLL 全部成功；5 个 porter 库 get_version() 含 v0.9.9。
不写任何文件、不启动引擎、不修改被探测目录。

用法: python probe_linux_native.py <wrapper/linux> [--json] [--target-glibc 2.36]
"""
from __future__ import annotations

import argparse
import ctypes
import glob
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys

PORTER_LIBS = ["libWtPorter.so", "libWtBtPorter.so", "libWtDtPorter.so", "libWtDtServo.so", "libWtExecMon.so"]


def run(cmd):
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=60).stdout
    except Exception:
        return ""


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("wrapper_dir")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--target-glibc", default="2.36")
    args = ap.parse_args(argv)

    d = os.path.abspath(args.wrapper_dir)
    rows = []
    have_readelf = bool(shutil.which("readelf"))
    have_nm = bool(shutil.which("nm"))

    for so in sorted(glob.glob(os.path.join(d, "*.so"))):
        base = os.path.basename(so)
        data = open(so, "rb").read()
        row = {
            "library": base,
            "size": len(data),
            "sha256": hashlib.sha256(data).hexdigest(),
        }
        ldd = run(["ldd", so]) if shutil.which("ldd") else ""
        row["ldd_missing"] = len(re.findall(r"not found", ldd))
        if have_readelf:
            vers = re.findall(r"GLIBC_([0-9.]+)", run(["readelf", "--version-info", so]))
            row["glibc_max"] = max(vers, key=lambda v: tuple(int(x) for x in v.split(".") if x.isdigit())) if vers else None
        else:
            row["glibc_max"] = None
        row["nm_exports"] = None
        if have_nm:
            row["nm_exports"] = len([ln for ln in run(["nm", "-D", "--defined-only", so]).splitlines() if ln.strip()])
        rows.append(row)

    report = {
        "wrapper_dir": d,
        "python": sys.version.split()[0],
        "executable": sys.executable,
        "binutils": {"readelf": have_readelf, "nm": have_nm},
        "target_glibc": args.target_glibc,
        "libraries": rows,
    }

    # 进程内 dlopen（LD_LIBRARY_PATH 已由调用方设置）
    dlopen = {}
    for so in sorted(glob.glob(os.path.join(d, "*.so"))):
        try:
            ctypes.CDLL(so)
            dlopen[os.path.basename(so)] = "ok"
        except OSError as exc:
            dlopen[os.path.basename(so)] = "FAIL: " + str(exc)
    report["dlopen"] = dlopen

    # porter 家族 get_version
    versions = {}
    for name in PORTER_LIBS:
        path = os.path.join(d, name)
        if not os.path.exists(path):
            versions[name] = "missing"
            continue
        lib = ctypes.CDLL(path)
        if hasattr(lib, "get_version"):
            lib.get_version.restype = ctypes.c_char_p
            versions[name] = lib.get_version().decode()
        else:
            versions[name] = "no get_version export"
    report["get_version"] = versions

    checks = {
        "ldd_clean": all(r["ldd_missing"] == 0 for r in rows),
        "today_exports_nonzero": all((r["nm_exports"] or 0) > 0 for r in rows) if have_nm else None,
        "dlopen_all_ok": all(v == "ok" for v in dlopen.values()),
        "porter_versions_ok": all("v0.9.9" in versions.get(n, "") for n in PORTER_LIBS),
    }
    if have_readelf:
        def _key(v):
            return tuple(int(x) for x in v.split(".") if x.isdigit())
        tgt = _key(args.target_glibc)
        checks["glibc_within_target"] = all(
            r["glibc_max"] is None or _key(r["glibc_max"]) <= tgt for r in rows
        )
    report["checks"] = checks
    report["ok"] = all(v for v in checks.values() if v is not None)

    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print("== dir:", d)
        print("== interpreter: %s %s" % (report["python"], report["executable"]))
        print("== binutils: readelf=%s nm=%s  target_glibc<=%s" % (have_readelf, have_nm, args.target_glibc))
        print()
        print("%-30s %9s %-18s %-6s %-8s %-6s %-7s %s" % (
            "library", "size", "sha256[:16]", "ldd", "maxGLIBC", "nm", "dlopen", "get_version"))
        for r in rows:
            print("%-30s %9d %-18s %-6s %-8s %-6s %-7s %s" % (
                r["library"], r["size"], r["sha256"][:16],
                "ok" if r["ldd_missing"] == 0 else str(r["ldd_missing"]) + "-MISS",
                r["glibc_max"] or "n/a",
                r["nm_exports"] if r["nm_exports"] is not None else "n/a",
                "ok" if dlopen[r["library"]] == "ok" else "FAIL",
                versions.get(r["library"], "")))
        print()
        for k, v in checks.items():
            print("check %-22s %s" % (k, v))
        print("RESULT:", "PASS" if report["ok"] else "FAIL")
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
