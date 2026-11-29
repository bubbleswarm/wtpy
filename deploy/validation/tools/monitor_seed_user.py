#!/usr/bin/env python3
"""在 monitor 的 data.db 里写入一个验收专用用户（仅测试卷，不碰生产）。

密码按 WtMonSvr 的校验方式存储: md5(loginid + passwd)。
用法: monitor_seed_user.py --db /state/data.db --login valprobe --passwd valpass12345 --role superman
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sqlite3
import sys

DDL = """CREATE TABLE IF NOT EXISTS [users] (
    [id] INTEGER PRIMARY KEY AUTOINCREMENT,
    [loginid] VARCHAR(30) NOT NULL,
    [name] VARCHAR(30) NOT NULL,
    [role] VARCHAR(30) NOT NULL,
    [passwd] VARCHAR(30) NOT NULL,
    [iplist] VARCHAR(200),
    [products] VARCHAR(200),
    [remark] VARCHAR(200),
    [createby] VARCHAR(30),
    [createtime] VARCHAR(30),
    [modifyby] VARCHAR(30),
    [modifytime] VARCHAR(30));"""


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", required=True)
    ap.add_argument("--login", default="valprobe")
    ap.add_argument("--passwd", default="valpass12345")
    ap.add_argument("--role", default="superman")
    ap.add_argument("--products", default="")
    args = ap.parse_args(argv)

    out = {"db": args.db, "login": args.login, "role": args.role}
    out["db_exists"] = os.path.exists(args.db)
    encpwd = hashlib.md5((args.login + args.passwd).encode("utf-8")).hexdigest()
    conn = sqlite3.connect(args.db)
    try:
        cur = conn.cursor()
        cur.execute(DDL)
        cur.execute("DELETE FROM users WHERE loginid=?", (args.login,))
        cur.execute(
            "INSERT INTO users(loginid,name,role,passwd,iplist,products,remark,createby,createtime,modifyby,modifytime)"
            " VALUES(?,?,?,?,?,?,?,?,datetime('now','localtime'),?,datetime('now','localtime'))",
            (args.login, "validation user", args.role, encpwd, "", args.products,
             "created by deploy/validation (test-only)", "deploy/validation", "deploy/validation"),
        )
        conn.commit()
        cur.execute("SELECT loginid, role FROM users WHERE loginid=?", (args.login,))
        out["row"] = cur.fetchone()
    finally:
        conn.close()
    out["ok"] = bool(out.get("row"))
    print(json.dumps(out, ensure_ascii=False))
    return 0 if out["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
