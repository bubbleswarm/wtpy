#!/usr/bin/env python3
"""检查 ryzen profile 的认证方式：是否配置私钥、私钥是否存在、input 是否非空（只输出布尔/路径名）。绝不输出秘密值。"""
import os, yaml

def cfg_path():
    for cand in (os.path.expandvars(r"%APPDATA%\tabby\config.yaml"), os.path.expanduser("~/AppData/Roaming/tabby/config.yaml")):
        if os.path.exists(cand):
            return cand
    return None

p = cfg_path()
data = yaml.safe_load(open(p, encoding="utf-8")) or {}
for prof in data.get("profiles") or []:
    if not isinstance(prof, dict) or "ryzen" not in str(prof.get("name") or "").lower():
        continue
    opts = prof.get("options") or {}
    keys = opts.get("privateKeys") or []
    paths = []
    for k in keys:
        kp = str(k)
        paths.append("%s(exists=%s)" % (os.path.basename(kp), os.path.exists(os.path.expanduser(kp))))
    print("auth=key-based privateKeys=%s" % (",".join(paths) or "none"))
    inp = opts.get("input")
    print("input_field_nonempty=%s" % bool(inp))
    print("jump_host=%s" % bool(opts.get("jumpHost")))
    break
