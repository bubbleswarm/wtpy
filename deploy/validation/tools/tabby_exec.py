#!/usr/bin/env python3
"""通过 Tabby 内置 MCP（127.0.0.1:3001/mcp）执行 exec_command。

把要执行的 shell 内容放进**文件**再用 --command-file 传入，避免 shell 引号层层转义。

用法:
  tabby_exec.py --session <sessionId> --command-file tools/ryzen_env_probe.sh [--timeout 60000]
  tabby_exec.py --session <sessionId> --command "id -nG"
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

    def post(self, payload, expect_response=True):
        headers = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream"}
        if self.session_id:
            headers["Mcp-Session-Id"] = self.session_id
        req = urllib.request.Request(self.endpoint, data=json.dumps(payload).encode(), headers=headers, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=900) as resp:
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

    def rpc(self, method, params=None, notify=False):
        self._id += 1
        payload = {"jsonrpc": "2.0", "method": method}
        if not notify:
            payload["id"] = self._id
        if params is not None:
            payload["params"] = params
        return self.post(payload, expect_response=not notify)

    def initialize(self):
        res = self.rpc("initialize", {"protocolVersion": "2024-11-05", "capabilities": {},
                                      "clientInfo": {"name": "dsh-validation", "version": "0.1"}})
        self.rpc("notifications/initialized", {}, notify=True)
        return res


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--endpoint", default="http://127.0.0.1:3001/mcp")
    ap.add_argument("--session", required=True)
    ap.add_argument("--command")
    ap.add_argument("--command-file")
    ap.add_argument("--timeout", type=int, default=60000)
    args = ap.parse_args(argv)

    if args.command_file:
        with open(args.command_file, encoding="utf-8") as fh:
            command = fh.read()
    elif args.command:
        command = args.command
    else:
        raise SystemExit("need --command or --command-file")

    cli = Client(args.endpoint)
    cli.initialize()
    res = cli.rpc("tools/call", {"name": "exec_command", "arguments": {
        "sessionId": args.session, "command": command,
        "waitForOutput": True, "timeout": args.timeout}})
    if res.get("error"):
        print(json.dumps(res["error"], ensure_ascii=False))
        return 1
    content = (res.get("result") or {}).get("content") or []
    for item in content:
        if item.get("type") == "text":
            print(item.get("text", ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
