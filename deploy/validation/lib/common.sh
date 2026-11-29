#!/usr/bin/env bash
# deploy/validation/lib/common.sh — 共享日志/断言/隔离变量/compose 封装
# 所有脚本 source 本文件；保证不读生产 .env、project 名/端口/卷全部带本 run 的前缀。

set -euo pipefail

VAL_SCRIPT_DIR="$( cd "$( dirname "${BASH_SOURCE[0]}" )" && pwd )"
VAL_DEPLOY_DIR="$( cd "${VAL_SCRIPT_DIR}/.." && pwd )"
REPO_ROOT="$( cd "${VAL_DEPLOY_DIR}/../.." && pwd )"
export VAL_DEPLOY_DIR REPO_ROOT

# --- 载入中心变量，不覆盖已导出的环境变量 ---
if [[ -f "${VAL_DEPLOY_DIR}/validation.env" ]]; then
  while IFS="=" read -r _k _v || [[ -n "${_k:-}" ]]; do
    [[ -z "${_k:-}" || "${_k}" == \#* ]] && continue
    _k="${_k//[[:space:]]/}"
    [[ -z "${_k}" ]] && continue
    if [[ -z "${!_k:-}" ]]; then export "${_k}=${_v}"; fi
  done < "${VAL_DEPLOY_DIR}/validation.env"
fi

# --- 隔离身份（RUN 用小写 UTC 时间戳，满足 compose project 命名约束）---
VAL_RUN_ID="${VAL_RUN_ID:-$(date -u +%Y%m%dt%H%M%Sz)}"
VAL_REMOTE_ROOT="${VAL_REMOTE_ROOT:-$HOME/wt-validation}"
VAL_PROJECT="${VAL_PROJECT:-${VAL_PROJECT_PREFIX:-wtpy-val}-${VAL_RUN_ID}}"
VAL_SRC_DIR="${VAL_SRC_DIR:-${VAL_REMOTE_ROOT}/src-${VAL_RUN_ID}}"
VAL_RUN_DIR="${VAL_RUN_DIR:-${VAL_REMOTE_ROOT}/run-${VAL_RUN_ID}}"
VAL_REPORT_DIR="${VAL_REPORT_DIR:-${VAL_RUN_DIR}/report}"
VAL_LOG_DIR="${VAL_LOG_DIR:-${VAL_RUN_DIR}/logs}"
VAL_BACKUP_DIR="${VAL_BACKUP_DIR:-${VAL_RUN_DIR}/backups}"
VAL_LOCK_DIR="${VAL_LOCK_DIR:-${VAL_RUN_DIR}/locks}"

VAL_IMAGE="${VAL_IMAGE:-wtpy:${WTPY_VERSION:-0.9.9.3}-py314-val-${VAL_RUN_ID}}"
VAL_ROLLBACK_TAG="wtpy:prod-snapshot-${VAL_RUN_ID}"
VAL_MONITOR_PORT="${VAL_MONITOR_PORT:-18099}"
VAL_MONITOR_URL="http://127.0.0.1:${VAL_MONITOR_PORT}"

# compose 需要的动态插值必须进进程环境（优先于 --env-file）
export WTPY_IMAGE="${VAL_IMAGE}"
export WTPY_MONITOR_HOST_PORT="${VAL_MONITOR_PORT}"
export VAL_RUN_ID VAL_PROJECT VAL_MONITOR_PORT

# 允许在不能创建远程目录的机器上跑纯本地步骤（如 Windows 侧打包）：失败只告警，不中断
for _val_dir in "${VAL_REPORT_DIR}" "${VAL_LOG_DIR}" "${VAL_BACKUP_DIR}" "${VAL_LOCK_DIR}"; do
  mkdir -p "${_val_dir}" 2>/dev/null || printf "[WARN] cannot create %s (local-only step?)\n" "${_val_dir}" >&2
done
unset _val_dir

# --- 颜色/日志 ---
if [[ -t 1 ]]; then C_OK=$"\033[32m"; C_BAD=$"\033[31m"; C_WARN=$"\033[33m"; C_OFF=$"\033[0m"; else C_OK=; C_BAD=; C_WARN=; C_OFF=; fi

fail_count=0
block_count=0
pass_count=0

val_log()  { printf "%s %s\n" "$(date -u +%H:%M:%S)" "$*"; }
val_ok()   { printf "%s[PASS]%s %s\n" "${C_OK}" "${C_OFF}" "$*"; }
val_bad()  { printf "%s[FAIL]%s %s\n" "${C_BAD}" "${C_OFF}" "$*" >&2; fail_count=$((fail_count+1)); }
val_warn() { printf "%s[WARN]%s %s\n" "${C_WARN}" "${C_OFF}" "$*"; }
val_block(){ printf "%s[BLOCKED]%s %s\n" "${C_WARN}" "${C_OFF}" "$*"; block_count=$((block_count+1)); }

val_step() {   # val_step <case-id> <status> <detail>
  local id="$1" status="$2" detail="${3:-}" escaped="" rc=1 py=""
  # detail 进 jsonl 前必须转义：引号/反斜杠/换行都会破坏 JSON
  for py in python3 python; do
    command -v "${py}" >/dev/null 2>&1 || continue
    if escaped="$(printf "%s" "${detail}" | "${py}" -c "import json,sys;sys.stdout.write(json.dumps(sys.stdin.read())[1:-1])" 2>/dev/null)"; then rc=0; break; fi
  done
  [[ ${rc} -eq 0 ]] || escaped="${detail}"
  printf '{"ts":"%s","run":"%s","case":"%s","status":"%s","detail":"%s"}\n' \
    "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "${VAL_RUN_ID}" "${id}" "${status}" "${escaped}" \
    >> "${VAL_REPORT_DIR}/steps.jsonl"
  case "${status}" in
    pass)    pass_count=$((pass_count+1));  val_ok  "${id} ${detail}";;
    blocked) val_block "${id} ${detail}";;
    *)       val_bad   "${id} ${detail}";;
  esac
}

val_summary() {
  printf "\n=== %s ===\n" "${VAL_SUMMARY_TITLE:-summary}"
  printf "run=%s project=%s image=%s\n" "${VAL_RUN_ID}" "${VAL_PROJECT}" "${VAL_IMAGE}"
  printf "reports=%s\n" "${VAL_REPORT_DIR}"
  printf "PASS=%d FAIL=%d BLOCKED=%d\n" "${pass_count}" "${fail_count}" "${block_count}"
  [[ ${fail_count} -eq 0 ]] || return 1
}

val_die() { val_bad "$*"; val_summary || true; exit 1; }

val_require_cmd() {
  command -v "$1" >/dev/null 2>&1 || { val_step "$2" blocked "missing command: $1"; return 1; }
}

val_require_docker() {   # 返回 0 表示 daemon 可用；否则记 blocked 并返回 1
  local id="${1:-VAL-PRE}"
  if docker info >/dev/null 2>&1; then return 0; fi
  local msg
  msg="$(docker info 2>&1 | head -1)"
  if grep -q "permission denied" <<<"${msg}"; then
    val_step "${id}" blocked "docker daemon permission denied (user not in docker group; no sudo per policy)"
  else
    val_step "${id}" blocked "docker daemon unreachable: ${msg}"
  fi
  return 1
}

val_compose() {   # 所有 compose 操作唯一入口：--env-file + -p + 双 -f
  ( cd "${REPO_ROOT}" && docker compose \
      --env-file "${VAL_DEPLOY_DIR}/validation.env" \
      --project-directory "${REPO_ROOT}" \
      -p "${VAL_PROJECT}" \
      -f "${REPO_ROOT}/compose.yaml" \
      -f "${VAL_DEPLOY_DIR}/mock/compose.val.yaml" \
      "$@" )
}

# --- HTTP 状态码助手：curl 在异常退出时可能已写出部分数字（如 200000），这里统一规整为 3 位 ---
val_http_code() {   # val_http_code <url> [timeout]
  local url="$1" tmo="${2:-10}" raw
  raw="$(curl -s -o /dev/null -w "%{http_code}" --max-time "${tmo}" "${url}" 2>/dev/null || true)"
  raw="$(printf "%s" "${raw:-}" | tr -dc "0-9")"
  if [[ -z "${raw}" ]]; then printf "000"; else printf "%s" "${raw:0:3}"; fi
}

val_port_free() {   # 宿主端口是否空闲（18099 等）
  ! ss -ltnH "sport = :$1" 2>/dev/null | grep -q .
}

val_log_dump() {   # val_log_dump <name> <file> -> 打印复制后的日志路径
  mkdir -p "${VAL_LOG_DIR}"
  local out="${VAL_LOG_DIR}/$1.log"
  cp "$2" "${out}" 2>/dev/null || true
  printf "%s\n" "${out}"
}