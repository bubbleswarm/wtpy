#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Runtime self-check for the wtpy container image.

This script is the image's default command (see the Dockerfile CMD) and is
also run manually after a build:

    docker compose run --rm --no-deps monitor
        /opt/wtpy/src/deploy/docker/verify_runtime.py

It validates the *runtime* only and never connects to a quote, trading or data
counter. Checks, in order:

1. CPython 3.14 and 64-bit little-endian ctypes layout (LP64 on Linux).
2. The pinned build toolchain: pip 26.3 / setuptools 84.2.1 / wheel 0.48.0.
3. Production dependency pins: pip check plus every name==version entry in the
   packaged constraints.txt compared against installed distributions, and the
   exact pins declared by the installed wtpy metadata.
4. NumPy / pandas C ABI: both import, pandas compiled extensions are present,
   its declared numpy requirement is satisfied, the shared objects load with
   RTLD_NOW, and a numpy<->pandas roundtrip computes. The ctypes structs and
   numpy record dtypes are cross-checked against tests/abi/abi_spec.py
   (header-derived single source of truth: pack 8, sizeof, every offset). That
   cross-check is required: a missing spec fails the self-check.
5. Packaged static assets exist, every named-volume state directory carries a
   chowned .keep marker and accepts a real write as the runtime uid, and the
   ctypes porters load through ctypes.CDLL with RTLD_NOW and report a version.
6. Every packaged Linux .so passes ldd with no 'not found' entry.
7. The live / backtest / datakit / data-service engines can each be
   instantiated. Every engine runs in its own child interpreter because the
   native porters register a process-global spdlog logger named "root": a second
   engine in the same process aborts. A child abort (SIGABRT), crash, non-zero
   exit or timeout fails the self-check.

Known limitation kept explicit: the two bundled legacy USTP adapters still need
libssl.so.10 / libcrypto.so.10, an ABI bookworm does not ship. They are
reported under legacy_ustp_adapters_unavailable and are *not* exempted from
any other check; any other native library with missing dependencies still
fails this self-check.

The eltdx block is additive. Images built from Dockerfile.eltdx must additionally
prove the frozen eltdx version pin, the native import, every soname the extension
declares and a clean pip closure; an image without eltdx reports nothing extra, so
the baseline output and exit status are unchanged.
"""

import ctypes
import importlib
import importlib.machinery
import importlib.metadata
import importlib.util
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy
import pandas
import wtpy
from wtpy import EngineType, WtBtEngine, WtDtEngine, WtDtServo, WtEngine

PYTHON_REQUIRED = (3, 14)
BUILD_TOOL_PINS = {"pip": "26.3", "setuptools": "84.2.1", "wheel": "0.48.0"}
#: eltdx pin mirrored from wtpy/apps/EltdxCommon.ELTDX_VERSION_PIN (the review suite
#: asserts both stay equal). It is duplicated instead of imported so the self-check can
#: decide "is eltdx installed?" before any wtpy import, which keeps the baseline report
#: and exit status identical on an image that never installs eltdx.
ELTDX_VERSION_PIN = "3.3.7"
PORTER_LIBRARIES = (
    "libWtPorter.so",
    "libWtDtPorter.so",
    "libWtBtPorter.so",
    "libWtDtServo.so",
)
REQUIRED_ASSETS = (
    "wrapper/linux/libWtPorter.so",
    "wrapper/linux/libWtDtPorter.so",
    "wrapper/linux/libWtBtPorter.so",
    "monitor/static/console/index.html",
    "monitor/static/mobile/index.html",
)
LEGACY_USTP_LIBRARIES = {
    "parsers/libUSTPmduserapiAF.so",
    "traders/libUSTPtraderapiAF.so",
}
LEGACY_USTP_MISSING = {"libcrypto.so.10", "libssl.so.10"}

PACKAGE_DIR = Path(wtpy.__file__).resolve().parent
NATIVE_ROOT = PACKAGE_DIR / "wrapper" / "linux"
CONSTRAINTS_CANDIDATES = (
    Path(__file__).resolve().parent / "constraints.txt",
    Path("/tmp/wtpy-constraints.txt"),
)
#: tests/abi/abi_spec.py is the header-derived single source of truth for the
#: core struct layouts. It ships with "COPY . ." but is optional at runtime:
#: when a build drops it the cross-check reports "unavailable" instead of
#: failing, so tests/abi still has to run in CI.
ABI_SPEC_CANDIDATES = (
    Path(__file__).resolve().parents[2] / "tests" / "abi" / "abi_spec.py",
    Path.cwd() / "tests" / "abi" / "abi_spec.py",
)
ABI_SPEC_STRUCTS = (
    "WTSTickStruct",
    "WTSBarStruct",
    "WTSTransStruct",
    "WTSOrdQueStruct",
    "WTSOrdDtlStruct",
)
#: Engine log profiles shipped inside the image. check_engines resolves these
#: against the source tree, and the review suite proves they exist in the build
#: context, so the native porters never open a missing relative path.
ENGINE_LOG_PROFILE = "deploy/docker/config/cta/logcfg.yaml"
ENGINE_BT_LOG_PROFILE = "demos/cta_fut_bt/logcfgbt.yaml"
#: Engine probes run in a child interpreter: the native porters register a
#: process-global spdlog logger named "root", so a second engine in the same
#: interpreter aborts the whole self-check.
ENGINE_PROBE_FLAG = "--engine-probe"
ENGINE_PROBE_TIMEOUT = 180
#: Writable directories that compose.yaml mounts as named volumes. Each one is
#: seeded with a chowned .keep marker in the Dockerfile so Docker copies the
#: image ownership into a fresh volume.
STATE_DIRECTORIES = (
    "/var/lib/wtpy/monitor",
    "/var/lib/wtpy/deploy",
    "/var/lib/wtpy/datakit",
    "/var/lib/wtpy/cta",
    "/var/lib/wtpy/run",
    "/var/lib/wtpy/storage",
)


def _installed_version(name):
    try:
        return importlib.metadata.version(name)
    except importlib.metadata.PackageNotFoundError:
        return None


def check_python():
    if tuple(sys.version_info[:2]) != PYTHON_REQUIRED:
        raise RuntimeError(
            "expected CPython %s, running %s"
            % (".".join(map(str, PYTHON_REQUIRED)), platform.python_version())
        )
    if platform.python_implementation() != "CPython":
        raise RuntimeError(
            "expected CPython, running %s" % platform.python_implementation()
        )
    return {
        "python": platform.python_version(),
        "python_implementation": platform.python_implementation(),
        "python_required": ".".join(map(str, PYTHON_REQUIRED)),
    }


def check_ctypes_layout():
    pointer_bits = ctypes.sizeof(ctypes.c_void_p) * 8
    layout = {
        "pointer_bits": pointer_bits,
        "long_bytes": ctypes.sizeof(ctypes.c_long),
        "long_double_bytes": ctypes.sizeof(ctypes.c_longdouble),
        "wchar_bytes": ctypes.sizeof(ctypes.c_wchar),
        "byteorder": sys.byteorder,
    }
    if pointer_bits != 64:
        raise RuntimeError("expected 64-bit pointers, got %d bits" % pointer_bits)
    if sys.byteorder != "little":
        raise RuntimeError("expected little-endian runtime, got %s" % sys.byteorder)
    if os.name == "posix":
        # The image is Linux x86-64 only; assert the ELF LP64 data model.
        if layout["long_bytes"] != 8:
            raise RuntimeError(
                "expected 8-byte c_long on ELF LP64, got %d" % layout["long_bytes"]
            )
        if layout["long_double_bytes"] != 16:
            raise RuntimeError(
                "expected 16-byte c_longdouble on x86-64, got %d"
                % layout["long_double_bytes"]
            )
    return layout


def check_build_tools():
    installed = {name: _installed_version(name) for name in BUILD_TOOL_PINS}
    mismatched = {
        name: {"expected": expected, "installed": installed[name]}
        for name, expected in BUILD_TOOL_PINS.items()
        if installed[name] != expected
    }
    if mismatched:
        raise RuntimeError(
            "build toolchain does not match the pinned versions:\n"
            + json.dumps(mismatched, ensure_ascii=False, indent=2)
        )
    return installed


def _read_constraint_pins():
    for candidate in CONSTRAINTS_CANDIDATES:
        if candidate.is_file():
            pins = {}
            for line in candidate.read_text(encoding="utf-8").splitlines():
                line = line.split("#", 1)[0].strip()
                if not line:
                    continue
                match = re.fullmatch(r"([A-Za-z0-9._-]+)==([^\s,;]+)", line)
                if match is None:
                    raise RuntimeError(
                        "unexpected constraints entry in %s: %r" % (candidate, line)
                    )
                pins[match.group(1).lower()] = match.group(2)
            if not pins:
                raise RuntimeError("constraints file %s contains no pins" % candidate)
            return candidate, pins
    raise RuntimeError(
        "constraints file not found; looked for %s"
        % ", ".join(str(path) for path in CONSTRAINTS_CANDIDATES)
    )


def _require_pins(source, pins):
    mismatched = {}
    for name, expected in sorted(pins.items()):
        actual = _installed_version(name)
        if actual != expected:
            mismatched[name] = {"expected": expected, "installed": actual}
    if mismatched:
        raise RuntimeError(
            "%s pins are not satisfied by the installed distributions:\n%s"
            % (source, json.dumps(mismatched, ensure_ascii=False, indent=2))
        )
    return len(pins)


def check_dependencies():
    pip_check = subprocess.run(
        [sys.executable, "-m", "pip", "check"],
        capture_output=True,
        text=True,
    )
    pip_output = (pip_check.stdout + pip_check.stderr).strip()
    if pip_check.returncode != 0 or "No broken requirements found" not in pip_output:
        raise RuntimeError(
            "pip check reported broken requirements (exit %d):\n%s"
            % (pip_check.returncode, pip_output)
        )

    constraints_path, constraints_pins = _read_constraint_pins()
    constraints_count = _require_pins("constraints.txt", constraints_pins)

    wtpy_pins = {}
    for requirement in importlib.metadata.requires("wtpy") or []:
        if ";" in requirement:
            continue
        match = re.fullmatch(r"([A-Za-z0-9._-]+)==([^\s,;]+)", requirement.strip())
        if match is not None:
            wtpy_pins[match.group(1).lower()] = match.group(2)
    if not wtpy_pins:
        raise RuntimeError("installed wtpy metadata declares no pinned requirements")
    wtpy_count = _require_pins("wtpy metadata", wtpy_pins)
    try:
        metadata_path = str(importlib.metadata.distribution("wtpy")._path)
    except Exception:  # diagnostics only; the stub in the review suite has no distribution()
        metadata_path = "unknown"

    return {
        "pip_check": "ok",
        "constraints_file": str(constraints_path),
        "constraints_pins_verified": constraints_count,
        "wtpy_metadata_pins_verified": wtpy_count,
        "wtpy_metadata_path": metadata_path,
        "versions": dict(sorted(constraints_pins.items())),
    }


def _eltdx_ldd_report(library):
    result = subprocess.run(["ldd", str(library)], capture_output=True, text=True)
    output = (result.stdout + result.stderr).strip()
    missing = set(re.findall(r"^\s*(\S+)\s+=>\s+not found", output, re.MULTILINE))
    return result.returncode, output, missing


def check_eltdx():
    """Verify the eltdx wheel offline; return None when eltdx is not installed.

    The baseline image never installs eltdx, so returning None keeps its report and
    exit status identical to a build without this check. When the wheel is present
    this proves the frozen version pin, the native import, every soname the extension
    needs and a clean pip closure -- without touching the network.
    """
    try:
        distribution = importlib.metadata.distribution("eltdx")
    except importlib.metadata.PackageNotFoundError:
        return None

    version = distribution.version
    if version != ELTDX_VERSION_PIN:
        raise RuntimeError(
            "eltdx %s does not match the frozen pin %s; rebuild the eltdx image "
            "(Dockerfile.eltdx) instead of upgrading inside the container"
            % (version, ELTDX_VERSION_PIN)
        )
    try:
        module = importlib.import_module("eltdx")
    except Exception as exc:
        raise RuntimeError(
            "eltdx %s is installed but does not import: %r" % (version, exc)
        )

    module_root = Path(getattr(module, "__file__", "") or "").resolve().parent
    native_libraries = (
        sorted(path for path in module_root.rglob("*.so") if path.is_file())
        if module_root.is_dir()
        else []
    )
    if not native_libraries:
        raise RuntimeError(
            "eltdx %s ships no native extension under %s; this is not the manylinux "
            "wheel the image expects" % (version, module_root)
        )
    if shutil.which("ldd") is None:
        raise RuntimeError(
            "ldd is not available in the image; cannot verify the eltdx extension"
        )

    failures = {}
    for library in native_libraries:
        returncode, output, missing = _eltdx_ldd_report(library)
        if returncode != 0 or missing or "not found" in output:
            failures[library.name] = {"missing": sorted(missing), "ldd": output}
    if failures:
        raise RuntimeError(
            "eltdx native dependency failures: "
            + json.dumps(failures, ensure_ascii=False, indent=2)
        )

    completed = subprocess.run(
        [sys.executable, "-m", "pip", "check"], capture_output=True, text=True
    )
    if completed.returncode != 0:
        raise RuntimeError(
            "pip check fails with eltdx installed: "
            + (completed.stdout + completed.stderr).strip()
        )

    return {
        "version": version,
        "version_pin": ELTDX_VERSION_PIN,
        "module": str(module_root),
        "native_libraries": [path.name for path in native_libraries],
        "pip_check": "ok",
    }


def _pandas_numpy_requirement():
    for requirement in importlib.metadata.requires("pandas") or []:
        stripped = requirement.split(";", 1)[0].strip()
        match = re.fullmatch(r"numpy\s*(.*)", stripped)
        if match is not None:
            return match.group(1).strip() or "(any)"
    return None


def check_numpy_pandas_abi():
    from packaging.specifiers import SpecifierSet
    from packaging.version import Version

    numpy_spec = _pandas_numpy_requirement()
    if numpy_spec is None:
        raise RuntimeError("installed pandas metadata declares no numpy requirement")
    if numpy_spec not in ("(any)", ""):
        specifier = SpecifierSet(numpy_spec)
        if Version(numpy.__version__) not in specifier:
            raise RuntimeError(
                "numpy %s does not satisfy the requirement pandas was built "
                "against (%s); the C ABI pair is inconsistent"
                % (numpy.__version__, numpy_spec)
            )

    pandas_dir = Path(pandas.__file__).resolve().parent
    extensions = set()
    for suffix in importlib.machinery.EXTENSION_SUFFIXES:
        extensions.update(pandas_dir.rglob("*" + suffix))
    compiled = sorted(extensions)
    if len(compiled) < 5:
        raise RuntimeError(
            "expected pandas compiled extensions under %s, found %d"
            % (pandas_dir, len(compiled))
        )

    load_mode = getattr(os, "RTLD_NOW", ctypes.DEFAULT_MODE)
    loaded = []
    for module_name in ("numpy._core._multiarray_umath", "pandas._libs.lib"):
        module = sys.modules.get(module_name)
        if module is None:
            module = importlib.import_module(module_name)
        module_path = getattr(module, "__file__", None)
        if not module_path or not module_path.endswith(
            tuple(importlib.machinery.EXTENSION_SUFFIXES)
        ):
            raise RuntimeError("%s is not a compiled extension module" % module_name)
        ctypes.CDLL(module_path, mode=load_mode)
        loaded.append(module_name)

    frame = pandas.DataFrame(
        {
            "k": numpy.array([0, 0, 1, 1], dtype="int64"),
            "v": numpy.array([1.5, 2.5, 3.5, 4.5], dtype="float64"),
        }
    )
    sums = frame.groupby("k")["v"].sum().to_numpy()
    if not numpy.allclose(sums, numpy.array([4.0, 8.0], dtype="float64")):
        raise RuntimeError("pandas groupby produced %r instead of [4.0, 8.0]" % (sums,))
    dot = float(numpy.dot(numpy.array([1.0, 2.0]), numpy.array([3.0, 4.0])))
    if abs(dot - 11.0) > 1e-12:
        raise RuntimeError("numpy.dot produced %r instead of 11.0" % (dot,))
    if frame["v"].dtype.kind != "f" or frame["k"].dtype.itemsize != 8:
        raise RuntimeError("unexpected numpy dtype interop: %r" % (frame.dtypes.to_dict(),))

    return {
        "numpy": numpy.__version__,
        "pandas": pandas.__version__,
        "pandas_numpy_requirement": numpy_spec,
        "pandas_compiled_extensions": len(compiled),
        "cdll_rtld_now_loaded": loaded,
        "numpy_pandas_roundtrip": "ok",
    }


def _find_abi_spec():
    for candidate in ABI_SPEC_CANDIDATES:
        if candidate.is_file():
            return candidate
    return None


def check_struct_layouts():
    """Cross-check ctypes structs and numpy dtypes against tests/abi/abi_spec.py.

    The spec pins pack 8, the per-struct sizeof and every field offset that the
    native headers imply, so a layout regression (late _pack_ assignment, an
    align=True dtype, a widened enum field) fails the image self-check.
    """
    spec_path = _find_abi_spec()
    if spec_path is None:
        return {
            "status": "unavailable",
            "detail": "tests/abi/abi_spec.py not shipped in this image",
        }

    module_spec = importlib.util.spec_from_file_location("wtpy_abi_spec", spec_path)
    if module_spec is None or module_spec.loader is None:
        raise RuntimeError("cannot load ABI spec from %s" % spec_path)
    abi = importlib.util.module_from_spec(module_spec)
    module_spec.loader.exec_module(abi)

    import wtpy.WtCoreDefs as wt_core_defs
    import wtpy.WtDataDefs as wt_data_defs

    problems = []
    verified_fields = 0
    for name in ABI_SPEC_STRUCTS:
        info = abi.STRUCTS.get(name)
        if info is None:
            problems.append("%s is not described by %s" % (name, spec_path))
            continue
        struct = getattr(wt_core_defs, name, None)
        if struct is None:
            problems.append("%s missing from wtpy.WtCoreDefs" % name)
            continue
        if getattr(struct, "_pack_", None) != abi.PACK:
            problems.append(
                "%s: _pack_ is %r, expected %d"
                % (name, getattr(struct, "_pack_", None), abi.PACK)
            )
        struct_size = ctypes.sizeof(struct)
        if struct_size != info["size"]:
            problems.append(
                "%s: ctypes sizeof %d, spec %d" % (name, struct_size, info["size"])
            )

        dtype = getattr(wt_data_defs, info["dtype"], None)
        if dtype is None:
            problems.append("%s: numpy dtype %s missing" % (name, info["dtype"]))
            continue
        if dtype.itemsize != info["size"]:
            problems.append(
                "%s: numpy itemsize %d, spec %d" % (name, dtype.itemsize, info["size"])
            )
        expected_names = tuple(field[1] for field in info["fields"])
        if tuple(dtype.names or ()) != expected_names:
            problems.append("%s: numpy field names/order differ from the spec" % name)

        for c_name, np_name, kind, offset in info["fields"]:
            verified_fields += 1
            descriptor = getattr(struct, c_name, None)
            if descriptor is None:
                problems.append("%s.%s: missing ctypes field" % (name, c_name))
            else:
                if descriptor.offset != offset:
                    problems.append(
                        "%s.%s: ctypes offset %d, spec %d"
                        % (name, c_name, descriptor.offset, offset)
                    )
                if descriptor.size != abi.width_of(kind):
                    problems.append(
                        "%s.%s: ctypes width %d, spec %d"
                        % (name, c_name, descriptor.size, abi.width_of(kind))
                    )
            if dtype.names is None or np_name not in dtype.names:
                problems.append("%s.%s: missing numpy field" % (name, np_name))
            elif dtype.fields[np_name][1] != offset:
                problems.append(
                    "%s.%s: numpy offset %d, spec %d"
                    % (name, np_name, dtype.fields[np_name][1], offset)
                )

    if problems:
        raise RuntimeError(
            "ctypes/numpy struct layout does not match tests/abi/abi_spec.py:\n  "
            + "\n  ".join(problems)
        )
    return {
        "status": "ok",
        "spec": str(spec_path),
        "pack": abi.PACK,
        "structs": list(ABI_SPEC_STRUCTS),
        "fields_verified": verified_fields,
    }


def check_ctypes_porters():
    versions = {}
    libraries = []
    mode = getattr(os, "RTLD_NOW", ctypes.DEFAULT_MODE)
    mode |= getattr(os, "RTLD_LOCAL", 0)
    for name in PORTER_LIBRARIES:
        path = NATIVE_ROOT / name
        if not path.is_file():
            raise RuntimeError("missing native porter library: %s" % path)
        library = ctypes.CDLL(str(path), mode=mode)
        library.get_version.restype = ctypes.c_char_p
        library.get_version.argtypes = []
        raw_version = library.get_version()
        if not raw_version:
            raise RuntimeError("%s returned an empty version string" % name)
        libraries.append(library)
        versions[name] = raw_version.decode("utf-8", "replace")
    return versions


def check_assets():
    missing = [
        relative
        for relative in REQUIRED_ASSETS
        if not (PACKAGE_DIR / relative).is_file()
    ]
    if missing:
        raise RuntimeError("missing packaged runtime assets: %s" % missing)


def check_native_libraries():
    if shutil.which("ldd") is None:
        raise RuntimeError("ldd is not available in the image; cannot verify .so deps")

    native_libraries = sorted(NATIVE_ROOT.rglob("*.so"))
    if not native_libraries:
        raise RuntimeError("no Linux native libraries found under %s" % NATIVE_ROOT)

    link_failures = {}
    legacy_ustp_unavailable = {}
    for library in native_libraries:
        relative_name = library.relative_to(NATIVE_ROOT).as_posix()
        result = subprocess.run(["ldd", str(library)], capture_output=True, text=True)
        output = (result.stdout + result.stderr).strip()
        missing_dependencies = set(
            re.findall(r"^\s*(\S+)\s+=>\s+not found", output, re.MULTILINE)
        )
        is_known_legacy_ustp = (
            relative_name in LEGACY_USTP_LIBRARIES
            and result.returncode == 0
            and missing_dependencies == LEGACY_USTP_MISSING
        )
        if is_known_legacy_ustp:
            legacy_ustp_unavailable[relative_name] = sorted(missing_dependencies)
        elif result.returncode != 0 or missing_dependencies or "not found" in output:
            link_failures[relative_name] = output
    if link_failures:
        raise RuntimeError(
            "native library dependency failures:\n"
            + json.dumps(link_failures, ensure_ascii=False, indent=2)
        )
    return len(native_libraries), legacy_ustp_unavailable


def check_state_directories():
    """Fail unless every named-volume mount point is writable by the runtime uid.

    Docker skips the ownership copy when the image directory is empty, which
    leaves a fresh named volume root-owned and the service unable to write. The
    Dockerfile therefore seeds a chowned .keep marker per directory; this check
    probes the marker and performs a real write, so a stale root-owned volume
    from an older image fails loudly instead of silently breaking the service.
    """
    uid = os.getuid() if hasattr(os, "getuid") else None
    verified = {}
    for directory in STATE_DIRECTORIES:
        path = Path(directory)
        if not path.is_dir():
            raise RuntimeError("state directory %s is missing from the image" % path)
        marker = path / ".keep"
        if not marker.is_file():
            raise RuntimeError(
                "state directory %s carries no .keep marker, so a fresh named "
                "volume would stay root-owned" % path
            )
        if uid is not None and marker.stat().st_uid != uid:
            raise RuntimeError(
                "%s is owned by uid %d while the runtime uid is %d"
                % (marker, marker.stat().st_uid, uid)
            )
        probe = None
        try:
            handle, probe_name = tempfile.mkstemp(prefix=".write-probe-", dir=str(path))
            os.close(handle)
            probe = Path(probe_name)
        except OSError as exc:
            raise RuntimeError(
                "state directory %s is not writable by uid %s: %s" % (path, uid, exc)
            )
        finally:
            if probe is not None:
                try:
                    probe.unlink()
                except OSError:
                    pass
        verified[directory] = "writable"
    return verified


def _engine_probe_command(name, spec, result_path):
    return [
        sys.executable,
        str(Path(__file__).resolve()),
        ENGINE_PROBE_FLAG,
        name,
        json.dumps(spec, sort_keys=True),
        str(result_path),
    ]


def _run_engine_probe(name, spec):
    """Run one engine probe in a fresh interpreter and enforce its exit status."""
    workdir = Path(tempfile.mkdtemp(prefix="wtpy-engine-probe-"))
    result_path = workdir / "result.json"
    try:
        completed = subprocess.run(
            _engine_probe_command(name, spec, result_path),
            capture_output=True,
            text=True,
            timeout=ENGINE_PROBE_TIMEOUT,
        )
    except subprocess.TimeoutExpired:
        shutil.rmtree(str(workdir), ignore_errors=True)
        raise RuntimeError(
            "engine probe %r timed out after %d s; the child interpreter was killed"
            % (name, ENGINE_PROBE_TIMEOUT)
        )

    payload = None
    if result_path.is_file():
        try:
            payload = json.loads(result_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            payload = None
    shutil.rmtree(str(workdir), ignore_errors=True)

    if completed.returncode != 0:
        if completed.returncode < 0:
            detail = "killed by signal %d (native abort)" % abs(completed.returncode)
        else:
            detail = "exit code %d" % completed.returncode
        output = ((completed.stderr or "") + (completed.stdout or "")).strip()
        tail = "\n".join(output.splitlines()[-8:])
        raise RuntimeError("engine probe %r failed with %s\n%s" % (name, detail, tail))
    if not isinstance(payload, dict) or payload.get("status") != "ok":
        raise RuntimeError(
            "engine probe %r exited 0 but reported no success payload: %r"
            % (name, payload)
        )
    return payload


def _engine_probe_main(argv):
    """Child entry point: build exactly one engine, release it, report on stdout."""
    if len(argv) != 3:
        raise SystemExit(
            "usage: %s %s ENGINE SPEC_JSON RESULT_PATH"
            % (sys.argv[0], ENGINE_PROBE_FLAG)
        )
    name, spec_json, result_path = argv[0], argv[1], Path(argv[2])
    spec = json.loads(spec_json)
    source_root = Path(__file__).resolve().parents[2]
    output_root = Path(tempfile.mkdtemp(prefix="wtpy-engine-"))
    previous_cwd = os.getcwd()
    try:
        factories = {
            "WtEngine": WtEngine,
            "WtBtEngine": WtBtEngine,
            "WtDtEngine": WtDtEngine,
            "WtDtServo": WtDtServo,
        }
        factory = factories[spec["factory"]]
        args = [getattr(EngineType, argument) for argument in spec.get("args", [])]
        kwargs = dict(spec.get("kwargs") or {})
        for key in ("genDir", "outDir"):
            if key in kwargs:
                kwargs[key] = str(output_root / kwargs[key])
        os.chdir(str(source_root))
        engine = factory(*args, **kwargs)
        released = False
        for method in ("release", "release_backtest", "stop_backtest"):
            release = getattr(engine, method, None)
            if callable(release):
                release()
                released = True
                break
        payload = {
            "status": "ok",
            "engine": name,
            "factory": spec["factory"],
            "released": released,
            "pid": os.getpid(),
        }
        result_path.write_text(json.dumps(payload), encoding="utf-8")
    finally:
        os.chdir(previous_cwd)
        shutil.rmtree(str(output_root), ignore_errors=True)


def check_engines():
    """Instantiate every engine, one fresh child interpreter per engine.

    WonderTrader's native logger creates a process-global spdlog logger named
    "root"; a second engine in the same interpreter aborts with
    "logger with name 'root' already exists" before the check can finish. Each
    probe therefore runs in its own interpreter and the parent only aggregates
    exit codes, so an abort, a crash or a hang is reported as a failure instead
    of being mistaken for success.

    The logCfg literals stay repo-relative so the review suite can prove the
    profiles ship inside the build context; the child resolves them against the
    source tree and writes generated/backtest output into a temp directory it
    removes before exiting.
    """
    source_root = Path(__file__).resolve().parents[2]
    for profile in (ENGINE_LOG_PROFILE, ENGINE_BT_LOG_PROFILE):
        if not (source_root / profile).is_file():
            raise RuntimeError(
                "engine log profile is missing from the image: %s" % profile
            )

    specs = {
        "live_engine": {
            "factory": "WtEngine",
            "args": ["ET_CTA"],
            "kwargs": dict(
                logCfg="deploy/docker/config/cta/logcfg.yaml",
                genDir="generated",
            ),
        },
        "backtest_engine": {
            "factory": "WtBtEngine",
            "args": ["ET_CTA"],
            "kwargs": dict(
                logCfg="demos/cta_fut_bt/logcfgbt.yaml",
                outDir="outputs",
            ),
        },
        "datakit_engine": {"factory": "WtDtEngine", "args": [], "kwargs": {}},
        "data_servo": {"factory": "WtDtServo", "args": [], "kwargs": {}},
    }
    results = {}
    for name, spec in specs.items():
        results[name] = _run_engine_probe(name, spec)
    return results


def main():
    python_report = check_python()
    layout = check_ctypes_layout()
    build_tools = check_build_tools()
    dependency_report = check_dependencies()
    eltdx_report = check_eltdx()
    abi_report = check_numpy_pandas_abi()
    struct_report = check_struct_layouts()
    if struct_report.get("status") != "ok":
        # The struct layouts are a required assertion, not an optional extra:
        # without the shipped spec the self-check would report success while
        # never verifying the ctypes/numpy ABI contract.
        raise RuntimeError(
            "required ABI struct layout verification is unavailable: %s"
            % struct_report.get("detail", struct_report)
        )
    check_assets()
    state_report = check_state_directories()
    porter_versions = check_ctypes_porters()
    native_count, legacy_ustp_unavailable = check_native_libraries()
    engines = check_engines()

    report = {
        "status": "ok",
        "wtpy": importlib.metadata.version("wtpy"),
        "package_dir": str(PACKAGE_DIR),
        "platform": platform.platform(),
        "machine": platform.machine(),
        "python": python_report["python"],
        "python_implementation": python_report["python_implementation"],
        "python_required": python_report["python_required"],
        "ctypes_layout": layout,
        "build_tools": build_tools,
        "dependencies": dependency_report,
        "numpy": abi_report["numpy"],
        "pandas": abi_report["pandas"],
        "numpy_pandas_abi": {
            key: value
            for key, value in abi_report.items()
            if key not in ("numpy", "pandas")
        },
        "struct_layouts": struct_report,
        "ctypes_porter_versions": porter_versions,
        "native_libraries_checked": native_count,
        "legacy_ustp_adapters_unavailable": legacy_ustp_unavailable,
        "state_directories": state_report,
        "native_engines_loaded": engines,
        "static_assets": "present",
    }
    if eltdx_report is not None:
        report["eltdx"] = eltdx_report
    if hasattr(os, "getuid"):
        report["uid"] = os.getuid()
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == ENGINE_PROBE_FLAG:
        _engine_probe_main(sys.argv[2:])
    else:
        main()
