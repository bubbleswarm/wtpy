#!/usr/bin/env python3
"""通过 Tabby 内置 MCP 服务（http://127.0.0.1:3001/mcp，streamable HTTP）直接调用工具。

用途：宿主 dsh 的 Tabby MCP 客户端显示 disconnected、但 Tabby 桌面端仍在线时，
      用同一个本地 MCP 服务做只读远程核查（loopback，无凭据）。

用法:
  tabby_mcp.py --list-tools
  tabby_mcp.py --tool exec_command --arguments '{"sessionId":"...","command":"id -nG"}'
"""
from __future__ import annotations

import argparse
import json
import sys
import urllib.error
import urllib.request


def parse_body(raw, content_type):
    text = raw.decode("utf-8", "replace")
    if "text/event-stream" in (content_type or ""):
        payloads = [ln[5:].strip() for ln in text.splitlines() if ln.startswith("data:")]
        for p in reversed(payloads):
            try:
                return json.loads(p)
            except Exception:
                continue
        raise ValueError("no JSON data frame in SSE body: " + text[:200])
    return json.loads(text)


class Client:
    def __init__(self, endpoint):
        self.endpoint = endpoint
        self.session_id = None
        self._id = 0

    def _post(self, payload, expect_response=True):
        headers = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream"}
        if self.session_id:
            headers["Mcp-Session-Id"] = self.session_id
        req = urllib.request.Request(self.endpoint, data=json.dumps(payload).encode(), headers=headers, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=90) as resp:
                sid = resp.headers.get("Mcp-Session-Id") or resp.headers.get("mcp-session-id")
                if sid:
                    self.session_id = sid
                ctype = resp.headers.get("Content-Type", "")
                raw = resp.read()
        except urllib.error.HTTPError as exc:
            raise SystemExit("HTTP %s: %s" % (exc.code, exc.read()[:400].decode("utf-8", "replace")))
        if not raw or not expect_response:
            return None
        return parse_body(raw, ctype)

    def _rpc(self, method, params=None, notify=False):
        self._id += 1
        payload = {"jsonrpc": "2.0", "method": method}
        if not notify:
            payload["id"] = self._id
        if params is not None:
            payload["params"] = params
        return self._post(payload, expect_response=not notify)

    def initialize(self):
        res = self._rpc("initialize", {"protocolVersion": "2024-11-05", "capabilities": {},
                                       "clientInfo": {"name": "dsh-validation", "version": "0.1"}})
        self._rpc("notifications/initialized", {}, notify=True)
        return res


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--endpoint", default="http://127.0.0.1:3001/mcp")
    ap.add_argument("--list-tools", action="store_true")
    ap.add_argument("--tool")
    ap.add_argument("--arguments", default="{}")
    args = ap.parse_args(argv)

    cli = Client(args.endpoint)
    init = cli.initialize()
    if args.list_tools:
        res = cli._rpc("tools/list", {})
        tools = [t.get("name") for t in (res.get("result", {}).get("tools") or [])]
        print(json.dumps({"serverInfo": init.get("result", {}).get("serverInfo"), "count": len(tools), "tools": tools}, ensure_ascii=False))
        return 0
    if not args.tool:
        raise SystemExit("need --list-tools or --tool")
    res = cli._rpc("tools/call", {"name": args.tool, "arguments": json.loads(args.arguments)})
    print(json.dumps(res, ensure_ascii=False))
    return 1 if res.get("error") else 0


if __name__ == "__main__":
    sys.exit(main())
