#!/usr/bin/env python3
"""Package CPython development SDK files from uv-managed installations."""

from __future__ import annotations

import re
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Rules:
    """Globs, relative to the install root, of the files to collect for one OS."""

    include: tuple[str, ...]


PLATFORMS: dict[str, Rules] = {
    # Linking needs the import libraries; the runtime DLLs are not collected.
    "windows": Rules(include=("include/**/*", "libs/python3*.lib")),
    # Extensions link with -undefined dynamic_lookup, so headers are enough.
    "macos": Rules(include=("include/**/*",)),
    "linux": Rules(include=("include/**/*",)),
}


# Unix installs nest headers under include/python3.X/ (include/python3.13t/ for
# freethreaded); Windows puts them directly under include/. Strip the version
# dir at copy time so every OS ships the same include/ layout.
_VERSION_DIR = re.compile(r"python3\.\d+[a-z]*")

# The linux x86_64 march family ships equivalent dev-kit headers: the baseline
# (x86_64) and each of v2/v3/v4 differ only in a few pyconfig.h configure-probe
# lines, and v2/v3/v4 are byte-identical to each other. The baseline is kept as
# is; the one surviving variant (v2) is renamed here to stand for the whole
# family, while v3/v4 are dropped at download time.
_MARCH_FAMILY = "x86_64_v2_v3_v4"


def _dest_rel(src: Path, install: Path) -> Path:
    """Path of src under the package dir, without any include/python3.X/ wrapper."""
    parts = src.relative_to(install).parts
    if len(parts) > 2 and parts[0] == "include" and _VERSION_DIR.fullmatch(parts[1]):
        parts = (parts[0], *parts[2:])
    return Path(*parts)


def _dest_dir_name(install_name: str, target_os: str) -> str:
    """Dist dir name for an install; the kept x86_64_v2 build is renamed to stand for the march family."""
    fields = install_name.split("-")
    if target_os == "linux" and len(fields) > 3 and fields[3] == "x86_64_v2":
        fields[3] = _MARCH_FAMILY
        return "-".join(fields)
    return install_name


def log(msg: str) -> None:
    """Write a single status line to stdout."""
    sys.stdout.write(msg + "\n")  # single write, keeps thread output on separate lines


def package(install: Path, out: Path) -> bool:
    """Copy one install's development files to its dist dir under out/."""
    # uv names install dirs cpython-<version>-<os>-<arch>-<libc>; "+freethreaded"
    # is glued onto <version>, so the OS is always the third dash-separated field.
    fields = install.name.split("-")
    target_os = fields[2] if len(fields) > 2 else ""
    rules = PLATFORMS.get(target_os)
    if rules is None:
        log(f"[SKIP] {install.name}: no rules for {target_os!r}")
        return True

    dest = out / _dest_dir_name(install.name, target_os)
    shutil.rmtree(dest, ignore_errors=True)

    ok = True
    for pattern in rules.include:
        files = [p for p in install.glob(pattern) if p.is_file()]
        if not files:
            log(f"[WARN] {install.name}: nothing matched {pattern}")
            ok = False
        for src in files:
            dst = dest / _dest_rel(src, install)
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
    log(f"[{'OK' if ok else 'INCOMPLETE'}] {dest.name}")
    return ok


def uv_package_python(output_dir: Path) -> int:
    """Copy the development files of every uv-managed CPython install into output_dir."""
    root = Path(subprocess.run(["uv", "python", "dir"], capture_output=True, text=True, check=True).stdout.strip())

    # uv's minor-version symlinks/junctions duplicate the real installs
    installs = [p for p in sorted(root.glob("cpython-*")) if p.is_dir() and not p.is_symlink() and not getattr(p, "is_junction", lambda: False)()]
    if not installs:
        raise SystemExit(f"no cpython-* installations in {root}")

    with ThreadPoolExecutor(max_workers=min(len(installs), 8)) as pool:
        results = list(pool.map(lambda p: package(p, output_dir), installs))
    return 0 if all(results) else 1
