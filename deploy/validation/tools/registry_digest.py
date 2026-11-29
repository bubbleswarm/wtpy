#!/usr/bin/env python3
"""在不依赖 docker daemon 的前提下核对基础镜像 digest 与 CPython 版本。

背景: ryzen 上 ubuntu 不在 docker 组（socket permission denied，且不得提权），
      但 /etc/docker/daemon.json 配了 registry-mirrors 与 http(s) proxy(127.0.0.1:10810)，
      因此可用同一代理直接查 registry API，证明 <ref>@<digest> 在生产机确实指向 3.14.10。

用法: registry_digest.py --ref python:3.14-slim-bookworm --digest sha256:e60ad... --expect-version 3.14.10 [--json]
退出码: 0 通过 / 1 不一致 / 2 registry 不可达（记 blocked，不是失败证据）。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import urllib.request

MANIFEST_ACCEPT = ",".join([
    "application/vnd.oci.image.index.v1+json",
    "application/vnd.docker.distribution.manifest.list.v2+json",
    "application/vnd.oci.image.manifest.v1+json",
    "application/vnd.docker.distribution.manifest.v2+json",
])


def _proxy_from_daemon_json(path="/etc/docker/daemon.json"):
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
        return (data.get("proxies") or {}).get("https-proxy")
    except Exception:
        return None


def resolve_proxy(explicit):
    if explicit and explicit != "auto":
        return explicit
    for key in ("https_proxy", "HTTPS_PROXY", "http_proxy", "HTTP_PROXY"):
        if os.environ.get(key):
            return os.environ[key]
    return _proxy_from_daemon_json()


def opener(proxy):
    if proxy:
        return urllib.request.build_opener(urllib.request.ProxyHandler({"http": proxy, "https": proxy}))
    return urllib.request.build_opener()


def fetch(op, url, headers, timeout=30):
    req = urllib.request.Request(url, headers=headers)
    with op.open(req, timeout=timeout) as resp:
        return resp.read(), dict(resp.headers)


def split_ref(ref):
    name, _, tag = ref.partition(":")
    if not tag:
        tag = "latest"
    if "/" not in name:
        name = "library/" + name
    return name, tag


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--ref", default="python:3.14-slim-bookworm")
    ap.add_argument("--digest", required=True)
    ap.add_argument("--expect-version", default=None)
    ap.add_argument("--proxy", default="auto")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)

    repo, tag = split_ref(args.ref)
    proxy = resolve_proxy(args.proxy)
    op = opener(proxy)
    out = {"ref": args.ref, "expected_digest": args.digest, "proxy": proxy, "repo": repo, "tag": tag}

    try:
        raw, _ = fetch(op, "https://auth.docker.io/token?service=registry.docker.io"
                           "&scope=repository:" + repo + ":pull", {"Accept": "application/json"})
        token = json.loads(raw)["token"]
        auth = {"Authorization": "Bearer " + token, "Accept": MANIFEST_ACCEPT}
        raw, headers = fetch(op, "https://registry-1.docker.io/v2/" + repo + "/manifests/" + tag, auth)
    except Exception as exc:
        out.update({"status": "unreachable", "error": type(exc).__name__ + ": " + str(exc)})
        print(json.dumps(out, ensure_ascii=False, indent=None if args.json else 2))
        return 2

    body_digest = "sha256:" + hashlib.sha256(raw).hexdigest()
    header_digest = headers.get("Docker-Content-Digest") or headers.get("docker-content-digest")
    idx = json.loads(raw)
    out.update({
        "media_type": idx.get("mediaType"),
        "computed_digest": body_digest,
        "header_digest": header_digest,
        "index_created": (idx.get("annotations") or {}).get("org.opencontainers.image.created"),
    })
    matched = body_digest == args.digest and header_digest in (None, args.digest)
    out["digest_matches"] = matched

    amd64 = None
    for m in idx.get("manifests") or []:
        plat = m.get("platform") or {}
        if plat.get("architecture") == "amd64" and plat.get("os") == "linux":
            amd64 = m
            break
    if amd64:
        ann = amd64.get("annotations") or {}
        out["amd64_digest"] = amd64.get("digest")
        out["amd64_version"] = ann.get("org.opencontainers.image.version")
        out["amd64_created"] = ann.get("org.opencontainers.image.created")
        out["amd64_base"] = ann.get("org.opencontainers.image.base.name")
        try:
            child_raw, _ = fetch(op, "https://registry-1.docker.io/v2/" + repo
                                  + "/manifests/" + amd64["digest"], auth)
            cfg_digest = json.loads(child_raw)["config"]["digest"]
            cfg_raw, _ = fetch(op, "https://registry-1.docker.io/v2/" + repo + "/blobs/" + cfg_digest, auth)
            cfg = json.loads(cfg_raw)
            env = (cfg.get("config") or {}).get("Env") or []
            out["python_env"] = [e for e in env if e.startswith("PYTHON_VERSION=")]
            out["config_digest"] = cfg_digest
            out["config_created"] = cfg.get("created")
        except Exception as exc:
            out["config_error"] = type(exc).__name__ + ": " + str(exc)

    version = None
    for entry in out.get("python_env") or []:
        version = entry.split("=", 1)[1]
        break
    if version is None:
        version = (out.get("amd64_version") or "").split("-")[0] or None
    out["detected_version"] = version

    ok = matched
    if args.expect_version:
        ok = ok and bool(version) and (version == args.expect_version or version.startswith(args.expect_version))
        out["version_matches"] = ok
    out["status"] = "ok" if ok else "mismatch"
    print(json.dumps(out, ensure_ascii=False, indent=None if args.json else 2))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
