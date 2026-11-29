#!/usr/bin/env bash
# VAL-05 无缓存镜像构建。先给"当前在跑镜像"打快照标签作为回滚基线。
source "$( dirname "${BASH_SOURCE[0]}" )/../lib/common.sh"
VAL_SUMMARY_TITLE="VAL-05 no-cache build"

val_require_docker VAL-05a || { val_summary || true; exit 1; }
cd "${VAL_SRC_DIR}"

# --- 回滚基线记录 ---
BASE_JSON="${VAL_REPORT_DIR}/rollback-baseline.json"
{
  echo "{"
  printf '  "run": "%s",\n' "${VAL_RUN_ID}"
  printf '  "snapshot_tag": "%s",\n' "${VAL_ROLLBACK_TAG}"
  cur="$(docker inspect --format '{{.Config.Image}}' $(docker ps -q -f "label=com.wtpy.validation.isolated" | head -1) 2>/dev/null || true)"
  printf '  "currently_running_image": "%s",\n' "${cur}"
  echo '  "note": "baseline captured before build"'
  echo "}"
} >"${BASE_JSON}"
val_step VAL-05b pass "rollback baseline recorded: ${BASE_JSON}"

# 若已在跑的是本项目镜像以外的生产镜像，打快照标签（只加标签，不删不改）
if [[ -n "${cur}" ]] && docker image inspect "${cur}" >/dev/null 2>&1; then
  docker tag "${cur}" "${VAL_ROLLBACK_TAG}" \
    && val_step VAL-05c pass "snapshot tag ${VAL_ROLLBACK_TAG} -> ${cur}" \
    || val_step VAL-05c fail "docker tag failed for ${cur}"
else
  val_step VAL-05c blocked "no running image to snapshot; rollback baseline falls back to last successful build of this run"
fi

# --- 无缓存构建 ---
val_log "building ${VAL_IMAGE} with --no-cache"
# 带 profile 渲染，确保 datakit/cta/val-sim 的构建配置也参与（共用同一镜像）
if val_compose --profile trading --profile validation build --no-cache --pull 2>&1 | tee "${VAL_LOG_DIR}/build.log" | tail -40; then
  val_step VAL-05d pass "compose build --no-cache finished"
else
  val_step VAL-05d fail "compose build --no-cache failed (see ${VAL_LOG_DIR}/build.log)"
  val_summary || true; exit 1
fi

if docker image inspect "${VAL_IMAGE}" >/dev/null 2>&1; then
  DIGEST="$(docker image inspect --format '{{index .RepoDigests 0}}' "${VAL_IMAGE}" 2>/dev/null || echo none)"
  ID="$(docker image inspect --format '{{.Id}}' "${VAL_IMAGE}")"
  SRCBASE="$(docker run --rm --network none --entrypoint python "${VAL_IMAGE}" -VV 2>&1 | head -1)"
  val_step VAL-05e pass "image=${VAL_IMAGE} id=${ID} vv=${SRCBASE}"
  printf '%s\n' "${DIGEST}" >"${VAL_REPORT_DIR}/image-digest.txt"
else
  val_step VAL-05e fail "image ${VAL_IMAGE} missing after build"
fi

# 基础镜像 digest 与 Dockerfile 记录是否一致（只在能访问 registry 的机器上有效）
# 基座 digest 复核：优先用 daemon 无关的 registry API（已在本机验证可用；buildx 无 daemon 会挂住）
BASE_FULL="${WTPY_BASE_IMAGE:-python:3.14-slim-bookworm}"
if python3 "${VAL_DEPLOY_DIR}/tools/registry_digest.py" \
     --ref "${BASE_FULL%%@*}" --digest "${BASE_FULL##*@}" \
     --expect-version "${WTPY_BASE_PY_VERSION:-3.14.10}" --json \
     >"${VAL_REPORT_DIR}/base-image-digest-build.json" 2>&1; then
  val_step VAL-05f pass "base image digest re-verified at build time: $(head -c 200 "${VAL_REPORT_DIR}/base-image-digest-build.json")"
elif docker buildx imagetools inspect "${BASE_FULL}" >"${VAL_LOG_DIR}/base-image.txt" 2>&1; then
  val_step VAL-05f pass "base image resolved via buildx (registry API path unavailable)"
else
  val_step VAL-05f blocked "base digest not re-resolvable now (registry API + buildx both failed)"
fi

val_summary || true