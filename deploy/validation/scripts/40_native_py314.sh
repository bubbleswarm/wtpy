#!/usr/bin/env bash
# VAL-04 宿主普通 CPython 3.14 腿（不依赖 docker、不需要 sudo）。
# 用宿主已有 micromamba 在隔离前缀安装 3.14，再按镜像同样的 constraints 安装并自检。
# 若宿主禁网 -> 记 blocked（不是 fail）。
source "$( dirname "${BASH_SOURCE[0]}" )/../lib/common.sh"
VAL_SUMMARY_TITLE="VAL-04 host CPython 3.14"

MAMBA="${MAMBA:-${HOME}/wt-linux-verify/bin/micromamba}"
PFX="${VAL_REMOTE_ROOT}/py314"          # 固定前缀：重复 run 复用，避免每次重下
PY_PROBE="${VAL_SRC_DIR}/wtpy/wrapper/linux"
[[ -d "${VAL_SRC_DIR}" ]] || { val_step VAL-04a blocked "source dir missing: ${VAL_SRC_DIR}"; val_summary || true; exit 0; }

if [[ -x "${PFX}/bin/python3.14" ]]; then
  PY="${PFX}/bin/python3.14"
  val_log "reusing existing CPython 3.14 prefix ${PFX}"
elif ! command -v python3.14 >/dev/null 2>&1; then
  if [[ ! -x "${MAMBA}" ]]; then
    val_step VAL-04a blocked "no python3.14 and no micromamba at ${MAMBA}"
    val_summary || true; exit 0
  fi
  if ! curl -s -o /dev/null --max-time 10 https://conda.anaconda.org/conda-forge/noarch/repodata.json; then
    val_step VAL-04a blocked "conda-forge unreachable; cannot provision CPython 3.14 without sudo/gcc"
    val_summary || true; exit 0
  fi
  val_log "creating isolated prefix ${PFX} (python=3.14)"
  if ! "${MAMBA}" create -y -p "${PFX}" -c conda-forge "python=3.14" >"${VAL_LOG_DIR}/micromamba-create.log" 2>&1; then
    val_step VAL-04a fail "micromamba create failed (see ${VAL_LOG_DIR}/micromamba-create.log)"
    val_summary || true; exit 1
  fi
  PY="${PFX}/bin/python3.14"
else
  PY="$(command -v python3.14)"
fi
[[ -x "${PY}" ]] || { val_step VAL-04a fail "python3.14 not executable: ${PY}"; val_summary || true; exit 1; }
val_step VAL-04a pass "interpreter: $("${PY}" -VV 2>&1 | head -1)"

"${PY}" -c 'import sys; sys.exit(0 if sys.version_info[:2]==(3,14) else 1)' \
  && val_step VAL-04b pass "version_info[:2] == (3,14)" \
  || val_step VAL-04b fail "interpreter is not 3.14"

cd "${VAL_SRC_DIR}"

# --- 网络韧性（弱网下 pip 默认 15s 超时/5 次重试会把索引页截断成假 ResolutionImpossible）---
export PIP_DEFAULT_TIMEOUT="${PIP_DEFAULT_TIMEOUT:-180}"
export PIP_RETRIES="${PIP_RETRIES:-10}"
PIP_NET=(--timeout "${PIP_DEFAULT_TIMEOUT}" --retries "${PIP_RETRIES}")
# 可选本地 wheelhouse：VAL_WHEELHOUSE=<dir> 时改为 --no-index --find-links，完全不访问网络
PIP_SOURCE=()
WT_INSTALL_TARGET=.
if [[ -n "${VAL_WHEELHOUSE:-}" ]]; then
  if [[ ! -d "${VAL_WHEELHOUSE}" ]]; then
    val_step VAL-04h fail "VAL_WHEELHOUSE is not a directory: ${VAL_WHEELHOUSE}"
    val_summary || true; exit 1
  fi
  PIP_SOURCE=(--no-index --find-links "${VAL_WHEELHOUSE}")
  WHEEL_IN_HOUSE="$(ls "${VAL_WHEELHOUSE}"/wtpy-*.whl 2>/dev/null | head -1 || true)"
  [[ -n "${WHEEL_IN_HOUSE}" ]] && WT_INSTALL_TARGET="${WHEEL_IN_HOUSE}"
  val_step VAL-04h pass "wheelhouse mode: --no-index --find-links ${VAL_WHEELHOUSE} (target=${WT_INSTALL_TARGET})"
fi
val_log "pip network policy: timeout=${PIP_DEFAULT_TIMEOUT}s retries=${PIP_RETRIES} wheelhouse=${VAL_WHEELHOUSE:-<none>}"
"${PY}" -m pip --version >"${VAL_LOG_DIR}/pip-bootstrap.log" 2>&1 || true
val_log "installing pinned toolchain (pip 26.3 / setuptools 84.2.1 / wheel 0.48.0)"
"${PY}" -m pip install "${PIP_NET[@]}" "${PIP_SOURCE[@]}" --no-cache-dir --upgrade "pip==26.3" "setuptools==84.2.1" "wheel==0.48.0" \
  >>"${VAL_LOG_DIR}/pip-bootstrap.log" 2>&1 \
  && val_step VAL-04c pass "toolchain pins installed" \
  || { val_step VAL-04c fail "toolchain install failed (see pip-bootstrap.log)"; val_summary || true; exit 1; }

val_log "installing wtpy with deploy/docker/constraints.txt (target=${WT_INSTALL_TARGET})"
if "${PY}" -m pip install "${PIP_NET[@]}" "${PIP_SOURCE[@]}" --no-cache-dir --no-build-isolation \
     --constraint deploy/docker/constraints.txt "${WT_INSTALL_TARGET}" >"${VAL_LOG_DIR}/pip-install.log" 2>&1; then
  val_step VAL-04d pass "wtpy installed from source under plain CPython 3.14"
else
  val_step VAL-04d fail "pip install failed (see ${VAL_LOG_DIR}/pip-install.log)"
  tail -25 "${VAL_LOG_DIR}/pip-install.log" || true
  val_summary || true; exit 1
fi

"${PY}" -m pip check >"${VAL_LOG_DIR}/pip-check-native.log" 2>&1 \
  && val_step VAL-04e pass "pip check clean (native leg)" \
  || val_step VAL-04e fail "pip check conflicts: $(head -3 "${VAL_LOG_DIR}/pip-check-native.log")"

if "${PY}" deploy/docker/verify_runtime.py >"${VAL_LOG_DIR}/verify-runtime-native.log" 2>&1; then
  cp "${VAL_LOG_DIR}/verify-runtime-native.log" "${VAL_REPORT_DIR}/verify_runtime_native.json" || true
  val_step VAL-04f pass "verify_runtime ok on host CPython 3.14"
else
  val_step VAL-04f fail "verify_runtime failed on host (see ${VAL_LOG_DIR}/verify-runtime-native.log)"
  tail -25 "${VAL_LOG_DIR}/verify-runtime-native.log" || true
fi

# --- VAL-04g 原生 .so 运行态（真实 3.14 进程内 dlopen / get_version）---
if [[ -d "${PY_PROBE}" ]]; then
  # 宿主通常没有 binutils（readelf/nm），装进隔离前缀而不是系统
  if ! command -v readelf >/dev/null 2>&1 && [[ -x "${MAMBA:-}" ]]; then
    "${MAMBA}" install -y -p "${PFX}" -c conda-forge binutils \
      >"${VAL_LOG_DIR}/micromamba-binutils.log" 2>&1 || val_warn "binutils install failed; GLIBC/export columns will be n/a"
  fi
  if PATH="${PFX}/bin:${PATH}" LD_LIBRARY_PATH="${PY_PROBE}:${LD_LIBRARY_PATH:-}" \
       "${PY}" "${VAL_DEPLOY_DIR}/tools/probe_linux_native.py" "${PY_PROBE}" \
       >"${VAL_REPORT_DIR}/native-probe.txt" 2>&1; then
    val_step VAL-04g pass "native .so probe PASS on real CPython 3.14 (native-probe.txt)"
  else
    val_step VAL-04g fail "native .so probe FAILED (native-probe.txt)"
    tail -20 "${VAL_REPORT_DIR}/native-probe.txt" || true
  fi
else
  val_step VAL-04g blocked "wrapper/linux missing under ${VAL_SRC_DIR}"
fi

val_summary || true