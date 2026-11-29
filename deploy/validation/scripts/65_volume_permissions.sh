#!/usr/bin/env bash
# VAL-16 命名卷根属主 + 非 root 真实写入（覆盖全部 7 个命名卷，部署硬门）。
#
# 背景：docker-runtime 已给镜像内 6 个挂载目录加受控 .keep 并把属主改为 uid/gid 10001，
#       并在 verify_runtime.py 增加 .keep / 属主 / mkstemp 真实写入检查。
#       本条在**真实命名卷**上复核对等判据（不依赖镜像自检）：
#         卷根 uid=10001、.keep 存在且同属主、容器以非 root 身份 mkstemp 写入并删除成功。
# 卷未创建（对应服务还没起）记 blocked，不冒充通过。
source "$( dirname "${BASH_SOURCE[0]}" )/../lib/common.sh"
VAL_SUMMARY_TITLE="VAL-16 volume ownership & non-root write"

val_require_docker VAL-16a || { val_summary || true; exit 1; }

EXPECT_UID="${VAL_VOLUME_UID:-10001}"
# 生产门覆盖镜像里 seed 了 .keep 的 6 个卷；bt-sim-data 是**验收自建**的卷（镜像里没有对应目录），
# 不构成产品门，单独做 informational 记录。
PROD_VOLS=(monitor-data monitor-deploy datakit-data cta-data runtime-data market-data)
EXTRA_VOLS=(bt-sim-data)
EXPECTED_VOLS=("${PROD_VOLS[@]}" "${EXTRA_VOLS[@]}")

for name in "${PROD_VOLS[@]}"; do
  vol="${VAL_PROJECT}_${name}"
  if ! docker volume inspect "${vol}" >/dev/null 2>&1; then
    val_step "VAL-16b-${name}" blocked "volume ${vol} missing (start the service that owns it first)"
    continue
  fi
  if out="$(docker run --rm --network none \
        -v "${vol}:/mnt" \
        -v "${VAL_DEPLOY_DIR}/tools:/tools:ro" \
        --entrypoint python "${VAL_IMAGE}" \
        /tools/volume_probe.py --root /mnt --expect-uid "${EXPECT_UID}" 2>&1)"; then
    val_step "VAL-16d-${name}" pass "${vol}: ${out}"
  else
    val_step "VAL-16e-${name}" fail "${vol}: ${out}"
  fi
done

# bt-sim-data 是验收自建卷：仅记录其属主，不判 fail（镜像未 seed 该目录）
for name in "${EXTRA_VOLS[@]}"; do
  vol="${VAL_PROJECT}_${name}"
  if docker volume inspect "${vol}" >/dev/null 2>&1; then
    owner="$(docker run --rm --network none -v "${vol}:/mnt" --entrypoint /bin/sh "${VAL_IMAGE}" -c 'stat -c "%u:%g" /mnt' 2>/dev/null || echo unknown)"
    val_step "VAL-16g-${name}" pass "validation-only volume ${vol} root=${owner} (not a product gate)"
  else
    val_step "VAL-16g-${name}" blocked "validation-only volume ${vol} not created (val-sim did not run)"
  fi
done

# 卷集合核对：本 project 前缀下不应出现预期之外的卷（防止误挂到生产卷）
actual="$(docker volume ls -q --filter "name=${VAL_PROJECT}_" | sort)"
expected_sorted="$(printf "%s\n" "${EXPECTED_VOLS[@]}" | sed "s|^|${VAL_PROJECT}_|" | sort)"
extra="$(comm -23 <(printf "%s\n" "${actual}") <(printf "%s\n" "${expected_sorted}"))"
if [[ -n "${extra}" ]]; then
  val_step VAL-16f fail "unexpected volumes under project prefix: $(printf "%s" "${extra}" | tr "\n" " ")"
else
  val_step VAL-16f pass "no unexpected volumes under ${VAL_PROJECT}_ prefix"
fi

val_summary || true
