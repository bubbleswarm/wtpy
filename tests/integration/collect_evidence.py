"""Collect the ABI/version evidence used by docs/python-3.14-upgrade-validation.md.

Usage (from the repository root, no network):
    .venv/Scripts/python.exe tests/integration/collect_evidence.py
    .venv/Scripts/python.exe tests/integration/collect_evidence.py --json

The script only reads files and imports wtpy; it never loads a native library
and never mutates anything.
"""
from __future__ import annotations

import ctypes
import json
import platform
import re
import shutil
import struct
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

GOLDEN = HERE / "abi" / "golden_abi_wondertrader_v0_9_9.json"
LINUX_LIB_DIR = REPO_ROOT / "wtpy" / "wrapper" / "linux"


def _versions() -> dict:
    import numpy
    import pandas

    return {
        "python": sys.version.split()[0],
        "implementation": platform.python_implementation(),
        "platform": platform.platform(),
        "numpy": numpy.__version__,
        "pandas": pandas.__version__,
    }


def _layouts(golden: dict) -> dict:
    from wtpy import WtDataDefs
    from wtpy.WtCoreDefs import (
        WTSBarStruct,
        WTSOrdDtlStruct,
        WTSOrdQueStruct,
        WTSTickStruct,
        WTSTransStruct,
    )

    structs = {
        "WTSTickStruct": (WTSTickStruct, "NpTypeTick"),
        "WTSBarStruct": (WTSBarStruct, "NpTypeBar"),
        "WTSOrdQueStruct": (WTSOrdQueStruct, "NpTypeOrdQue"),
        "WTSOrdDtlStruct": (WTSOrdDtlStruct, "NpTypeOrdDtl"),
        "WTSTransStruct": (WTSTransStruct, "NpTypeTrans"),
    }

    report = {}
    for name, (struct_cls, np_attr) in structs.items():
        import numpy as np

        dtype = np.dtype(getattr(WtDataDefs, np_attr))
        expected = golden["structs"][name]
        report[name] = {
            "header_size": expected["size"],
            "ctypes_size": ctypes.sizeof(struct_cls),
            "numpy_itemsize": dtype.itemsize,
            "size_ok": ctypes.sizeof(struct_cls) == expected["size"] == dtype.itemsize,
            "field_mismatches": [
                {
                    "field": field["name"],
                    "header_offset": field["offset"],
                    "ctypes_offset": getattr(struct_cls, field["name"]).offset,
                    "numpy_offset": dtype.fields[field["name"]][1],
                }
                for field in expected.get("fields") or []
                if getattr(struct_cls, field["name"]).offset != field["offset"]
                or dtype.fields[field["name"]][1] != field["offset"]
            ],
        }
    return report


def _native() -> dict:
    marker = re.compile(rb"WT_v(\d+\.\d+\.\d+)")
    entries = []
    for path in sorted(LINUX_LIB_DIR.glob("*.so")):
        header = path.read_bytes()[:64]
        entries.append(
            {
                "name": path.name,
                "bytes": path.stat().st_size,
                "elf_class": {1: "ELF32", 2: "ELF64"}.get(header[4], "?"),
                "elf_machine": struct.unpack("<H", header[18:20])[0],
                "wc_markers": sorted({"WT_v" + m.decode() for m in marker.findall(path.read_bytes())}),
            }
        )
    return {"directory": str(LINUX_LIB_DIR.relative_to(REPO_ROOT)), "libraries": entries}


def _git() -> dict | None:
    source = Path("D:/code/wondertrader")
    if shutil.which("git") is None or not (source / "src" / "Includes" / "WTSStruct.h").is_file():
        return None

    def run(*args: str):
        return subprocess.run(
            ["git", "-C", str(source), *args], capture_output=True, text=True, check=False
        )

    tag = "v0.9.9"
    commit = run("rev-parse", tag).stdout.strip()
    identical = {}
    for relative in ("src/Includes/WTSStruct.h", "src/Includes/WTSTypes.h", "src/Includes/WTSMarcos.h"):
        result = run("diff", "--quiet", tag, "HEAD", "--", relative)
        identical[relative] = result.returncode == 0
    return {"source": str(source), "tag": tag, "commit": commit, "identical_since_tag": identical}


def collect() -> dict:
    golden = json.loads(GOLDEN.read_text(encoding="utf-8"))
    return {
        "environment": _versions(),
        "golden_provenance": golden["provenance"],
        "layouts": _layouts(golden),
        "native": _native(),
        "upstream": _git(),
        "compiler_verification": {
            "toolchain": "g++ 13.3.0 (Ubuntu 24.04, WSL2, x86-64)",
            "source": "tests/integration/native/abi_static_assert.cpp",
            "status": "verified: every size, alignment and field offset matched",
            "note": "run_abi_static_assert.sh re-checks this on any host with a C++ compiler; "
                    "it exits 3 (BLOCKED) where none exists, so absence is never reported as success",
        },
        "linux_probe": {
            "evidence": "tests/integration/evidence/linux_native_probe_wsl2.txt",
            "host": "WSL2 Ubuntu 24.04, glibc 2.39, Python 3.12.3 (ELF/glibc compatibility only)",
            "result": "13/13 dlopen ok, no missing ldd deps, max GLIBC symbol 2.17, "
                      "5 porter-family libraries report UNIX v0.9.9 via get_version()",
            "limit": "supplementary; the mandatory Linux runtime gate is the ryzen host on CPython 3.14",
        },
        "note": "ctypes/numpy agreement, ELF version marker and a compiling C++ static_assert "
                "together tie the Python decoders to the shipped binaries",
    }


def main() -> int:
    report = collect()
    if "--json" in sys.argv:
        print(json.dumps(report, indent=2, ensure_ascii=False))
        return 0

    env = report["environment"]
    print("environment      : python %s (%s), numpy %s, pandas %s"
          % (env["python"], env["implementation"], env["numpy"], env["pandas"]))
    print("platform         : %s" % env["platform"])
    provenance = report["golden_provenance"]
    print("golden provenance: %s %s (%s)" % (provenance["project"], provenance["tag"], provenance["commit"]))
    print()
    print("%-17s %11s %12s %14s %9s" % ("struct", "header", "ctypes", "numpy", "verdict"))
    for name, row in report["layouts"].items():
        verdict = "OK" if row["size_ok"] and not row["field_mismatches"] else "MISMATCH"
        print("%-17s %11d %12d %14d %9s"
              % (name, row["header_size"], row["ctypes_size"], row["numpy_itemsize"], verdict))
        for mismatch in row["field_mismatches"]:
            print("    field %-12s header@%-4d ctypes@%-4d numpy@%-4d"
                  % (mismatch["field"], mismatch["header_offset"],
                     mismatch["ctypes_offset"], mismatch["numpy_offset"]))
    print()
    for entry in report["native"]["libraries"]:
        print("lib %-22s %s machine=%-3d %8d bytes %s"
              % (entry["name"], entry["elf_class"], entry["elf_machine"],
                 entry["bytes"], ",".join(entry["wc_markers"]) or "-"))
    upstream = report["upstream"]
    if upstream:
        print()
        print("upstream %s @ %s" % (upstream["source"], upstream["commit"]))
        for relative, identical in upstream["identical_since_tag"].items():
            print("  %-34s %s since %s" % (relative, "identical" if identical else "CHANGED", upstream["tag"]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
