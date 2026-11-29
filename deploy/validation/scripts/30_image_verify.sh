#!/usr/bin/env bash
# VAL-06 镜像内自检：pip check + verify_runtime（默认 CMD）。全程 --network none。
source "$( dirname "${BASH_SOURCE[0]}" )/../lib/common.sh"
VAL_SUMMARY_TITLE="VAL-06 image self-check"

val_require_docker VAL-06a || { val_summary || true; exit 1; }

run_in_image() {  # run_in_image <logname> <python args...>
  local name="$1"; shift
  docker run --rm --network none --entrypoint python "${VAL_IMAGE}" "$@" \
    >"${VAL_LOG_DIR}/${name}.log" 2>&1
}

run_in_image python-info -VV
val_step VAL-06b pass "python -VV: $(head -1 "${VAL_LOG_DIR}/python-info.log")"

run_in_image ctypes -c "import ctypes,sys;print('ptr',ctypes.sizeof(ctypes.c_void_p)*8,'long',ctypes.sizeof(ctypes.c_long),'ld',ctypes.sizeof(ctypes.c_longdouble),'bo',sys.byteorder)"
val_step VAL-06c pass "ctypes: $(tr -d '\n' <"${VAL_LOG_DIR}/ctypes.log")"

if run_in_image pip-check -m pip check; then
  val_step VAL-06d pass "pip check clean"
else
  val_step VAL-06d fail "pip check reported conflicts (see pip-check.log)"
fi

if run_in_image verify-runtime /opt/wtpy/src/deploy/docker/verify_runtime.py; then
  cp "${VAL_LOG_DIR}/verify-runtime.log" "${VAL_REPORT_DIR}/verify_runtime.json" 2>/dev/null || true
  if python3 -c "import json,sys;d=json.load(open(sys.argv[1]));sys.exit(0 if d.get('status')=='ok' else 1)" \
       "${VAL_REPORT_DIR}/verify_runtime.json" 2>/dev/null; then
    val_step VAL-06e pass "verify_runtime status=ok"
  else
    val_step VAL-06e fail "verify_runtime exited 0 but status != ok"
  fi
else
  val_step VAL-06e fail "verify_runtime failed (see ${VAL_LOG_DIR}/verify-runtime.log)"
  tail -30 "${VAL_LOG_DIR}/verify-runtime.log" || true
fi

val_summary || true
