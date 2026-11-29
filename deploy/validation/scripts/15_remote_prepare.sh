#!/usr/bin/env bash
# VAL-03 远程隔离目录准备 + 离线 compose 配置断言（不需要 docker daemon）。
# 前置：源码已解包到 $VAL_SRC_DIR（见脚本尾部提示）。
source "$( dirname "${BASH_SOURCE[0]}" )/../lib/common.sh"
VAL_SUMMARY_TITLE="VAL-03 remote prepare"

mkdir -p "${VAL_REMOTE_ROOT}" "${VAL_RUN_DIR}" "${VAL_REPORT_DIR}" "${VAL_LOG_DIR}" "${VAL_BACKUP_DIR}"
val_step VAL-03a pass "isolated dirs ready: ${VAL_REMOTE_ROOT}/{src,run}-${VAL_RUN_ID}"

if [[ ! -d "${VAL_SRC_DIR}" ]]; then
  val_step VAL-03b blocked "source dir missing: ${VAL_SRC_DIR} (upload+extract the bundle first)"
  val_summary || true
  cat <<EOF

下一步（在 ryzen 上）：
  mkdir -p ${VAL_SRC_DIR}
  tar -xzf <uploaded bundle> -C ${VAL_SRC_DIR}
  cd ${VAL_SRC_DIR} && bash deploy/validation/scripts/15_remote_prepare.sh
EOF
  exit 0
fi
val_step VAL-03b pass "source dir present: ${VAL_SRC_DIR}"

# --- 离线渲染 compose 配置并断言隔离性（docker compose config 不联系 daemon）---
cd "${VAL_SRC_DIR}"
CFG="${VAL_REPORT_DIR}/compose.config.json"
# 注意：不带 --profile 时 compose 会把 datakit/cta/val-sim 整段裁掉（连同它们的卷），
# 于是断言会"看起来通过"却漏掉三个服务——必须显式带上 profile。
if ! val_compose --profile trading --profile validation config --format json >"${CFG}" 2>"${VAL_LOG_DIR}/compose-config.err"; then
  val_step VAL-03c fail "compose config failed: $(head -1 "${VAL_LOG_DIR}/compose-config.err")"
  val_summary || true; exit 1
fi
val_step VAL-03c pass "compose config rendered: ${CFG}"

python3 - "${CFG}" "${VAL_PROJECT}" "${VAL_MONITOR_PORT}" "${VAL_IMAGE}" <<'PY'
import json, sys
cfg_path, project, port, image = sys.argv[1:5]
cfg = json.load(open(cfg_path))
problems = []
name = cfg.get("name") or ""
if name != project:
    problems.append("project name %r != %r" % (name, project))
svcs = cfg.get("services") or {}
expected_services = {"monitor", "datakit", "cta", "val-sim"}
missing = expected_services - set(svcs)
if missing:
    problems.append("services missing (profiles not enabled?): %s" % sorted(missing))
mon = svcs.get("monitor") or {}
ports = mon.get("ports") or []
published = [str(p.get("published")) for p in ports]
if str(port) not in published:
    problems.append("monitor does not publish expected port %s (got %s)" % (port, published))
if "8099" in published:
    problems.append("monitor still publishes production port 8099")
for p in ports:
    if str(p.get("host_ip")) not in ("127.0.0.1",):
        problems.append("monitor port host_ip=%r (expected loopback only)" % (p.get("host_ip"),))
if not (mon.get("healthcheck") or {}).get("test"):
    problems.append("monitor healthcheck missing")
else:
    hc = json.dumps(mon["healthcheck"]["test"])
    if "/hasbt" not in hc:
        problems.append("monitor healthcheck does not probe /hasbt")
img = str(mon.get("image") or "")
if image and img != image:
    problems.append("monitor image %r != %r" % (img, image))
for role in ("datakit", "cta", "val-sim"):
    svc = svcs.get(role)
    if not svc:
        continue
    if svc.get("network_mode") != "none":
        problems.append("%s network_mode=%r (expected none: no route to any counter)" % (role, svc.get("network_mode")))
    if svc.get("ports"):
        problems.append("%s publishes ports %r (must publish none)" % (role, svc.get("ports")))
    labels = svc.get("labels") or {}
    if str(labels.get("com.wtpy.validation.isolated")).lower() != "true":
        problems.append("%s missing label com.wtpy.validation.isolated=true" % role)
    nro = str(labels.get("com.wtpy.validation.no-real-order") or "")
    if not nro:
        problems.append("%s missing label com.wtpy.validation.no-real-order" % role)
    elif role in ("datakit", "cta") and "network-none" not in nro:
        problems.append("%s no-real-order label=%r (expected network-none)" % (role, nro))
    elif role == "val-sim" and "mocker" not in nro:
        problems.append("val-sim no-real-order label=%r (expected mocker-*)" % nro)
vols = sorted((cfg.get("volumes") or {}).keys())
need_vols = {"monitor-data", "monitor-deploy", "datakit-data", "cta-data", "runtime-data", "market-data", "bt-sim-data"}
lack = need_vols - set(vols)
if lack:
    problems.append("volumes missing: %s (got %s)" % (sorted(lack), vols))
nets = sorted((cfg.get("networks") or {}).keys())
if nets != ["default"]:
    problems.append("unexpected networks: %s" % nets)
print(json.dumps({"project": name, "published_ports": published, "volumes": vols, "networks": nets,
                  "network_modes": {r: (svcs.get(r, {}).get("network_mode")) for r in ("datakit", "cta", "val-sim")},
                  "problems": problems}, indent=2, ensure_ascii=False))
sys.exit(1 if problems else 0)
PY
if [[ $? -eq 0 ]]; then val_step VAL-03d pass "isolation assertions on rendered config passed"
else val_step VAL-03d fail "isolation assertions failed (see ${CFG})"; fi

val_summary || true