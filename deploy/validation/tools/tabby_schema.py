#!/usr/bin/env python3
"""列出 Tabby MCP 工具的输入 schema（只读，不触碰任何秘密值）。"""
import json, sys, urllib.request

ENDPOINT = "http://127.0.0.1:3001/mcp"

class C:
    def __init__(self):
        self.sid = None
        self.i = 0
    def post(self, payload):
        h = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream"}
        if self.sid:
            h["Mcp-Session-Id"] = self.sid
        req = urllib.request.Request(ENDPOINT, data=json.dumps(payload).encode(), headers=h, method="POST")
        with urllib.request.urlopen(req, timeout=120) as r:
            sid = r.headers.get("Mcp-Session-Id")
            if sid:
                self.sid = sid
            ctype = r.headers.get("Content-Type") or ""
            raw = r.read().decode("utf-8", "replace")
        if not raw:
            return None
        if "text/event-stream" in ctype:
            for ln in reversed([x[5:].strip() for x in raw.splitlines() if x.startswith("data:")]):
                try:
                    return json.loads(ln)
                except Exception:
                    pass
            return None
        return json.loads(raw)
    def rpc(self, m, p=None, notify=False):
        self.i += 1
        d = {"jsonrpc": "2.0", "method": m}
        if not notify:
            d["id"] = self.i
        if p is not None:
            d["params"] = p
        return self.post(d)

c = C()
c.rpc("initialize", {"protocolVersion": "2024-11-05", "capabilities": {}, "clientInfo": {"name": "schema", "version": "0"}})
c.rpc("notifications/initialized", {}, notify=True)
res = c.rpc("tools/list", {})
want = set(sys.argv[1:])
for t in res.get("result", {}).get("tools", []):
    if want and t["name"] not in want:
        continue
    props = (t.get("inputSchema") or {}).get("properties") or {}
    desc = (t.get("description") or "")[:120]
    print(t["name"], "|", ",".join(sorted(props)), "|", desc)
