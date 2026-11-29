#!/bin/sh
# Run inside WSL/Linux: compile and execute the ABI assertions.
#   wsl_build.sh <include-dir> <abi_static_assert.cpp> [output]
set -e
inc="$1"
src="$2"
out="${3:-/tmp/abi_static_assert}"

g++ --version | head -1
g++ -std=c++17 -Wall -I "$inc" "$src" -o "$out"
"$out"
