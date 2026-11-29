#!/usr/bin/env bash
# VAL-09 / VAL-10 / VAL-11 trading profile + 固定数据模拟 + 禁单断言。
# 安全边界：trading 容器 network_mode=none（覆盖层强制），配置内 traders/executers 全部 active:false，
#           固定数据模拟走 WtBtEngine 的 cta mocker（无柜台、无报单通道）。
source "$( dirname "${BASH_SOURCE[0]}" )/../lib/common.sh"
VAL_SUMMARY_TITLE="VAL-09/10/11 trading + fixed-data sim"

val_require_docker VAL-09a || { val_summary || true; exit 1; }
cd "${VAL_SRC_DIR}"

# --- 禁单前置断言：配置里不得出现 active: true 的交易/执行通道 ---
# 用 YAML 结构判定"通道级 active"，避免把嵌套的 riskmon.active 误判为交易通道
if python3 - deploy/docker/config/cta/tdtraders.yaml deploy/docker/config/cta/executers.yaml \
     deploy/docker/config/datakit/mdparsers.yaml >"${VAL_REPORT_DIR}/active-channels.txt" 2>&1 <<'PY'
import sys, yaml
bad = []
for path in sys.argv[1:]:
    try:
        data = yaml.safe_load(open(path, encoding="utf-8")) or {}
    except Exception as exc:
        bad.append("%s: unparsable (%s)" % (path, exc))
        continue
    for key in ("traders", "executers", "parsers", "clear"):
        for i, item in enumerate(data.get(key) or []):
            if isinstance(item, dict) and item.get("active") is True:
                bad.append("%s: %s[%d] module=%s active=true" % (path, key, i, item.get("module")))
print("\n".join(bad) if bad else "no active channel")
sys.exit(1 if bad else 0)
PY
then
  val_step VAL-11a pass "no trading/executer/parser channel has active: true"
else
  val_step VAL-11a fail "active channel(s): $(tr '\n' ' ' <"${VAL_REPORT_DIR}/active-channels.txt" | head -c 300)"
fi

# --- 先跑固定数据模拟服务：创建 bt-sim-data 卷（VAL-16 要覆盖 7 个卷）---
if val_compose --profile validation run --rm --no-deps val-sim \
     >"${VAL_LOG_DIR}/up-valsim.log" 2>&1; then
  val_step VAL-10d pass "val-sim service executed (bt-sim-data volume created)"
else
  val_step VAL-10e fail "val-sim service run failed (see ${VAL_LOG_DIR}/up-valsim.log)"
fi

# --- datakit ---
val_compose --profile trading up -d datakit >"${VAL_LOG_DIR}/up-datakit.log" 2>&1 \
  && val_step VAL-09b pass "datakit started" || val_step VAL-09b fail "datakit start failed"
sleep 10

NETMODE_DK="$(docker inspect --format '{{.HostConfig.NetworkMode}}' "$(val_compose ps -q datakit | head -1)" 2>/dev/null || echo unknown)"
[[ "${NETMODE_DK}" == "none" ]] && val_step VAL-11b pass "datakit NetworkMode=none (no route to any counter)" \
                                 || val_step VAL-11b fail "datakit NetworkMode=${NETMODE_DK} (expected none)"

# 共享内存文件（datakit 的 shmcaster 写出，供 CTA 的 ParserShm 读取）
docker run --rm --network none -v "${VAL_PROJECT}_runtime-data:/run:ro" \
  --entrypoint /bin/sh "${VAL_IMAGE}" -c 'ls -l /run 2>/dev/null; test -s /run/exchange.membin' \
  >"${VAL_LOG_DIR}/membin.log" 2>&1 \
  && val_step VAL-09c pass "exchange.membin present in runtime-data volume" \
  || val_step VAL-09c fail "exchange.membin missing/empty (see ${VAL_LOG_DIR}/membin.log)"

# --- cta ---
val_compose --profile trading up -d --force-recreate cta >"${VAL_LOG_DIR}/up-cta.log" 2>&1 \
  && val_step VAL-09d pass "cta started" || val_step VAL-09d fail "cta start failed"
sleep 20

for svc in datakit cta; do
  state="$(docker inspect --format '{{.State.Status}}' "$(val_compose ps -q "${svc}" | head -1)" 2>/dev/null || echo missing)"
  # 同一个 case id 记录 pass/fail，避免历史上失败的行残留成"最新状态"
  if [[ "${state}" == "running" ]]; then
    val_step "VAL-09e-${svc}" pass "${svc} state=running"
  else
    val_step "VAL-09e-${svc}" fail "${svc} state=${state}"
  fi
done
NETMODE_CTA="$(docker inspect --format '{{.HostConfig.NetworkMode}}' "$(val_compose ps -q cta | head -1)" 2>/dev/null || echo unknown)"
[[ "${NETMODE_CTA}" == "none" ]] && val_step VAL-11c pass "cta NetworkMode=none" \
                                   || val_step VAL-11c fail "cta NetworkMode=${NETMODE_CTA}"

# --- 固定数据模拟（确定性，跑两遍比对 sha256）---
run_sim() {  # run_sim <label>
  local label="$1"
  docker run --rm --network none \
    --entrypoint python "${VAL_IMAGE}" /opt/wtpy/src/deploy/validation/tools/fixed_data_sim.py \
    --label "${label}" --outdir "/tmp/sim-${label}" >"${VAL_LOG_DIR}/sim-${label}.log" 2>&1
  return $?
}

if run_sim a; then val_step VAL-10a pass "fixed-data CTA sim run A ok"; else
  val_step VAL-10a fail "sim run A failed (see ${VAL_LOG_DIR}/sim-a.log)"; tail -25 "${VAL_LOG_DIR}/sim-a.log" || true
fi
if run_sim b; then val_step VAL-10b pass "fixed-data CTA sim run B ok"; else
  val_step VAL-10b fail "sim run B failed (see ${VAL_LOG_DIR}/sim-b.log)"
fi

HA="$(grep -o '"trades_sha256": *"[^"]*"' "${VAL_LOG_DIR}/sim-a.log" | head -1)"
HB="$(grep -o '"trades_sha256": *"[^"]*"' "${VAL_LOG_DIR}/sim-b.log" | head -1)"
if [[ -n "${HA}" && "${HA}" == "${HB}" ]]; then
  val_step VAL-10c pass "deterministic across runs: ${HA}"
else
  val_step VAL-10c fail "trades hash differs between runs: A=${HA} B=${HB}"
fi
# 模拟容器内无网络：脚本会在日志里打印 egress_blocked=true
grep -q '"egress_blocked": *true' "${VAL_LOG_DIR}/sim-a.log" \
  && val_step VAL-11d pass "sim container has no outbound network (egress blocked)" \
  || val_step VAL-11d fail "sim container unexpectedly reached the network"

# --- 日志检查 ---
for svc in datakit cta; do
  # 只看**当前容器**的日志：compose logs 会聚合该 service 历史容器（含此前失败的启动），会产生假 Traceback
  _cid="$(val_compose ps -q "${svc}" 2>/dev/null | head -1)"
  if [[ -n "${_cid}" ]]; then
    docker logs "${_cid}" >"${VAL_LOG_DIR}/${svc}.log" 2>&1 || true
  else
    : >"${VAL_LOG_DIR}/${svc}.log"
  fi
  if python3 "${VAL_SRC_DIR}/deploy/validation/tools/scan_logs.py" --json "${VAL_LOG_DIR}/${svc}.log" \
       >"${VAL_REPORT_DIR}/traceback-${svc}.json" 2>&1; then
    val_step "VAL-12b-${svc}" pass "${svc} log: no Traceback"
  else
    val_step "VAL-12c-${svc}" fail "${svc} log contains Traceback"
  fi
done

# 报单/成交迹象（mocker 只产生本地虚拟成交，不应出现柜台交互）
if grep -Eiq '\((ctp|xtp|ustp)\)|TraderCTP|onfrontconnected|ReqUserLogin' "${VAL_LOG_DIR}/cta.log" "${VAL_LOG_DIR}/datakit.log"; then
  val_step VAL-11e fail "counter/trader interaction markers found in trading logs"
else
  val_step VAL-11e pass "no counter/trader interaction markers in trading logs"
fi

val_summary || true
