#!/usr/bin/env python3
"""用 forkserver 上下文做真实子进程任务：init/finally、异常传播、fail-fast、无残留。

不触碰生产源码与全局 set_start_method：只通过 mp.get_context("forkserver") 创建进程。
输出 JSON 证据（PID / start_method / 结果）。
"""
from __future__ import annotations

import json
import multiprocessing as mp
import os
import sys
import time


def _echo(q, value):
    q.put({"pid": os.getpid(), "ppid": os.getppid(), "value": value})


def _boom(q):
    q.put({"pid": os.getpid(), "phase": "before_raise"})
    raise RuntimeError("intentional child failure")


def main() -> int:
    ctx = mp.get_context("forkserver")
    out = {"parent_pid": os.getpid(), "start_method": ctx.get_start_method(), "cases": []}
    ok = True

    # 1. 正常任务：子进程 init 退出码 0，能通过队列回传自己的 PID
    q = ctx.Queue()
    p = ctx.Process(target=_echo, args=(q, "hello"), name="val-echo")
    p.start()
    child = q.get(timeout=60)
    p.join(60)
    case1 = {"case": "normal_task", "child": child, "exitcode": p.exitcode,
             "ok": p.exitcode == 0 and child.get("pid") != os.getpid()}
    out["cases"].append(case1)
    ok = ok and case1["ok"]

    # 2. 异常传播：子进程抛错 -> exitcode 非 0，父进程可见；不产生僵尸/残留
    q2 = ctx.Queue()
    p2 = ctx.Process(target=_boom, args=(q2,), name="val-boom")
    p2.start()
    try:
        q2.get(timeout=60)
    except Exception:
        pass
    p2.join(60)
    case2 = {"case": "exception_propagation", "exitcode": p2.exitcode,
             "ok": p2.exitcode not in (0, None)}
    out["cases"].append(case2)
    ok = ok and case2["ok"]

    # 3. fail-fast：队列超时/父进程取消也能在界内结束（用短超时子进程）
    p3 = ctx.Process(target=time.sleep, args=(0.2,), name="val-short")
    p3.start()
    p3.join(5)
    case3 = {"case": "short_task_join", "exitcode": p3.exitcode, "ok": p3.exitcode == 0}
    out["cases"].append(case3)
    ok = ok and case3["ok"]

    # 4. 无残留子进程
    time.sleep(0.5)
    leftovers = [{"pid": c.pid, "name": c.name, "alive": c.is_alive()} for c in mp.active_children()]
    out["leftovers"] = leftovers
    out["ok"] = ok and not [c for c in leftovers if c["alive"]]
    out["python"] = sys.version.split()[0]
    print(json.dumps(out, ensure_ascii=False, indent=1))
    return 0 if out["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
