#!/usr/bin/env bash
# VAL-02 源码打包（在 Windows/MSYS 侧执行）。产物只写入 deploy/validation/dist/。
# 不触发任何远程操作；传输由 15_remote_prepare.sh 之前的 sftp/rsync 步骤完成。
source "$( dirname "${BASH_SOURCE[0]}" )/../lib/common.sh"

DIST="${VAL_DEPLOY_DIR}/dist"
mkdir -p "${DIST}"
OUT="${DIST}/wtpy-src-${VAL_RUN_ID}.tar.gz"

cd "${REPO_ROOT}"
val_log "packing repo root: ${REPO_ROOT}"
val_log "output: ${OUT}"

tar -czf "${OUT}" \
  --exclude='./.git' \
  --exclude='./.venv' \
  --exclude='./.pylibs*' \
  --exclude='./build' \
  --exclude='./dist' \
  --exclude='./deploy/validation/dist' \
  --exclude='./sa4*' \
  --exclude='./pytest-of-*' \
  --exclude='./tmp*' \
  --exclude='./.pytest_cache' \
  --exclude='__pycache__' \
  --exclude='*.pyc' \
  --exclude='./.codebase-memory' \
  --exclude='./.tmp_*' \
  . || val_die "tar failed"

SIZE="$(du -h "${OUT}" | awk '{print $1}')"
COUNT="$(tar -tzf "${OUT}" | wc -l)"
SHA="$( (sha256sum "${OUT}" 2>/dev/null || shasum -a 256 "${OUT}") | awk '{print $1}')"

# 打包内容自查：必须包含镜像构建所需路径，且不得夹带本机虚拟环境
FAIL=0
for must in ./Dockerfile ./compose.yaml ./setup.py ./wtpy ./deploy/docker/constraints.txt ./deploy/validation/README.md; do
  tar -tzf "${OUT}" | grep -qx "${must}" || { val_bad "missing required path in bundle: ${must}"; FAIL=1; }
done
if tar -tzf "${OUT}" | grep -qE '^\./(\.venv|\.pylibs)/'; then
  val_bad "bundle contains local virtualenv"; FAIL=1
fi
[[ ${FAIL} -eq 0 ]] && val_step VAL-02 pass "bundle ${OUT} size=${SIZE} files=${COUNT} sha256=${SHA}" \
                     || { val_summary || true; exit 1; }

printf '%s  %s\n' "${SHA}" "$(basename "${OUT}")" >"${OUT}.sha256"
val_log "upload with: sftp_upload local=${OUT} remote=${VAL_REMOTE_ROOT}/"
val_summary || true
