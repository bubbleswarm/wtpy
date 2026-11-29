#!/usr/bin/env bash
# 全流程 fail-fast。args: --skip-build 跳过 20/30；--with-native 追加 40。
# 10_package_source.sh 在 Windows 侧执行（本地打包 + sftp 上传），不在本序列内。
source "$( dirname "${BASH_SOURCE[0]}" )/../lib/common.sh"

SKIP_BUILD=0
WITH_NATIVE=0
for a in "$@"; do
  case "${a}" in
    --skip-build) SKIP_BUILD=1;;
    --with-native) WITH_NATIVE=1;;
    *) echo "unknown arg: $a" >&2; exit 2;;
  esac
done

steps=()
command -v python3 >/dev/null 2>&1 || true
steps+=(00_preflight.sh 15_remote_prepare.sh)
[[ ${SKIP_BUILD} -eq 0 ]] && steps+=(20_build.sh 30_image_verify.sh)
[[ ${WITH_NATIVE} -eq 1 ]] && steps+=(40_native_py314.sh)
steps+=(50_monitor_accept.sh 55_monitor_auth.sh 60_trading_sim.sh 65_volume_permissions.sh 70_stop_cleanup.sh 80_backup_restore.sh 90_rollback.sh)

overall=0
for s in "${steps[@]}"; do
  printf '\n===== %s =====\n' "${s}"
  if ! bash "${VAL_DEPLOY_DIR}/scripts/${s}"; then
    printf '\n[STOP] %s returned non-zero\n' "${s}"
    overall=1
    break
  fi
done

printf '\n===== run_all summary =====\n'
printf 'run=%s project=%s image=%s\n' "${VAL_RUN_ID}" "${VAL_PROJECT}" "${VAL_IMAGE}"
printf 'reports: %s\n' "${VAL_REPORT_DIR}"
if [[ -f "${VAL_REPORT_DIR}/steps.jsonl" ]]; then
  python3 - "${VAL_REPORT_DIR}/steps.jsonl" <<'PY'
import collections, json, sys
counts = collections.Counter()
for line in open(sys.argv[1], encoding="utf-8"):
    line = line.strip()
    if not line:
        continue
    try:
        counts[json.loads(line)["status"]] += 1
    except Exception:
        pass
print("steps:", dict(counts))
sys.exit(1 if counts.get("fail") else 0)
PY
fi
# 以 steps.jsonl 为准给出真实退出码：任一 case 为 fail 即非零（blocked 不算失败）
if [[ -f "${VAL_REPORT_DIR}/steps.jsonl" ]]; then
  if ! python3 - "${VAL_REPORT_DIR}/steps.jsonl" <<'PY'
import collections, json, sys
rows = [json.loads(l) for l in open(sys.argv[1], encoding="utf-8") if l.strip()]
latest = {}
for r in rows:
    latest[r["case"]] = r
c = collections.Counter(r["status"] for r in latest.values())
print("latest-per-case:", dict(c))
sys.exit(1 if c.get("fail") else 0)
PY
  then
    overall=1
  fi
fi
exit ${overall}