#!/usr/bin/env bash
# VAL-07 / VAL-08 monitor 健康检查 + 真实 WebSocket（对 Docker 里实际运行的服务）。
# WebSocket 协议与 tests/monitor/pushsvr_testlib.py 一致：/ 路径、heartbeat->pong、subscribe 回显。
# 局限：服务端的 group 注册依赖 session.tokeninfo（登录后才有），因此本脚本验证的是
#       多客户端并发、订阅回显、垃圾消息容错、单连接断开不影响其他连接；
#       组播扇出（notifyGrpLog 的 groupid 过滤）由 tests/monitor 在进程内覆盖。
source "$( dirname "${BASH_SOURCE[0]}" )/../lib/common.sh"
VAL_SUMMARY_TITLE="VAL-07/08 monitor + websocket"

val_require_docker VAL-07a || { val_summary || true; exit 1; }
cd "${VAL_SRC_DIR}"

# 生产 8099 现状快照（用于事后断言"未被触碰"）
ss -ltnpH 2>/dev/null | awk '$4 ~ /:8099$/ {print}' >"${VAL_REPORT_DIR}/port-8099-before.txt" || true

val_compose up -d monitor >"${VAL_LOG_DIR}/up-monitor.log" 2>&1 \
  && val_step VAL-07b pass "compose up -d monitor (${VAL_PROJECT})" \
  || { val_step VAL-07b fail "compose up -d monitor failed"; tail -20 "${VAL_LOG_DIR}/up-monitor.log"; val_summary || true; exit 1; }

URL="${VAL_MONITOR_URL}/hasbt"
ok=0
for i in $(seq 1 40); do
  code="$(curl -s -o "${VAL_REPORT_DIR}/hasbt.json" -w '%{http_code}' --max-time 3 "${URL}" || echo 000)"
  if [[ "${code}" == "200" ]]; then ok=1; break; fi
  sleep 3
done
if [[ ${ok} -eq 1 ]]; then
  body="$(cat "${VAL_REPORT_DIR}/hasbt.json")"
  if python3 -c "import json,sys;json.load(open(sys.argv[1]))" "${VAL_REPORT_DIR}/hasbt.json" 2>/dev/null; then
    val_step VAL-07c pass "/hasbt HTTP 200 + JSON: ${body}"
  else
    val_step VAL-07c fail "/hasbt 200 but body is not JSON: ${body}"
  fi
  # 记录语义：bt_mon 未配置时后端返回 result=-1（"不支持在线回测"），这是预期而非故障
  grep -q '"result"' "${VAL_REPORT_DIR}/hasbt.json" \
    && val_step VAL-07d pass "hasbt payload carries result field (documented semantics)" \
    || val_step VAL-07d fail "hasbt payload missing result field"
else
  val_step VAL-07c fail "/hasbt never returned 200 within 120s"
  val_compose logs --no-color --tail 80 monitor >"${VAL_LOG_DIR}/monitor-fail.log" 2>&1 || true
  val_summary || true; exit 1
fi

for path in /console/index.html /mobile/index.html /favicon.ico; do
  code="$(val_http_code "${VAL_MONITOR_URL}${path}" 5)"
  [[ "${code}" == "200" ]] && val_step "VAL-07e${path}" pass "${path} -> 200" \
                             || val_step "VAL-07f${path}" fail "${path} -> ${code}"
done

# healthcheck 有 start_period(20s)+interval(15s)，必须轮询而不是立刻断言
CID_MON="$(val_compose ps -q monitor | head -1)"
health=unknown
for _i in $(seq 1 30); do
  health="$(docker inspect --format '{{if .State.Health}}{{.State.Health.Status}}{{else}}none{{end}}' "${CID_MON}" 2>/dev/null || echo unknown)"
  [[ "${health}" == "healthy" ]] && break
  sleep 3
done
[[ "${health}" == "healthy" ]] && val_step VAL-07g pass "container healthcheck: healthy (polled)" \
                               || val_step VAL-07g fail "container healthcheck: ${health} after 90s"

# --- 真实 WebSocket：在项目网络内用镜像自带 websockets 客户端 ---
NET="${VAL_PROJECT}_default"
if docker network inspect "${NET}" >/dev/null 2>&1; then
  if docker run --rm --network "${NET}" \
       -v "${VAL_SRC_DIR}/deploy/validation/tools:/tools:ro" \
       --entrypoint python "${VAL_IMAGE}" /tools/ws_probe.py \
       --url "ws://monitor:8080/" --http "http://monitor:8080" --clients 5 \
       >"${VAL_LOG_DIR}/ws-probe.log" 2>&1; then
    cp "${VAL_LOG_DIR}/ws-probe.log" "${VAL_REPORT_DIR}/ws-probe.json" 2>/dev/null || true
    val_step VAL-08 pass "real websocket: $(tr -d '\n' <"${VAL_LOG_DIR}/ws-probe.log" | tail -c 400)"
  else
    val_step VAL-08 fail "real websocket probe failed (see ${VAL_LOG_DIR}/ws-probe.log)"
    tail -20 "${VAL_LOG_DIR}/ws-probe.log" || true
  fi
else
  val_step VAL-08 blocked "project network ${NET} not found"
fi

# --- 日志 Traceback 检查 ---
val_compose logs --no-color monitor >"${VAL_LOG_DIR}/monitor.log" 2>&1 || true
if python3 "${VAL_SRC_DIR}/deploy/validation/tools/scan_logs.py" --json \
     "${VAL_LOG_DIR}/monitor.log" >"${VAL_REPORT_DIR}/traceback-monitor.json" 2>&1; then
  val_step VAL-12a pass "monitor log: no Traceback"
else
  val_step VAL-12a fail "monitor log contains Traceback (see ${VAL_REPORT_DIR}/traceback-monitor.json)"
fi

# --- 生产端口未被触碰 ---
ss -ltnpH 2>/dev/null | awk '$4 ~ /:8099$/ {print}' >"${VAL_REPORT_DIR}/port-8099-after.txt" || true
diff -q "${VAL_REPORT_DIR}/port-8099-before.txt" "${VAL_REPORT_DIR}/port-8099-after.txt" >/dev/null \
  && val_step VAL-07h pass "production port 8099 unchanged" \
  || val_step VAL-07h fail "production port 8099 listener changed"

val_summary || true
