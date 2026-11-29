#!/usr/bin/env bash
# VAL-14 volume 备份 / 恢复（只在 wtpy-val-* 前缀卷上操作）。
source "$( dirname "${BASH_SOURCE[0]}" )/../lib/common.sh"
VAL_SUMMARY_TITLE="VAL-14 volume backup & restore"

val_require_docker VAL-14a || { val_summary || true; exit 1; }

mapfile -t VOLS < <(docker volume ls -q --filter "name=${VAL_PROJECT}_")
if [[ ${#VOLS[@]} -eq 0 ]]; then
  val_step VAL-14b blocked "no volumes for project ${VAL_PROJECT} (run VAL-09 first)"
  val_summary || true; exit 0
fi
val_step VAL-14b pass "${#VOLS[@]} volumes to back up: ${VOLS[*]}"

> "${VAL_REPORT_DIR}/volume-sha256.txt"
for vol in "${VOLS[@]}"; do
  case "${vol}" in "${VAL_PROJECT}_"*) ;; *) val_step VAL-14c fail "refusing foreign volume ${vol}"; continue;; esac
  out="${VAL_BACKUP_DIR}/${vol}.tar.gz"
  # 通过 stdout 备份，避免容器以 root 写宿主机目录
  docker run --rm -v "${vol}:/data:ro" --entrypoint /bin/sh "${VAL_IMAGE}" \
    -c 'tar -czf - -C /data .' > "${out}" 2>"${VAL_LOG_DIR}/backup-${vol}.err" \
    && val_step "VAL-14d-${vol}" pass "backup $(du -h "${out}" | awk '{print $1}') -> ${out}" \
    || val_step "VAL-14e-${vol}" fail "backup failed for ${vol}"
  tar -tzf "${out}" >/dev/null 2>&1 \
    && val_step "VAL-14f-${vol}" pass "archive readable" \
    || val_step "VAL-14g-${vol}" fail "archive corrupt: ${out}"
  # 卷内容指纹（恢复后要比对）
  docker run --rm -v "${vol}:/data:ro" --entrypoint /bin/sh "${VAL_IMAGE}" \
    -c 'cd /data && find . -type f -print0 | sort -z | xargs -0 -r sha256sum' \
    >>"${VAL_REPORT_DIR}/volume-sha256.txt" 2>/dev/null || true
done

# --- 恢复演练：临时卷 + 还原 + 指纹比对 ---
TESTVOL="${VAL_PROJECT}-restoretest"
docker volume create "${TESTVOL}" >/dev/null 2>&1 || true
src="${VOLS[0]}"
tarfile="${VAL_BACKUP_DIR}/${src}.tar.gz"
if [[ -f "${tarfile}" ]]; then
  # 新建空卷的根是 docker 用 root 创建的；恢复时必须以 root 解包（只作用于临时测试卷）
  docker run -i --rm --user 0:0 -v "${TESTVOL}:/data" --entrypoint /bin/sh "${VAL_IMAGE}" \
    -c 'tar -xzf - -C /data' < "${tarfile}" \
    && val_step VAL-14h pass "restored ${src} into ${TESTVOL}" \
    || val_step VAL-14i fail "restore failed"
  a="$(docker run --rm -v "${src}:/data:ro" --entrypoint /bin/sh "${VAL_IMAGE}" \
        -c 'cd /data && find . -type f -print0 | sort -z | xargs -0 -r sha256sum' | sha256sum | awk '{print $1}')"
  b="$(docker run --rm -v "${TESTVOL}:/data:ro" --entrypoint /bin/sh "${VAL_IMAGE}" \
        -c 'cd /data && find . -type f -print0 | sort -z | xargs -0 -r sha256sum' | sha256sum | awk '{print $1}')"
  [[ "${a}" == "${b}" && -n "${a}" ]] && val_step VAL-14j pass "restored tree sha256 matches (${a:0:16}…)" \
                                         || val_step VAL-14k fail "restore mismatch: orig=${a} restored=${b}"
else
  val_step VAL-14i blocked "no archive for ${src}"
fi

# 清理临时卷（仅限本脚本创建的名字）
docker volume rm "${TESTVOL}" >/dev/null 2>&1 && val_step VAL-14l pass "temp volume ${TESTVOL} removed" || true

cat >"${VAL_BACKUP_DIR}/MANIFEST.txt" <<EOF
run=${VAL_RUN_ID}
project=${VAL_PROJECT}
image=${VAL_IMAGE}
volumes:
${VOLS[*]}
created_at=$(date -u +%Y-%m-%dT%H:%M:%SZ)
restore_hint: docker run -i --rm -v <vol>:/data --entrypoint /bin/sh ${VAL_IMAGE} -c 'tar -xzf - -C /data' < <vol>.tar.gz
EOF
val_step VAL-14m pass "manifest: ${VAL_BACKUP_DIR}/MANIFEST.txt"
val_summary || true
