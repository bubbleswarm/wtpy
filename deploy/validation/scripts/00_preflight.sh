#!/usr/bin/env bash
# VAL-01 只读环境与隔离前置核查。不需要 docker 权限，可反复执行。
source "$( dirname "${BASH_SOURCE[0]}" )/../lib/common.sh"
VAL_SUMMARY_TITLE="VAL-01 preflight"

REPORT="${VAL_REPORT_DIR}/env-report.json"
TMP="$(mktemp)"
trap 'rm -f "${TMP}"' EXIT

val_log "run=${VAL_RUN_ID} host=$(hostname)"
val_log "isolated source dir: ${VAL_SRC_DIR}"

# --- 1. 基本环境事实 ---
{
  echo "{"
  printf '  "run": "%s",\n' "${VAL_RUN_ID}"
  printf '  "host": "%s",\n' "$(hostname)"
  printf '  "kernel": "%s",\n' "$(uname -sr)"
  printf '  "os": "%s",\n' "$(. /etc/os-release; echo "${PRETTY_NAME}")"
  printf '  "user": "%s",\n' "$(id -un)"
  printf '  "groups": "%s",\n' "$(id -nG)"
  printf '  "nproc": %s,\n' "$(nproc)"
  printf '  "mem_available_kb": %s,\n' "$(awk '/MemAvailable/{print $2}' /proc/meminfo)"
  printf '  "disk_avail": "%s",\n' "$(df -hP "${HOME}" | awk 'NR==2{print $4}')"
  printf '  "python3": "%s",\n' "$(python3 -VV 2>&1 | head -1)"
  printf '  "python314": "%s",\n' "$(command -v python3.14 || echo absent)"
  printf '  "gcc": "%s",\n' "$(command -v gcc || echo absent)"
  printf '  "micromamba": "%s",\n' "$(command -v micromamba || echo "${HOME}/wt-linux-verify/bin/micromamba")"
  printf '  "compose": "%s",\n' "$(docker compose version 2>&1 | head -1)"
  echo '  "checks": {}'
  echo "}"
} >"${TMP}"
python3 -c "import json,sys; json.load(open(sys.argv[1]))" "${TMP}" \
  && cp "${TMP}" "${REPORT}" && val_step VAL-01a pass "env report written: ${REPORT}" \
  || val_step VAL-01a fail "env report is not valid JSON"

val_step VAL-01b pass "python3=$(python3 -V 2>&1) python3.14=$(command -v python3.14 || echo absent)"

# --- 2. docker 可达性（只判定，不提权）---
if docker info >/dev/null 2>&1; then
  val_step VAL-01c pass "docker daemon reachable: $(docker version --format '{{.Server.Version}}' 2>&1)"
  docker compose ls >"${VAL_REPORT_DIR}/compose-projects.txt" 2>&1 || true
  docker ps -a --format '{{.Names}}\t{{.Image}}\t{{.Status}}' >"${VAL_REPORT_DIR}/containers.txt" 2>&1 || true
  docker image ls --format '{{.Repository}}:{{.Tag}} {{.ID}}' >"${VAL_REPORT_DIR}/images.txt" 2>&1 || true
else
  msg="$(docker info 2>&1 | head -1)"
  if grep -q 'permission denied' <<<"${msg}"; then
    val_step VAL-01c blocked "docker.sock permission denied; user groups=$(id -nG) (no sudo escalation per policy)"
  else
    val_step VAL-01c blocked "docker daemon unreachable: ${msg}"
  fi
fi

# --- 3. 端口隔离（18099 必须空闲；8099 为生产占用，仅记录）---
for p in "${VAL_MONITOR_PORT:-18099}" "${VAL_MONITOR_ALT_PORT:-18098}"; do
  if val_port_free "${p}"; then val_step "VAL-01d-${p}" pass "port ${p} free"
  else val_step "VAL-01d-${p}" fail "port ${p} already in use"; fi
done
ss -ltnH 2>/dev/null | awk '{print $4}' | grep -q ':8099$' \
  && val_step VAL-01e pass "production port 8099 in use (will not be touched)" \
  || val_step VAL-01e pass "port 8099 currently idle"

# --- 4. 目录隔离 ---
if [[ -e "${VAL_SRC_DIR}" ]]; then val_step VAL-01f fail "target dir already exists: ${VAL_SRC_DIR}"
else val_step VAL-01f pass "isolated source dir absent: ${VAL_SRC_DIR}"; fi
if [[ -e "${HOME}/wt-linux-verify" ]]; then val_step VAL-01g pass "existing C++ build dir ~/wt-linux-verify detected (not reused)"; fi

# --- 5. 外网（仅记录，用于判断 py3.14 安装可行性）---
if command -v curl >/dev/null 2>&1; then
  code="$(val_http_code https://pypi.org/simple/ 10)"
  [[ "${code}" == "200" ]] && val_step VAL-01h pass "pypi reachable (200)" \
                            || val_step VAL-01h fail "pypi not reachable (code=${code})"
  code="$(val_http_code https://conda.anaconda.org/conda-forge/noarch/repodata.json 10)"
  val_log "conda-forge repodata http=${code}"
fi

# --- 5.5 基础镜像 digest + CPython 版本核对（无需 daemon：走 daemon.json 的 proxy/mirror）---
BASE_FULL="${WTPY_BASE_IMAGE:-python:3.14-slim-bookworm}"
BASE_DIGEST="${BASE_FULL##*@}"
BASE_REF="${BASE_FULL%%@*}"
set +e
python3 "${VAL_DEPLOY_DIR}/tools/registry_digest.py" \
  --ref "${BASE_REF}" --digest "${BASE_DIGEST}" \
  --expect-version "${WTPY_BASE_PY_VERSION:-3.14.10}" --json \
  >"${VAL_REPORT_DIR}/base-image-digest.json" 2>"${VAL_LOG_DIR}/base-image-digest.err"
rc=$?
set -e
case "${rc}" in
  0) val_step VAL-01i pass "base image digest+version verified: $(head -c 300 "${VAL_REPORT_DIR}/base-image-digest.json")";;
  2) val_step VAL-01i blocked "registry unreachable; ${BASE_REF}@${BASE_DIGEST} cannot be re-resolved without daemon";;
  *) val_step VAL-01i fail "base image digest/version mismatch: $(head -c 300 "${VAL_REPORT_DIR}/base-image-digest.json")";;
esac

# --- 6. 结论 ---
if [[ ${fail_count} -gt 0 ]]; then val_summary || true; exit 1; fi
val_summary || true
exit 0