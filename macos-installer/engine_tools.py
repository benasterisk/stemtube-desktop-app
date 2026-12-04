#!/usr/bin/env python3
"""Build-time helpers for the macOS engine (called by build-engine.sh).

Run with the ENGINE's own interpreter, so that sysconfig describes the
environment being packaged:

    engine/python/bin/python3 engine_tools.py lower-floor --target 11.0
    engine/python/bin/python3 engine_tools.py min-macos <engine_dir>
    engine/python/bin/python3 engine_tools.py stamp <engine_dir> --generation 1 ...

Standard library only.
"""

import argparse
import glob
import json
import os
import platform
import re
import subprocess
import sys
import sysconfig
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor

_TAG = re.compile(r"macosx_(\d+)_(\d+)_(\w+)$")


def _ver(text):
    parts = [int(p) for p in str(text).split(".")[:2]]
    return (parts[0], parts[1] if len(parts) > 1 else 0)


def _fmt(v):
    return f"{v[0]}.{v[1]}"


def _wheel_floor(wheel_file):
    """Lowest macOS a wheel accepts, from its Tag lines; None if not mac-specific."""
    floors = []
    with open(wheel_file, encoding="utf-8", errors="replace") as f:
        for line in f:
            if line.startswith("Tag:"):
                m = _TAG.search(line.strip())
                if m:
                    floors.append((int(m.group(1)), int(m.group(2))))
    return min(floors) if floors else None


def _installed():
    """[(name, version, floor)] for every platform-specific wheel installed."""
    site = sysconfig.get_paths()["purelib"]
    out = []
    for wheel in glob.glob(os.path.join(site, "*.dist-info", "WHEEL")):
        floor = _wheel_floor(wheel)
        if floor is None:
            continue
        name = version = None
        meta = os.path.join(os.path.dirname(wheel), "METADATA")
        with open(meta, encoding="utf-8", errors="replace") as f:
            for line in f:
                if line.startswith("Name:"):
                    name = line.split(":", 1)[1].strip()
                elif line.startswith("Version:"):
                    version = line.split(":", 1)[1].strip()
                if name and version:
                    break
        out.append((name, version, floor))
    return out


def lower_floor(args):
    """Swap wheels that need a newer macOS than `target` for an older-OS wheel
    of the SAME version, when the project publishes one.

    pip always takes the wheel built for the newest macOS the build machine
    runs (scipy: the macOS 14 "Accelerate" wheel on a macOS 15 builder), which
    would lock the engine out of older Macs for no reason. Versions do not
    change, so the dependency resolution done by setup_desktop.py stands.
    """
    target = _ver(args.target)
    arch = platform.machine()
    plat = f"macosx_{target[0]}_{target[1]}_{arch}"
    pyver = f"{sys.version_info.major}.{sys.version_info.minor}"
    swapped = 0
    for name, version, floor in sorted(_installed(), key=lambda r: r[2], reverse=True):
        if floor <= target:
            continue
        with tempfile.TemporaryDirectory(prefix="stemtube-floor-") as tmp:
            r = subprocess.run(
                [sys.executable, "-m", "pip", "download", f"{name}=={version}",
                 "--no-deps", "--only-binary=:all:", "--platform", plat,
                 "--python-version", pyver, "-d", tmp, "--quiet",
                 "--disable-pip-version-check"],
                capture_output=True, text=True)
            wheels = glob.glob(os.path.join(tmp, "*.whl"))
            if r.returncode != 0 or not wheels:
                print(f"  {name} {version}: needs macOS {_fmt(floor)}, "
                      f"no wheel for macOS {_fmt(target)} — kept")
                continue
            r = subprocess.run(
                [sys.executable, "-m", "pip", "install", "--force-reinstall",
                 "--no-deps", "--no-compile", "--quiet",
                 "--disable-pip-version-check", wheels[0]],
                capture_output=True, text=True)
            if r.returncode != 0:
                print(f"  {name} {version}: reinstall failed: {r.stderr[-300:]}")
                return 1
            print(f"  {name} {version}: macOS {_fmt(floor)} -> {os.path.basename(wheels[0])}")
            swapped += 1
    print(f"lower-floor: {swapped} wheel(s) swapped for macOS {_fmt(target)}")
    return 0


_MINOS = re.compile(r"cmd (LC_BUILD_VERSION|LC_VERSION_MIN_MACOSX)\b(.*?)(?=Load command|\Z)", re.S)


def _macho_minos(path):
    """Highest `minos` of the slices of a Mach-O file for this machine's
    architecture, or None when the file is not Mach-O."""
    try:
        out = subprocess.run(["otool", "-arch", platform.machine(), "-l", path],
                             capture_output=True, text=True, timeout=60).stdout
    except Exception:
        return None
    best = None
    for kind, body in _MINOS.findall(out):
        if kind == "LC_BUILD_VERSION" and not re.search(r"platform\s+(1|MACOS)\b", body):
            continue
        m = re.search(r"(?:minos|version)\s+(\d+)\.(\d+)", body)
        if m:
            v = (int(m.group(1)), int(m.group(2)))
            best = v if best is None or v > best else best
    return best


def measure_min_macos(engine_dir, verbose=True):
    """The macOS version the engine really needs: the highest deployment
    target among its binaries (measured, wheel tags can lie either way)."""
    candidates = []
    for root, _dirs, files in os.walk(engine_dir):
        for name in files:
            path = os.path.join(root, name)
            if os.path.islink(path):
                continue
            if name.endswith((".so", ".dylib")) or (
                    os.access(path, os.X_OK) and os.path.basename(root) == "bin"):
                candidates.append(path)
    with ThreadPoolExecutor(max_workers=os.cpu_count() or 4) as pool:
        results = list(zip(candidates, pool.map(_macho_minos, candidates)))
    found = [(v, p) for p, v in results if v]
    if not found:
        return None
    found.sort(reverse=True)
    top = found[0][0]
    if verbose:
        print(f"min-macos: {len(found)} Mach-O file(s) scanned, engine needs macOS {_fmt(top)}")
        shown = set()
        for v, p in found:
            rel = os.path.relpath(p, engine_dir)
            owner = rel.split("site-packages/")[-1].split("/")[0]
            if owner in shown:
                continue
            shown.add(owner)
            print(f"  {_fmt(v):<6} {rel}")
            if len(shown) >= 6:
                break
    return _fmt(top)


def min_macos(args):
    v = measure_min_macos(args.engine)
    return 0 if v else 1


def stamp(args):
    """Write the engine's identity: what the app shell and the in-app updater
    read to know which engine this is (see core/updater.py, _engine_info)."""
    engine = os.path.abspath(args.engine)
    floor = measure_min_macos(engine)
    if not floor:
        print("stamp: no Mach-O file found — is this an engine tree?")
        return 1
    version = "0"
    with open(os.path.join(engine, "app", "core", "config.py"), encoding="utf-8") as f:
        m = re.search(r'^APP_VERSION\s*=\s*["\']([^"\']+)', f.read(), re.M)
        if m:
            version = m.group(1)
    info = {
        "generation": args.generation,
        "version": version,
        "commit": args.commit,
        "commit_time": args.commit_time,
        "arch": platform.machine(),
        "min_macos": floor,
        "python": platform.python_version(),
        "built": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }
    with open(os.path.join(engine, "stemtube-engine.json"), "w", encoding="utf-8") as f:
        json.dump(info, f, indent=2)
        f.write("\n")
    # Same plain file as the Windows engine (src-tauri/src/main.rs).
    with open(os.path.join(engine, "ENGINE_GENERATION"), "w", encoding="utf-8") as f:
        f.write(f"{args.generation}\n")
    print("stamp:", json.dumps(info))
    return 0


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("lower-floor", help="prefer wheels built for an older macOS")
    p.add_argument("--target", default="11.0")
    p.set_defaults(func=lower_floor)

    p = sub.add_parser("min-macos", help="measure the macOS version an engine needs")
    p.add_argument("engine")
    p.set_defaults(func=min_macos)

    p = sub.add_parser("stamp", help="write stemtube-engine.json + ENGINE_GENERATION")
    p.add_argument("engine")
    p.add_argument("--generation", type=int, required=True)
    p.add_argument("--commit", required=True)
    p.add_argument("--commit-time", type=int, required=True)
    p.set_defaults(func=stamp)

    args = ap.parse_args()
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
