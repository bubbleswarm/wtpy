#!/usr/bin/env python3
"""扫描容器日志里不允许出现的失败特征（Traceback 等）。

用法: scan_logs.py --json <file> [<file> ...]   或   scan_logs.py --json -   (stdin)
退出码: 0 干净 / 1 命中禁止模式 / 2 用法错误。
"""
from __future__ import annotations

import argparse
import json
import sys

# (id, 正则, 说明) —— 命中即失败
FATAL = [
    ("traceback", r"Traceback \(most recent call last\)", "python 未捕获异常"),
    ("fatal_python", r"Fatal Python error", "解释器致命错误"),
    ("segfault", r"Segmentation fault|core dumped", "原生崩溃"),
    ("abort", r"\bterminate called after throwing\b", "C++ 未捕获异常"),
    ("signal6", r"Aborted \(core dumped\)", "SIGABRT"),
]
# 仅告警，不影响退出码
WARN = [
    ("error_line", r"\[(?:error|ERROR)\]"),
    ("critical_line", r"\[(?:critical|CRITICAL|fatal|FATAL)\]"),
]


def scan_text(name, text, out):
    for pid, pattern, desc in FATAL:
        import re

        hits = [i + 1 for i, line in enumerate(text.splitlines()) if re.search(pattern, line)]
        if hits:
            out["fatal"].append({"id": pid, "file": name, "lines": hits[:20], "count": len(hits), "desc": desc})
    for pid, pattern in WARN:
        n = len(re.findall(pattern, text))
        if n:
            out["warnings"].append({"id": pid, "file": name, "count": n})


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("paths", nargs="+", help="日志文件，或 - 表示 stdin")
    ap.add_argument("--json", action="store_true", help="输出 JSON 报告")
    args = ap.parse_args(argv)

    out = {"fatal": [], "warnings": [], "files": []}
    for path in args.paths:
        try:
            if path == "-":
                text = sys.stdin.read()
            else:
                with open(path, encoding="utf-8", errors="replace") as fh:
                    text = fh.read()
        except FileNotFoundError:
            out["files"].append({"path": path, "status": "missing"})
            continue
        out["files"].append({"path": path, "bytes": len(text), "lines": len(text.splitlines())})
        scan_text(path, text, out)

    out["ok"] = not out["fatal"]
    if args.json:
        print(json.dumps(out, ensure_ascii=False))
    else:
        for f in out["fatal"]:
            print(f"FATAL {f['id']} in {f['file']} lines {f['lines'][:5]} ({f['desc']})")
        print("OK" if out["ok"] else "FAILED", "|", " ".join(f"{f['path']}" for f in out["files"]))
    return 0 if out["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
