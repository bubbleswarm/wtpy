#!/usr/bin/env bash
# Compile the ABI assertions against the real WonderTrader headers.
#
# Exit codes: 0 = assertions compiled and passed, 3 = BLOCKED (no compiler or no
# header tree), other = compile/run failure (a real ABI drift).
#
# Environment:
#   WONDERTRADER_SRC  WonderTrader checkout (default D:/code/wondertrader)
#   CXX               preferred compiler
#   WSL_DISTRO        WSL distro used when no native compiler exists (default Ubuntu)
set -u

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SRC="${WONDERTRADER_SRC:-D:/code/wondertrader}"
INC="$SRC/src/Includes"
BUILD="$HERE/build"
BIN="$BUILD/abi_static_assert"

if [ ! -f "$INC/WTSStruct.h" ]; then
  echo "BLOCKED: $INC/WTSStruct.h not found; set WONDERTRADER_SRC" >&2
  exit 3
fi

mkdir -p "$BUILD"

compile_native() {
  for candidate in "${CXX:-}" g++ clang++ c++; do
    [ -n "$candidate" ] || continue
    command -v "$candidate" >/dev/null 2>&1 || continue
    echo "compiler: $candidate ($("$candidate" --version 2>/dev/null | head -1))"
    echo "headers:  $INC"
    "$candidate" -std=c++17 -I "$INC" "$HERE/abi_static_assert.cpp" -o "$BIN" || return 1
    "$BIN"
    return 0
  done
  return 127
}

compile_wsl() {
  command -v wsl.exe >/dev/null 2>&1 || return 127
  distro="${WSL_DISTRO:-Ubuntu}"
  wsl.exe -d "$distro" -- bash -lc "command -v g++ >/dev/null 2>&1" || return 127
  echo "native compiler absent; using WSL distro '$distro' (x86-64 Linux target ABI)"
  echo "headers:  $INC"
  # wsl.exe drops nested quoting, so the paths travel as plain arguments to a
  # script file inside the distro.  MSYS leaves /mnt/... arguments untouched.
  wsl.exe -d "$distro" -- sh "$(wsl_path "$HERE/wsl_build.sh")" \
    "$(wsl_path "$INC")" "$(wsl_path "$HERE/abi_static_assert.cpp")"
}

# D:/code/x -> /mnt/d/code/x without external tools (MSYS sed/path rules differ).
wsl_path() {
  local path="$1"
  case "$path" in
    /mnt/*) printf '%s' "$path" ;;
    [A-Za-z]:*) printf '/mnt/%s%s' "$(printf '%s' "${path%%:*}" | tr 'A-Z' 'a-z')" "${path#*:}" ;;
    /?/*) printf '/mnt%s' "$path" ;;   # MSYS reports $PWD as /d/code/...
    *) printf '%s' "$path" ;;
  esac
}

compile_native && exit 0
status=$?
if [ "$status" -eq 127 ]; then
  compile_wsl && exit 0
  status=$?
fi

if [ "$status" -eq 127 ]; then
  echo "BLOCKED: no usable C++ compiler found." >&2
  echo "  - no native g++ / clang++ / c++ on PATH" >&2
  echo "  - WSL fallback unavailable, or wsl.exe refused to start" >&2
  echo "    (a Python child process can get Wsl/E_ACCESSDENIED while the shell can run it)" >&2
  echo "The ABI assertions are NOT compiler-verified on this host." >&2
  exit 3
fi

echo "FAILED: ABI assertions did not pass (exit $status)" >&2
exit "$status"
