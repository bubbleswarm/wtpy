#!/usr/bin/env python3
"""检查 Tabby 配置里 ryzen profile 是否保存了密码——只输出布尔/字段名，绝不输出值。"""
import os, sys, yaml

CFG = os.path.expandvars(r"%APPDATA%\tabby\config.yaml")
if not os.path.exists(CFG):
    CFG = os.path.expanduser("~/AppData/Roaming/tabby/config.yaml")

def main():
    if not os.path.exists(CFG):
        print("config: missing")
        return 1
    with open(CFG, encoding="utf-8") as fh:
        data = yaml.safe_load(fh) or {}
    profiles = data.get("profiles") or []
    print("profiles_count=%d" % len(profiles))
    for p in profiles:
        if not isinstance(p, dict):
            continue
        name = str(p.get("name") or "")
        if "ryzen" not in name.lower():
            continue
        opts = p.get("options") or {}
        keys = sorted(opts.keys())
        has_pw = any(k for k in opts if "password" in k.lower() or "passphrase" in k.lower())
        print("profile=%s type=%s option_keys=%s password_field_present=%s password_empty=%s" % (
            name, p.get("type"), ",".join(keys), bool(has_pw),
            bool(has_pw) and not any(str(opts.get(k) or "") for k in opts if "password" in k.lower())))
    return 0

if __name__ == "__main__":
    sys.exit(main())
