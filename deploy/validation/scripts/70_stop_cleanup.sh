#!/usr/bin/env bash
# VAL-13 停止与子进程清理。
source "$( dirname "${BASH_SOURCE[0]}" )/../lib/common.sh"
VAL_SUMMARY_TITLE="VAL-13 stop & cleanup"

val_require_docker VAL-13a || { val_summary || true; exit 1; }
cd "${VAL_SRC_DIR}"

val_compose ps >"${VAL_REPORT_DIR}/ps-before-stop.txt" 2>&1 || true

t0="$(date +%s)"
val_compose --profile trading stop -t 60 cta datakit >"${VAL_LOG_DIR}/stop-trading.log" 2>&1 \
  && val_step VAL-13b pass "stopped cta+datakit within $(($(date +%s)-t0))s" \
  || val_step VAL-13b fail "stop cta/datakit failed"

t0="$(date +%s)"
val_compose stop -t 30 monitor >"${VAL_LOG_DIR}/stop-monitor.log" 2>&1 \
  && val_step VAL-13c pass "stopped monitor within $(($(date +%s)-t0))s" \
  || val_step VAL-13c fail "stop monitor failed"

# 停止是异步的：轮询到"无运行容器"再判定，避免拿到达瞬态
running=99
for _i in $(seq 1 15); do
  running="$(val_compose ps --status running -q 2>/dev/null | wc -l)"
  [[ "${running}" -eq 0 ]] && break
  sleep 2
done
val_compose ps >"${VAL_REPORT_DIR}/ps-after-stop.txt" 2>&1 || true
[[ "${running}" -eq 0 ]] && val_step VAL-13d pass "no running container in project ${VAL_PROJECT} (polled)" \
                          || val_step VAL-13d fail "${running} container(s) still running"

# 退出码：0 或 143(SIGTERM)，且不能是 137(SIGKILL，说明 grace 内没退）
bad_exit="$(docker ps -a --filter "label=com.wtpy.validation.isolated" \
  --format '{{.Names}} {{.Status}}' | grep -E 'Exit 137' || true)"
[[ -z "${bad_exit}" ]] && val_step VAL-13e pass "no container was SIGKILLed (no Exit 137)" \
                        || val_step VAL-13e fail "containers killed hard: ${bad_exit}"

# 宿主机残留进程：只看**不在容器 cgroup 里**的进程（容器内同名进程不算宿主残留）
leftover=""
for _pid in $(pgrep -f 'run_monitor.py|run_datakit.py|run_cta.py|WtMonSvr' 2>/dev/null || true); do
  grep -qa 'docker' "/proc/${_pid}/cgroup" 2>/dev/null && continue
  leftover="${leftover}${_pid} $(tr '\0' ' ' <"/proc/${_pid}/cmdline" 2>/dev/null); "
done
if [[ -z "${leftover}" ]]; then
  val_step VAL-13f pass "no leftover wtpy processes outside containers"
else
  val_step VAL-13f fail "leftover host processes: ${leftover}"
fi

# 卷必须保留（不得因停止而丢数据）
vols="$(docker volume ls -q --filter "name=${VAL_PROJECT}_" | wc -l)"
[[ "${vols}" -ge 6 ]] && val_step VAL-13g pass "${vols} isolated volumes retained" \
                        || val_step VAL-13g fail "expected >=6 volumes, found ${vols}"

val_summary || true
