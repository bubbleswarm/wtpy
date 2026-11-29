# Native ABI assertions (C++)

`abi_static_assert.cpp` includes the real WonderTrader headers and asserts every
size, alignment and field offset that the Python side mirrors through ctypes and
NumPy. `run_abi_static_assert.sh` compiles and runs it; the pytest gate in
`test_abi_static_assert_runs.py` wraps that script.

## Status: VERIFIED (compiler-checked)

Verified on 2026-11-29 against `D:/code/wondertrader` (tag `v0.9.9`,
commit `bac153c64fa6cf8c7f5d13d8a439ccf98f403274`) with **g++ 13.3.0 (Ubuntu
24.04, WSL2, x86-64)** — the LP64 target ABI of the bundled ELF64 libraries:

```
WTSTickStruct   size=512
WTSBarStruct    size=88
WTSOrdQueStruct size=280 volumes@80 qsize@76
WTSOrdDtlStruct size=96 index@64 price@72
WTSTransStruct  size=112 index@64 price@80 askorder@96 bidorder@104
ABI static_assert suite: OK
```

The same script reports exit code **3 (BLOCKED)** and says so when no compiler is
reachable, so a host without a toolchain never looks verified.

## Running

```bash
# From the repository root.
bash tests/integration/native/run_abi_static_assert.sh       # 0 = passed, 3 = BLOCKED

# Or through pytest (skips instead of failing when BLOCKED).
.venv/Scripts/python.exe -m pytest tests/integration/native -m native -v
```

Environment:

| variable | default | purpose |
| --- | --- | --- |
| `WONDERTRADER_SRC` | `D:/code/wondertrader` | checkout whose `src/Includes` is compiled against |
| `CXX` | auto (`g++`, `clang++`, `c++`) | preferred native compiler |
| `WSL_DISTRO` | `Ubuntu` | distro used when no native compiler exists on Windows |

On this Windows host there is no native compiler; the script falls back to
`wsl.exe -d Ubuntu` and reports that fallback on stdout. `wsl_build.sh` is the
helper that runs inside the distro (paths are passed as arguments; `wsl.exe`
drops nested quoting and environment assignments, which is why the helper exists).

## What a failure means

* A compile error is ABI drift: the header changed, or the assertions and the
  golden JSON disagree. Re-derive `abi/golden_abi_wondertrader_v0_9_9.json` only
  together with that change.
* Two warnings are expected and harmless: `-Wclass-memaccess` on
  `WTSBarStruct`'s `memset` and an unused `PERIOD_NAME` table, both from the
  upstream header.
* The script does **not** load the bundled `.so` files. It proves the *header*
  layout; `../libs/` proves the binaries are ELF64/x86-64 and carry the
  `WT_v0.9.9` marker; `../abi/` proves the Python decoders agree. Only together
  do they cover the native read path.
