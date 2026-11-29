#!/usr/bin/env bash
# VAL-15 旧镜像回滚演练：切回基线镜像 -> 复验 /hasbt -> 再切回新镜像。
source "$( dirname "${BASH_SOURCE[0]}" )/../lib/common.sh"
VAL_SUMMARY_TITLE="VAL-15 image rollback"

val_require_docker VAL-15a || { val_summary || true; exit 1; }
cd "${VAL_SRC_DIR}"

NEW_IMAGE="${VAL_IMAGE}"
BASE_IMAGE=""
if docker image inspect "${VAL_ROLLBACK_TAG}" >/dev/null 2>&1; then
  BASE_IMAGE="${VAL_ROLLBACK_TAG}"
  val_step VAL-15b pass "baseline image: ${BASE_IMAGE} (snapshot of pre-deploy image)"
elif [[ -n "${VAL_IMAGE_BASE:-}" ]] && docker image inspect "${VAL_IMAGE_BASE}" >/dev/null 2>&1; then
  BASE_IMAGE="${VAL_IMAGE_BASE}"
  val_step VAL-15b pass "baseline image: ${BASE_IMAGE}"
else
  val_step VAL-15b blocked "no baseline image available; rollback drill skipped (recorded, not a failure)"
  val_summary || true; exit 0
fi

wait_hasbt() {
  local i code
  for i in $(seq 1 30); do
    code="$(val_http_code "${VAL_MONITOR_URL}/hasbt" 3)"
    [[ "${code}" == "200" ]] && return 0
    sleep 3
  done
  return 1
}

# 70 阶段会把服务停掉；回滚演练前先用新镜像把 monitor 拉起来，否则健康判定无意义
val_compose up -d monitor >"${VAL_LOG_DIR}/rollback-precheck-up.log" 2>&1 || true

# 当前（新）镜像健康
wait_hasbt && val_step VAL-15c pass "new image healthy before rollback" \
            || val_step VAL-15c fail "new image not healthy; rollback is mandatory"

OLD_ID="$(docker image inspect --format '{{.Id}}' "${BASE_IMAGE}")"
NEW_ID="$(docker image inspect --format '{{.Id}}' "${NEW_IMAGE}" 2>/dev/null || echo none)"
printf 'baseline=%s %s\nnew=%s %s\n' "${BASE_IMAGE}" "${OLD_ID}" "${NEW_IMAGE}" "${NEW_ID}" \
  >"${VAL_REPORT_DIR}/rollback.txt"

# 切回基线
export WTPY_IMAGE="${BASE_IMAGE}"
val_compose up -d --force-recreate monitor >"${VAL_LOG_DIR}/rollback-up.log" 2>&1 \
  && val_step VAL-15d pass "compose switched monitor to ${BASE_IMAGE}" \
  || val_step VAL-15d fail "rollback up failed"

if wait_hasbt; then
  runid="$(docker inspect --format '{{.Image}}' "$(val_compose ps -q monitor)" 2>/dev/null || echo none)"
  [[ "${runid}" == "${OLD_ID}" ]] && val_step VAL-15e pass "rollback verified: running image == baseline digest" \
                                   || val_step VAL-15e fail "rollback mismatch: running=${runid} baseline=${OLD_ID}"
else
  val_step VAL-15e fail "rolled-back image failed /hasbt"
fi

# 切回新镜像
export WTPY_IMAGE="${NEW_IMAGE}"
val_compose up -d --force-recreate monitor >"${VAL_LOG_DIR}/rollforward-up.log" 2>&1 \
  && val_step VAL-15f pass "restored forward to ${NEW_IMAGE}" \
  || val_step VAL-15f fail "roll-forward failed"
wait_hasbt && val_step VAL-15g pass "new image healthy again" || val_step VAL-15g fail "new image unhealthy after roll-forward"

val_summary || true
