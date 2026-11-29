#!/usr/bin/env bash
# VAL-17 monitor token 认证：合法 16 字节测试 key 的启动、签发(token)与校验路径，
# 非法 key 必须启动失败且日志不泄露密钥。仅使用**验收专用**测试 key，绝不写生产秘密。
#
# 事实依据（wtpy/monitor/WtMonSvr.py）：
#   enable_token(seckey) 校验类型/UTF-8/长度 16|24|32 字节，否则 raise ValueError（进程启动即失败）；
#   POST /mgr/login {loginid,passwd} 校验 md5(loginid+passwd)，成功且启用 token 时返回 AES(tokeninfo)；
#   受保护接口（如 /bt/qrybars）以 body 里的 token 调 check_auth，解密失败/结构非法一律 result=-999。
source "$( dirname "${BASH_SOURCE[0]}" )/../lib/common.sh"
VAL_SUMMARY_TITLE="VAL-17 monitor token auth"

val_require_docker VAL-17a || { val_summary || true; exit 1; }
cd "${VAL_SRC_DIR}"

TOKEN="${VAL_MONITOR_TEST_TOKEN:-valmonitortest16}"          # 16 字节 ASCII，验收专用
BADTOKEN="${VAL_MONITOR_TEST_BAD_TOKEN:-valmonitorkey15}"    # 15 字节，必须被拒
TOKEN32="${VAL_MONITOR_TEST_TOKEN_32:-valmonitortestkey32byteslong!!!!}"
USER="${VAL_MONITOR_TEST_USER:-valprobe}"
PASS="${VAL_MONITOR_TEST_PASS:-valpass12345}"

len() { printf "%s" "$1" | wc -c | tr -d " "; }
val_step VAL-17b pass "test keys are explicit and non-production: 16B=$(len "${TOKEN}") 15B=$(len "${BADTOKEN}") 32B=$(len "${TOKEN32}")"

wait_hasbt() {
  local i code
  for i in $(seq 1 40); do
    code="$(val_http_code "${VAL_MONITOR_URL}/hasbt" 3)"
    [[ "${code}" == "200" ]] && return 0
    sleep 3
  done
  return 1
}

# --- 1. 播种验收用户（需先停 monitor 释放 data.db 锁）---
val_compose stop -t 20 monitor >"${VAL_LOG_DIR}/auth-stop.log" 2>&1 || true
if docker run --rm --network none --user 10001:10001 \
     -v "${VAL_PROJECT}_monitor-data:/state" \
     -v "${VAL_DEPLOY_DIR}/tools:/tools:ro" \
     --entrypoint python "${VAL_IMAGE}" \
     /tools/monitor_seed_user.py --db /state/data.db --login "${USER}" --passwd "${PASS}" --role superman \
     >"${VAL_REPORT_DIR}/monitor-seed-user.json" 2>&1; then
  val_step VAL-17c pass "test user seeded (test-only volume): $(head -c 200 "${VAL_REPORT_DIR}/monitor-seed-user.json")"
else
  val_step VAL-17c fail "seed test user failed: $(tail -3 "${VAL_REPORT_DIR}/monitor-seed-user.json" | tr "\n" " ")"
fi

# --- 2. 合法 16 字节 key 启动 ---
export WTPY_MONITOR_TOKEN="${TOKEN}"
val_compose up -d --force-recreate monitor >"${VAL_LOG_DIR}/auth-up-legal.log" 2>&1 \
  && val_step VAL-17d pass "monitor started with 16-byte test token (WTPY_MONITOR_TOKEN exported)" \
  || val_step VAL-17d fail "monitor start with legal token failed"
wait_hasbt && val_step VAL-17e pass "/hasbt 200 while token auth enabled" \
            || { val_step VAL-17e fail "/hasbt not 200 with token enabled"; val_compose logs --no-color --tail 60 monitor >"${VAL_LOG_DIR}/auth-legal-fail.log" 2>&1 || true; }

# --- 3. 签发 / check 路径（容器网络内跑，DNS=monitor）---
NET="${VAL_PROJECT}_default"
if docker run --rm --network "${NET}" \
     -v "${VAL_DEPLOY_DIR}/tools:/tools:ro" --entrypoint python "${VAL_IMAGE}" \
     /tools/monitor_auth_probe.py --base http://monitor:8080 \
     --user "${USER}" --passwd "${PASS}" --key "${TOKEN}" \
     >"${VAL_REPORT_DIR}/monitor-auth-probe.json" 2>&1; then
  val_step VAL-17f pass "auth chain ok (login issues token; token accepted; tampered rejected; no key echo)"
else
  val_step VAL-17f fail "auth chain failed: $(grep -o "\"failed\": \[[^]]*\]" "${VAL_REPORT_DIR}/monitor-auth-probe.json" | head -1)"
  tail -20 "${VAL_REPORT_DIR}/monitor-auth-probe.json" || true
fi

# --- 4. 合法 key 运行日志：不得出现 key 明文 / Traceback ---
val_compose logs --no-color monitor >"${VAL_LOG_DIR}/monitor-auth.log" 2>&1 || true
if grep -qF "${TOKEN}" "${VAL_LOG_DIR}/monitor-auth.log"; then
  val_step VAL-17g fail "legal token leaked into monitor logs"
else
  val_step VAL-17g pass "legal token not present in monitor logs"
fi
if python3 "${VAL_DEPLOY_DIR}/tools/scan_logs.py" --json "${VAL_LOG_DIR}/monitor-auth.log" \
     >"${VAL_REPORT_DIR}/traceback-monitor-auth.json" 2>&1; then
  val_step VAL-17h pass "token-enabled run has no Traceback"
else
  val_step VAL-17h fail "token-enabled run logged Traceback"
fi

# --- 5. 非法 key（15 字节）必须启动失败 ---
val_compose stop -t 20 monitor >"${VAL_LOG_DIR}/auth-stop2.log" 2>&1 || true
export WTPY_MONITOR_TOKEN="${BADTOKEN}"
val_compose up -d --force-recreate monitor >"${VAL_LOG_DIR}/auth-up-bad.log" 2>&1 || true
CID="$(val_compose ps -q monitor | head -1)"
state=""; exitcode=""
for i in $(seq 1 40); do
  read -r state exitcode <<<"$(docker inspect --format "{{.State.Status}} {{.State.ExitCode}}" "${CID}" 2>/dev/null || echo "unknown ?")"
  [[ "${state}" == "exited" || "${state}" == "dead" ]] && break
  sleep 1
done
# restart: unless-stopped 会让失败容器进入 restarting；因此接受 exited/restarting 且退出码非 0
if [[ -n "${exitcode}" && "${exitcode}" != "?" && "${exitcode}" != "0" ]]; then
  val_step VAL-17i pass "illegal ${#BADTOKEN}-byte token rejected (state=${state} exit=${exitcode})"
else
  val_step VAL-17i fail "illegal-length token did not fail startup (state=${state} exit=${exitcode})"
fi
# 停掉重启循环，避免污染后续用例
val_compose stop -t 10 monitor >"${VAL_LOG_DIR}/auth-stop-bad.log" 2>&1 || true

val_compose logs --no-color monitor >"${VAL_LOG_DIR}/monitor-badtoken.log" 2>&1 || true
if grep -qF "${BADTOKEN}" "${VAL_LOG_DIR}/monitor-badtoken.log"; then
  val_step VAL-17j fail "illegal token value leaked into logs"
else
  val_step VAL-17j pass "illegal token value not present in logs"
fi
if grep -qE "16/24/32" "${VAL_LOG_DIR}/monitor-badtoken.log"; then
  val_step VAL-17k pass "log explains allowed key lengths (16/24/32 bytes)"
else
  val_step VAL-17k fail "log lacks the documented 16/24/32 length message"
fi

# --- 6. 32 字节合法 key 冒烟（可选，默认开启）---
if [[ "${VAL_AUTH_CHECK_ALT_KEYS:-1}" == "1" ]]; then
  export WTPY_MONITOR_TOKEN="${TOKEN32}"
  val_compose up -d --force-recreate monitor >"${VAL_LOG_DIR}/auth-up-32.log" 2>&1 || true
  wait_hasbt && val_step VAL-17l pass "32-byte token accepted (AES-256 branch)" \
              || val_step VAL-17l fail "32-byte token did not come up"
fi

# --- 7. 恢复基线（不启用 token），保持后续用例的既有语义 ---
unset WTPY_MONITOR_TOKEN || true
val_compose up -d --force-recreate monitor >"${VAL_LOG_DIR}/auth-restore.log" 2>&1 || true
wait_hasbt && val_step VAL-17m pass "baseline restored (token disabled, /hasbt 200)" \
            || val_step VAL-17m fail "baseline restore failed"

val_summary || true
