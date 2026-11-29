#!/usr/bin/env python3
"""monitor 认证链路探测：登录签发 token -> 用 token 访问 /mgr/qrygrp -> 篡改 token 被拒。

端点选择：`POST /mgr/qrygrp` 的入参只有 `token`（embed），无其它必填字段，最适合做纯认证探测；
`/bt/*` 只有在配置了回测环境时才注册，未配置时返回 404，不能作为认证探针。
"""
from __future__ import annotations

import argparse
import json
import sys
import urllib.error
import urllib.request

ENDPOINT = "/mgr/qrygrp"


def post(base, path, payload, timeout=10):
    req = urllib.request.Request(
        base.rstrip("/") + path,
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode("utf-8", "replace")
    except Exception as exc:
        return None, type(exc).__name__ + ": " + str(exc)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://monitor:8080")
    ap.add_argument("--user", default="valprobe")
    ap.add_argument("--passwd", default="valpass12345")
    ap.add_argument("--key", default="")
    args = ap.parse_args(argv)

    steps = []
    bodies = []

    def note(case, ok, detail):
        steps.append({"case": case, "ok": bool(ok), "detail": detail})

    code, body = post(args.base, ENDPOINT, {})
    bodies.append(body)
    try:
        obj = json.loads(body)
    except Exception:
        obj = {}
    note("endpoint_present", code != 404, "%s %s" % (code, body[:80]))
    note("unauthenticated_rejected", obj.get("result") == -999, "%s %s" % (code, body[:120]))

    code, body = post(args.base, "/mgr/login", {"loginid": args.user, "passwd": args.passwd})
    bodies.append(body)
    try:
        login = json.loads(body)
    except Exception:
        login = {}
    token = login.get("token") or ""
    note("login_ok", login.get("result") == 0, "%s result=%s" % (code, login.get("result")))
    note("token_issued", bool(token), "token_len=%d" % len(token))

    if token:
        code, body = post(args.base, ENDPOINT, {"token": token})
        bodies.append(body)
        try:
            authed = json.loads(body)
        except Exception:
            authed = {}
        note("token_accepted", code == 200 and authed.get("result") != -999,
             "result=%s" % authed.get("result"))
        tampered = token[:-2] + ("AA" if not token.endswith("AA") else "BB")
        code, body = post(args.base, ENDPOINT, {"token": tampered})
        bodies.append(body)
        try:
            bad = json.loads(body)
        except Exception:
            bad = {}
        note("tampered_token_rejected", bad.get("result") == -999, "result=%s" % bad.get("result"))
    else:
        note("token_accepted", False, "no token issued")

    code, body = post(args.base, "/mgr/login", {"loginid": args.user, "passwd": args.passwd + "x"})
    bodies.append(body)
    try:
        badlogin = json.loads(body)
    except Exception:
        badlogin = {}
    note("wrong_password_rejected", badlogin.get("result") == -1, "result=%s" % badlogin.get("result"))

    leaked = bool(args.key) and any(args.key in b for b in bodies)
    note("key_not_echoed", not leaked, "key_len=%d" % len(args.key))

    failed = [s["case"] for s in steps if not s["ok"]]
    print(json.dumps({"base": args.base, "user": args.user, "python": sys.version.split()[0],
                      "steps": steps, "failed": failed, "ok": not failed}, ensure_ascii=False, indent=1))
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())
