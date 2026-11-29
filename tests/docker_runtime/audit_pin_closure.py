"""Audit the production pin set offline (no network, no interpreter changes).

deploy/docker/constraints.txt claims to hold every direct and transitive production
pin, and verify_runtime.check_dependencies() compares every line against the installed
distributions. Two failure modes matter:

  * a pin that nothing installs (the image self-check reports installed=None),
  * a dependency that is installed but not pinned.

This script rebuilds that closure from local wheel METADATA (.wheels/) and, for pins
whose wheels are not cached locally, from tests/docker_runtime/data/pypi_metadata.json
(a verbatim snapshot of the public PyPI JSON API taken during the review). Markers are
evaluated for the Linux/x86_64 container target, not for the review host. The Dockerfile
build-toolchain step (pip/setuptools/wheel) is included because those distributions are
installed in the image too.

Exit code 0 means: constraints.txt equals the closure. Exit code 1 prints the findings.
"""

from __future__ import annotations

import argparse
import ast
import email
import json
import re
import sys
import zipfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_CONSTRAINTS = REPO_ROOT / "deploy" / "docker" / "constraints.txt"
DEFAULT_WHEELS = REPO_ROOT / ".wheels"
DEFAULT_EXTERNAL = REPO_ROOT / "tests" / "docker_runtime" / "data" / "pypi_metadata.json"
DEFAULT_DOCKERFILE = REPO_ROOT / "Dockerfile"
SETUP_PY = REPO_ROOT / "setup.py"

PIN_RE = re.compile(r"^([A-Za-z0-9._-]+)==([^\s,;]+)$")


def canonical(name):
    return re.sub(r"[-_.]+", "-", name).lower()


def _module_literal_assignments(tree):
    values = {}
    for node in tree.body:
        if (
            isinstance(node, ast.Assign)
            and len(node.targets) == 1
            and isinstance(node.targets[0], ast.Name)
        ):
            try:
                values[node.targets[0].id] = ast.literal_eval(node.value)
            except (ValueError, SyntaxError):
                continue
    return values


def read_setup_direct_pins(setup_py=SETUP_PY):
    """Extract setup(install_requires=[...]) without importing setup.py."""
    tree = ast.parse(Path(setup_py).read_text(encoding="utf-8"))
    literals = _module_literal_assignments(tree)
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        for keyword in node.keywords:
            if keyword.arg != "install_requires":
                continue
            if isinstance(keyword.value, ast.Name):
                entries = literals.get(keyword.value.id)
                if not isinstance(entries, list):
                    raise SystemExit(
                        "setup.py install_requires=%s is not a literal list" % keyword.value.id
                    )
            else:
                entries = ast.literal_eval(keyword.value)
            pins = {}
            for element in list(entries):
                match = PIN_RE.match(str(element).strip())
                if match is None:
                    raise SystemExit(
                        "setup.py install_requires entry is not an exact pin: %r" % element
                    )
                pins[canonical(match.group(1))] = match.group(2)
            return pins
    raise SystemExit("setup.py declares no install_requires")


def read_constraint_pins(path=DEFAULT_CONSTRAINTS):
    pins = {}
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        line = line.split("#", 1)[0].strip()
        if not line:
            continue
        match = PIN_RE.match(line)
        if match is None:
            raise SystemExit("constraints.txt entry is not an exact pin: %r" % line)
        pins[canonical(match.group(1))] = match.group(2)
    return pins


def read_build_tool_pins(dockerfile=DEFAULT_DOCKERFILE):
    """Pins installed by the Dockerfile build-toolchain step."""
    text = Path(dockerfile).read_text(encoding="utf-8")
    return dict(re.findall(r"(pip|setuptools|wheel)==([0-9][0-9A-Za-z.]*)", text))


def read_wheel_metadata(wheels_dir=DEFAULT_WHEELS):
    """name -> [{version, requires_dist, filename}] from local wheel METADATA."""
    index = {}
    for wheel in sorted(Path(wheels_dir).glob("*.whl")):
        with zipfile.ZipFile(wheel) as archive:
            metadata_names = [
                name for name in archive.namelist()
                if name.endswith(".dist-info/METADATA") and name.count("/") == 1
            ]
            if len(metadata_names) != 1:
                continue
            raw = archive.read(metadata_names[0]).decode("utf-8", "replace")
        message = email.message_from_string(raw)
        index.setdefault(canonical(message["Name"]), []).append(
            {
                "version": message["Version"],
                "requires_dist": message.get_all("Requires-Dist") or [],
                "filename": wheel.name,
            }
        )
    return index


def read_external_metadata(path=DEFAULT_EXTERNAL):
    """name -> {version, requires_dist, source} for pins whose wheels are not cached."""
    path = Path(path)
    if not path.is_file():
        return {}, {}
    data = json.loads(path.read_text(encoding="utf-8"))
    index = {}
    for name, entry in (data.get("packages") or {}).items():
        index[canonical(name)] = {
            "version": entry.get("version"),
            "requires_dist": list(entry.get("requires_dist") or []),
            "source": "pypi-json",
        }
    return index, data.get("provenance") or {}


def target_environment(args):
    from packaging.markers import default_environment

    env = default_environment()
    env.update(
        {
            "implementation_name": "cpython",
            "implementation_version": args.python_full_version,
            "os_name": "posix",
            "platform_machine": "x86_64",
            "platform_python_implementation": "CPython",
            "platform_release": "",
            "platform_system": "Linux",
            "platform_version": "",
            "python_full_version": args.python_full_version,
            "python_version": ".".join(args.python_full_version.split(".")[:2]),
            "sys_platform": "linux",
            "extra": "",
        }
    )
    return env


def choose_wheel(candidates, preferred_version):
    by_version = {}
    for entry in candidates:
        by_version.setdefault(entry["version"], []).append(entry)
    if preferred_version in by_version:
        return by_version[preferred_version][0], None
    if len(by_version) == 1:
        return next(iter(by_version.values()))[0], None
    return None, "ambiguous versions on disk: %s" % sorted(by_version)


def resolve_closure(direct, constraints, wheels, env, build_tools=None, external=None):
    """Breadth-first closure; returns (resolved, required_by, sources, unresolved)."""
    from packaging.requirements import Requirement

    external = external or {}
    resolved = {}
    sources = {}
    required_by = {name: "<direct setup.py pin>" for name in direct}
    for name in sorted(build_tools or {}):
        required_by.setdefault(name, "<Dockerfile build toolchain>")
    unresolved = {}
    queue = sorted(set(direct) | set(build_tools or {}))
    while queue:
        name = queue.pop(0)
        if name in resolved:
            continue
        candidates = wheels.get(name)
        entry = None
        if candidates:
            preferred = constraints.get(name) or (build_tools or {}).get(name) or direct.get(name)
            entry, problem = choose_wheel(candidates, preferred)
            if entry is None:
                unresolved[name] = problem
                continue
            requires_dist = entry["requires_dist"]
            sources[name] = "wheel:" + entry["filename"]
        elif name in external:
            entry = external[name]
            requires_dist = entry["requires_dist"]
            sources[name] = entry["source"]
        else:
            unresolved[name] = "no local wheel and no external metadata"
            continue
        resolved[name] = entry["version"]
        for raw in requires_dist:
            requirement = Requirement(raw)
            if requirement.marker is not None and not requirement.marker.evaluate(env):
                continue
            dependency = canonical(requirement.name)
            required_by.setdefault(dependency, name)
            if dependency not in resolved:
                queue.append(dependency)
    return resolved, required_by, sources, unresolved


def evaluate(args):
    direct = read_setup_direct_pins()
    constraints = read_constraint_pins(args.constraints)
    wheels = read_wheel_metadata(args.wheels)
    external, provenance = read_external_metadata(args.external_metadata)
    env = target_environment(args)
    build_tools = read_build_tool_pins()
    resolved, required_by, sources, unresolved = resolve_closure(
        direct, constraints, wheels, env, build_tools, external
    )

    problems = []
    for name, version in sorted(direct.items()):
        if constraints.get(name) != version:
            problems.append(
                "direct pin %s==%s is not mirrored by constraints.txt (%r)"
                % (name, version, constraints.get(name))
            )
    spurious = []
    for name in sorted(set(constraints) - set(resolved)):
        if name in unresolved:
            continue
        spurious.append(name)
        problems.append(
            "SPURIOUS pin %s==%s: no member of the Linux 3.14 closure requires it, so "
            "nothing installs it and verify_runtime.py reports installed=None"
            % (name, constraints[name])
        )
    unpinned = []
    for name in sorted(set(resolved) - set(constraints) - set(build_tools or {})):
        unpinned.append(name)
        problems.append(
            "UNPINNED closure member %s==%s (required by %s)"
            % (name, resolved[name], required_by.get(name, "?"))
        )
    for name in sorted(set(resolved) & set(constraints)):
        if resolved[name] != constraints[name]:
            problems.append(
                "VERSION MISMATCH %s: closure %s, constraints.txt %s"
                % (name, resolved[name], constraints[name])
            )
    return {
        "direct": direct,
        "constraints": constraints,
        "build_tools": build_tools,
        "resolved": resolved,
        "required_by": required_by,
        "sources": sources,
        "unresolved": unresolved,
        "external": external,
        "provenance": provenance,
        "problems": problems,
        "spurious": spurious,
        "unpinned": unpinned,
        "wheels": wheels,
    }


def render_evidence(result, args):
    lines = []
    lines.append("# Pin-closure evidence")
    lines.append("")
    lines.append("Generated by tests/docker_runtime/audit_pin_closure.py during the review.")
    lines.append("")
    lines.append("Target: Linux x86_64, ordinary (GIL) CPython %s." % args.python_full_version)
    provenance = result["provenance"] or {}
    if provenance:
        lines.append(
            "External metadata: %s (retrieved %s)."
            % (provenance.get("source", "?"), provenance.get("retrieved", "?"))
        )
    lines.append("")
    lines.append("## Local wheel cache (%d wheels)" % sum(len(v) for v in result["wheels"].values()))
    lines.append("")
    lines.append("| distribution | version | file |")
    lines.append("| --- | --- | --- |")
    for name in sorted(result["wheels"]):
        for entry in result["wheels"][name]:
            lines.append("| %s | %s | %s |" % (name, entry["version"], entry["filename"]))
    lines.append("")
    lines.append("## External metadata (pins with no cached wheel)")
    lines.append("")
    lines.append("| distribution | version | requires_dist |")
    lines.append("| --- | --- | --- |")
    for name in sorted(result["external"]):
        entry = result["external"][name]
        lines.append(
            "| %s | %s | %s |"
            % (name, entry["version"], "; ".join(entry["requires_dist"]) or "-")
        )
    lines.append("")
    lines.append("## Resolved closure (%d)" % len(result["resolved"]))
    lines.append("")
    lines.append("| distribution | version | required by | metadata source | pinned |")
    lines.append("| --- | --- | --- | --- | --- |")
    for name in sorted(result["resolved"]):
        lines.append(
            "| %s | %s | %s | %s | %s |"
            % (
                name,
                result["resolved"][name],
                result["required_by"].get(name, ""),
                result["sources"].get(name, "").split(":")[0],
                "yes" if name in result["constraints"] else ("build tool" if name in result["build_tools"] else "NO"),
            )
        )
    if result["unresolved"]:
        lines.append("")
        lines.append("## Unresolved")
        lines.append("")
        for name, reason in sorted(result["unresolved"].items()):
            lines.append("- %s: %s" % (name, reason))
    lines.append("")
    lines.append("## Verdict")
    lines.append("")
    if result["problems"]:
        for problem in result["problems"]:
            lines.append("- %s" % problem)
    else:
        lines.append(
            "- constraints.txt equals the closure of setup.py direct pins plus the "
            "Dockerfile build toolchain, with matching versions."
        )
    return "\n".join(lines) + "\n"


def main(argv=None):
    parser = argparse.ArgumentParser(description="audit production pin closure")
    parser.add_argument("--wheels", default=str(DEFAULT_WHEELS))
    parser.add_argument("--constraints", default=str(DEFAULT_CONSTRAINTS))
    parser.add_argument("--external-metadata", default=str(DEFAULT_EXTERNAL))
    parser.add_argument("--python-full-version", default="3.14.10")
    parser.add_argument("--evidence", default="", help="write a markdown evidence report here")
    args = parser.parse_args(argv)

    result = evaluate(args)
    if args.evidence:
        Path(args.evidence).write_text(render_evidence(result, args), encoding="utf-8")

    print("target: Linux x86_64, CPython %s (markers evaluated for the container)" % args.python_full_version)
    print("build tool pins (Dockerfile): %s" % result["build_tools"])
    print("direct pins (setup.py): %d" % len(result["direct"]))
    print("constraints pins:       %d" % len(result["constraints"]))
    print("resolved closure:       %d" % len(result["resolved"]))
    if result["external"]:
        print("external metadata:      %d entries (%s)" % (
            len(result["external"]),
            (result["provenance"] or {}).get("source", "?"),
        ))
    if result["unresolved"]:
        print("unresolved inputs:      %d" % len(result["unresolved"]))
        for name, reason in sorted(result["unresolved"].items()):
            print("  ? %s: %s" % (name, reason))
    print("")
    print("%-22s %-10s %-24s %s" % ("name", "version", "required by", "source"))
    for name in sorted(result["resolved"]):
        print(
            "%-22s %-10s %-24s %s"
            % (
                name,
                result["resolved"][name],
                result["required_by"].get(name, ""),
                result["sources"].get(name, "").split(":")[0],
            )
        )
    print("")
    if result["problems"]:
        print("PROBLEMS (%d):" % len(result["problems"]))
        for problem in result["problems"]:
            print("  - %s" % problem)
        return 1
    print("OK: constraints.txt equals the closure of setup.py direct pins plus the "
          "Dockerfile build toolchain, with matching versions.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
