#!/usr/bin/env python3
"""对真实的 WtMonSvr 实例做 WebSocket 探测（协议与 tests/monitor/pushsvr_testlib.py 对齐）。

覆盖:
  1. 单连接 heartbeat -> {"type":"heartbeat","message":"pong"}
  2. subscribe 回显（服务端把请求原样回给客户端）
  3. 非 JSON 垃圾文本后连接仍可用（handler 容错，不会崩掉接收循环）
  4. 5 个客户端并发 heartbeat，全部收到 pong
  5. 关闭其中一个连接后，其余连接仍能正常收发（断连隔离）
  6. 正常关闭不抛异常（close handshake）

覆盖不到（明确记录，不假装覆盖）: 分组扇出（gplog/gpevt/chnlevt）。
  服务端 connect() 只有 session 里有 tokeninfo 才把连接加入 active_connections，
  未登录的外部客户端拿不到组推送；该路径由 tests/monitor 在进程内断言。

输出: JSON 报告到 stdout；任何断言失败 exit 1。
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
import traceback
import urllib.request

CONNECT_KW = dict(proxy=None, max_size=None, ping_interval=None, open_timeout=15)
PONG = {"type": "heartbeat", "message": "pong"}


def _connect(uri, **over):
    """兼容不同 websockets 版本：proxy 参数不是所有版本都接受。"""
    import websockets

    kw = dict(CONNECT_KW)
    kw.update(over)
    for attempt in (kw, {k: v for k, v in kw.items() if k != "proxy"}):
        try:
            return websockets.connect(uri, **attempt)
        except TypeError:
            continue
    return websockets.connect(uri, **{k: v for k, v in kw.items() if k != "proxy"})


def http_hasbt(base):
    out = {"url": base.rstrip("/") + "/hasbt"}
    try:
        with urllib.request.urlopen(out["url"], timeout=5) as resp:
            out["status"] = resp.status
            out["body"] = resp.read(400).decode("utf-8", "replace")
    except Exception as exc:  # noqa: BLE001
        out["status"] = None
        out["error"] = f"{type(exc).__name__}: {exc}"
    return out


async def _recv_with_timeout(ws, seconds=8.0):
    return json.loads(await asyncio.wait_for(ws.recv(), timeout=seconds))


async def probe(url, clients, results):
    # 1) heartbeat
    ws = await _connect(url).__aenter__()
    try:
        await ws.send(json.dumps({"type": "heartbeat"}))
        got = await _recv_with_timeout(ws)
        results.append({"case": "heartbeat", "ok": got == PONG, "got": got})
    except Exception as exc:  # noqa: BLE001
        results.append({"case": "heartbeat", "ok": False, "error": f"{type(exc).__name__}: {exc}"})

    # 2) subscribe 回显
    try:
        req = {"type": "subscribe", "groupid": "VAL-G1"}
        await ws.send(json.dumps(req))
        got = await _recv_with_timeout(ws)
        results.append({"case": "subscribe_echo", "ok": got == req, "got": got})
    except Exception as exc:  # noqa: BLE001
        results.append({"case": "subscribe_echo", "ok": False, "error": f"{type(exc).__name__}: {exc}"})

    # 3) 垃圾消息容错
    try:
        await ws.send("this is not json at all")
        await asyncio.sleep(0.3)
        await ws.send(json.dumps({"type": "heartbeat"}))
        got = await _recv_with_timeout(ws)
        results.append({"case": "garbage_tolerance", "ok": got == PONG, "got": got})
    except Exception as exc:  # noqa: BLE001
        results.append({"case": "garbage_tolerance", "ok": False, "error": f"{type(exc).__name__}: {exc}"})

    # 5) 建额外连接，全部拖到同一会话里做并发/断连用例
    extra = []
    for idx in range(clients - 1):
        try:
            ctx = _connect(url)
            ws_i = await ctx.__aenter__()
            extra.append((ctx, ws_i))
        except Exception as exc:  # noqa: BLE001
            results.append({"case": f"connect_extra_{idx}", "ok": False, "error": f"{type(exc).__name__}: {exc}"})
    results.append({"case": "connect_extra", "ok": len(extra) == clients - 1, "extra": len(extra)})

    # 4) 并发 heartbeat
    try:
        await asyncio.gather(*[w.send(json.dumps({"type": "heartbeat"})) for _, w in extra])
        gots = await asyncio.gather(*[_recv_with_timeout(w) for _, w in extra])
        results.append({"case": "concurrent_heartbeat", "ok": all(g == PONG for g in gots), "got": gots})
    except Exception as exc:  # noqa: BLE001
        results.append({"case": "concurrent_heartbeat", "ok": False, "error": f"{type(exc).__name__}: {exc}"})

    # 5) 断连隔离：关掉最后一个，其余仍可通
    if extra:
        ctx_last, ws_last = extra.pop()
        try:
            await ws_last.close()
            await ctx_last.__aexit__(None, None, None)
            results.append({"case": "close_one_client", "ok": True})
        except Exception as exc:  # noqa: BLE001
            results.append({"case": "close_one_client", "ok": False, "error": f"{type(exc).__name__}: {exc}"})
        try:
            if extra:
                await extra[0][1].send(json.dumps({"type": "heartbeat"}))
                got = await _recv_with_timeout(extra[0][1])
                results.append({"case": "survivors_after_disconnect", "ok": got == PONG, "got": got})
                await ws.send(json.dumps({"type": "heartbeat"}))
                got2 = await _recv_with_timeout(ws)
                results.append({"case": "primary_after_disconnect", "ok": got2 == PONG, "got": got2})
        except Exception as exc:  # noqa: BLE001
            results.append({"case": "survivors_after_disconnect", "ok": False, "error": f"{type(exc).__name__}: {exc}"})

    # 6) 干净关闭
    try:
        for ctx, w in extra:
            await w.close()
            await ctx.__aexit__(None, None, None)
        await ws.close()
        results.append({"case": "clean_close", "ok": True})
    except Exception as exc:  # noqa: BLE001
        results.append({"case": "clean_close", "ok": False, "error": f"{type(exc).__name__}: {exc}"})
    finally:
        try:
            await ws.__aexit__(None, None, None)
        except Exception:  # noqa: BLE001
            pass


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", required=True, help="ws://host:port/")
    ap.add_argument("--http", default=None, help="http://host:port (可选，先探测 /hasbt)")
    ap.add_argument("--clients", type=int, default=5)
    args = ap.parse_args(argv)

    report = {
        "url": args.url,
        "clients": args.clients,
        "python": sys.version.split()[0],
        "limitations": [
            "group fan-out (gplog/gpevt/chnlevt) is not exercised here: PushSvr.connect() only registers",
            "connections holding session['tokeninfo'] (authenticated cookies), so an anonymous client",
            "cannot receive group pushes; tests/monitor asserts that path in-process.",
        ],
    }
    if args.http:
        report["hasbt"] = http_hasbt(args.http)

    results = []
    try:
        asyncio.run(probe(args.url, args.clients, results))
    except Exception:  # noqa: BLE001
        report["fatal"] = traceback.format_exc()
    report["results"] = results
    failed = [r["case"] for r in results if not r.get("ok")]
    report["failed"] = failed
    report["ok"] = not failed and "fatal" not in report
    print(json.dumps(report, ensure_ascii=False))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
