#!/bin/sh
# Inspect the bundled Linux libraries from inside a Linux host.
#   probe_linux_native.sh <lib-dir> [python3]
# Answers: are the ELF dependencies satisfiable, which glibc symbols do they
# require, how many dynamic symbols do they export, and can a Python process
# dlopen them.  Read-only; nothing is installed and no engine is started.
set -u
dir="$1"
py="${2:-python3}"

echo "host: $(uname -srm)"
echo "glibc: $(ldd --version 2>/dev/null | head -1)"
echo "python: $("$py" -c 'import sys; print(sys.version.split()[0])' 2>/dev/null || echo missing)"
echo "dir: $dir"
echo

for lib in "$dir"/*.so; do
  name="$(basename "$lib")"
  echo "== $name"
  echo "   size: $(stat -c %s "$lib")"
  echo "   sha256: $(sha256sum "$lib" | cut -d' ' -f1)"
  missing="$(ldd "$lib" 2>&1 | grep 'not found' | sed 's/^[[:space:]]*//' | tr '\n' ';')"
  echo "   ldd_missing: ${missing:-none}"
  maxglibc="$(readelf --version-info "$lib" 2>/dev/null | grep -o 'GLIBC_[0-9.]*' | sed 's/GLIBC_//' | sort -V | tail -1)"
  echo "   glibc_needed_max: ${maxglibc:-unknown}"
  echo "   exported_symbols: $(nm -D --defined-only "$lib" 2>/dev/null | wc -l)"
  dlopen="$(LD_LIBRARY_PATH="$dir" "$py" -c 'import ctypes,sys; ctypes.CDLL(sys.argv[1]); print("ok")' "$lib" 2>&1 | tr '\n' ' ' | cut -c1-160)"
  echo "   dlopen: $dlopen"
  echo
done

# get_version() is the authoritative build identity, if the library exports it.
echo "== get_version()"
for lib in "$dir"/*.so; do
  name="$(basename "$lib")"
  version="$(LD_LIBRARY_PATH="$dir" "$py" -c '
import ctypes, sys
try:
    lib = ctypes.CDLL(sys.argv[1])
    fn = lib.get_version
except AttributeError:
    print("(not exported)")
    raise SystemExit
except OSError as exc:
    print("(load failed: %s)" % exc)
    raise SystemExit
fn.restype = ctypes.c_char_p
fn.argtypes = []
try:
    print((fn() or b"").decode("utf-8", "replace") or "(empty)")
except Exception as exc:
    print("(call failed: %s)" % exc)
' "$lib" 2>&1 | tail -1)"
  echo "   $name: $version"
done
echo

# The wrapper-facing entry points must be unmangled C symbols; everything else in
# these libraries is C++ internals and is not called from ctypes.
for lib in "$dir/libWtPorter.so" "$dir/libWtBtPorter.so" "$dir/libWtDtPorter.so"; do
  [ -f "$lib" ] || continue
  echo "== C entry points: $(basename "$lib")"
  nm -D --defined-only "$lib" 2>/dev/null | awk '{print $3}' | grep -v '^_Z' | grep -v '^$' | sort | head -20
  echo
done
