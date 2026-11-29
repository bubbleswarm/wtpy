# Offline integration tests

Verification entry point for the wtpy Python 3.14 upgrade. Everything here is
offline, repeatable and read-only with respect to the repository and to any
trading data.

Current result on the Windows development host: **84 passed, 1 skipped**
(the single skip is the C++ gate, which cannot start WSL from a Python child here;
see "Native assertions").

## Layout

```
tests/integration/
  conftest.py                     shared fixtures, markers, sys.path bootstrap
  run_offline.sh                  the supported entry point (picks the venv python)
  collect_evidence.py             regenerates the evidence tables in the validation doc
  evidence/
    wondertrader_v0.9.9_abi_evidence.json   committed snapshot of a full collection
  abi/
    golden_abi_wondertrader_v0_9_9.json   authoritative layout derived from the header
    test_ctypes_layout.py                 ctypes sizeof/offset/width/signedness
    test_numpy_dtype_parity.py            NumPy dtypes vs ctypes structures
    test_abi_roundtrip.py                 sentinel values written one way, read the other
    test_mirror_types_are_fixed_width.py  AST guard against platform-sized ctypes types
  libs/
    test_bundled_libraries.py             ELF identity and embedded version marker
    test_abi_provenance.py                git tag/commit and header text behind the golden
  libs/probe_linux_native.sh             ldd / glibc / nm / dlopen / get_version probe (Linux)
  libs/test_linux_probe_evidence.py       asserts the committed WSL probe output stays honest
  libs/test_ryzen_probe_crosscheck.py     proves the ryzen 3.14.10 probe saw the same bytes
  native/
    abi_static_assert.cpp                 C++ static_assert harness
    run_abi_static_assert.sh              builds and runs it; exits 3 when blocked
    wsl_build.sh                          helper executed inside WSL
    test_abi_static_assert_runs.py        pytest gate around the script
  offline/
    test_offline_smoke.py                 import + platform resolution with sockets disabled
```

## Running

```sh
bash tests/integration/run_offline.sh          # same as the pytest line below

# Windows development host (the only supported interpreter here):
.venv/Scripts/python.exe -m pytest tests/integration -q

# Only the parts that need no compiler:
.venv/Scripts/python.exe -m pytest tests/integration -m "abi or libs or provenance or offline" -q

# Regenerate the evidence tables:
.venv/Scripts/python.exe tests/integration/collect_evidence.py
```

No `pip install` is required or expected: the suite uses only pytest, numpy,
pandas and the standard library, all already present in `.venv`.

Markers: `abi`, `libs`, `provenance`, `native`, `offline`.

## What is asserted

1. The bundled `.so` files are ELF64 x86-64 shared objects, are not
   interpreter-tagged extension modules, and the ones that carry a version string
   say `WT_v0.9.9`.
2. WonderTrader tag `v0.9.9` resolves to
   `bac153c64fa6cf8c7f5d13d8a439ccf98f403274`, and the ABI headers are unchanged
   between that tag and the reference checkout, so header text and binaries
   describe the same records.
3. `WTSStruct.h` declares `#pragma pack(push, 8)` around the records, the enum
   typedefs are `uint32_t`, and the field order parsed from the header matches
   the golden layout.
4. The ctypes mirror in `wtpy/WtCoreDefs.py` matches that layout: sizes 512 / 88 /
   280 / 96 / 112 and every field offset, width and signedness.
5. The mirror uses only fixed-width ctypes types. `c_ulong` is 4 bytes on Windows
   and 8 on Linux, so a mirror written with it passes every runtime size check
   here and corrupts every record on the LP64 target; the AST guard catches that
   at the source, where the runtime cannot.
6. The NumPy dtypes in `wtpy/WtDataDefs.py` describe exactly the same bytes,
   including the field-order contract that `np.frombuffer` relies on.
7. A sentinel written through ctypes is read back through NumPy at the same
   field, and vice versa, so two agreeing-but-wrong descriptions cannot pass.
8. `import wtpy` and the wrapper modules work with socket creation disabled, and
   the integration tree itself imports nothing that can reach the network.

## Native assertions (C++)

`native/abi_static_assert.cpp` includes the real `WTSStruct.h` and fails the
build on any size, alignment or offset drift. It is **verified** against
`v0.9.9` with g++ 13.3.0 (Ubuntu 24.04 under WSL2, x86-64 LP64):

```
WTSTickStruct   size=512
WTSBarStruct    size=88
WTSOrdQueStruct size=280 volumes@80 qsize@76
WTSOrdDtlStruct size=96 index@64 price@72
WTSTransStruct  size=112 index@64 price@80 askorder@96 bidorder@104
ABI static_assert suite: OK
```

On this Windows host there is no native compiler, so the script falls back to
`wsl.exe -d Ubuntu`. A Python child process cannot start WSL here
(`Wsl/E_ACCESSDENIED`), which is why `test_abi_static_assert_runs.py` skips;
the shell entry point runs it successfully, and a Linux CI job compiles natively.
The script never reports success without a compiler: it exits 3 and prints
"NOT compiler-verified".

## Boundaries

- These tests do not load the native libraries (the host is Windows; the
  libraries are Linux ELF). Loading, symbol export checks and an engine smoke test
  belong on a Linux host (ryzen or the Docker image).
- They do not run a backtest, a data download, a WebSocket push or an optimizer
  child process; those are separate acceptance layers listed in
  `docs/python-3.14-upgrade-validation.md`.
- Whole-repository acceptance is intentionally not wired here: this tree must
  stay fast enough to run on every change, and it must never depend on another
  agent's in-flight edit.

## Changing the golden file

Only re-derive it together with a native rebuild: pick the WonderTrader tag that
the new `.so` files report, re-run the C++ harness, update the JSON and the
provenance commit in the same change. Never edit offsets to make a test pass.
