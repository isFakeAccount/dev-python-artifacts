#!/usr/bin/env python3
"""Package CPython development files for compiling native extensions."""

from __future__ import annotations

import json
import platform
import shutil
import subprocess
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class PlatformConfig:
    """Platform-specific development SDK configuration."""

    library_vars: tuple[str, ...] = ()


PLATFORM_CONFIGS: dict[str, PlatformConfig] = {
    "Windows": PlatformConfig(
        # Import libraries required when linking Windows extensions.
        library_vars=(
            "LIBRARY",
            "LDLIBRARY",
        ),
    ),
    "Darwin": PlatformConfig(
        # macOS extension modules generally use dynamic_lookup rather
        # than linking directly against libpython.
        library_vars=(),
    ),
    "Linux": PlatformConfig(
        # Linux extensions generally resolve Python symbols from
        # the running interpreter.
        library_vars=(),
    ),
}


SYSCONFIG_SCRIPT = """
import json
import sysconfig

print(json.dumps({
    "paths": sysconfig.get_paths(),
    "vars": sysconfig.get_config_vars(),
}))
"""


def get_uv_python_dirs() -> list[Path]:
    """Get paths of all CPython installations managed by uv."""

    result = subprocess.run(
        ["uv", "python", "dir"],
        capture_output=True,
        text=True,
        check=True,
    )

    python_dir = Path(result.stdout.strip())

    return [path for path in python_dir.glob("cpython-*") if not path.is_junction()]


def find_python_executable(src_dir: Path) -> Path:
    """Locate the interpreter inside a uv-managed installation."""

    candidates = (
        src_dir / "python.exe",
        src_dir / "bin" / "python3",
        src_dir / "bin" / "python",
    )

    for candidate in candidates:
        if candidate.is_file():
            return candidate

    raise FileNotFoundError(f"Python executable not found in {src_dir}")


def get_sysconfig(python: Path) -> dict:
    """Get build configuration from the target Python interpreter."""

    result = subprocess.run(
        [str(python), "-c", SYSCONFIG_SCRIPT],
        capture_output=True,
        text=True,
        check=True,
    )

    return json.loads(result.stdout)


def copy_directory(src: Path, dest: Path) -> None:
    """Copy a development directory if it exists."""

    if not src.is_dir():
        print(f"[WARN] Directory not found: {src}")
        return

    print(f"[INFO] Copying directory: {src}")

    shutil.copytree(
        src,
        dest,
        dirs_exist_ok=True,
    )


def copy_library(
    python_dir: Path,
    sysconfig: dict,
    variable: str,
    dest_root: Path,
) -> None:
    """Copy a library referenced by CPython's sysconfig."""

    vars = sysconfig["vars"]
    library_name = vars.get(variable)

    if not library_name:
        return

    library_name = Path(library_name).name

    if not library_name:
        return

    search_dirs = (
        Path(sysconfig["vars"].get("LIBDIR") or ""),
        python_dir / "libs",
        python_dir / "lib",
    )

    for directory in search_dirs:
        if not directory.is_dir():
            continue

        source = directory / library_name

        if source.is_file():
            destination = dest_root / "libs" / library_name

            destination.parent.mkdir(
                parents=True,
                exist_ok=True,
            )

            print(f"[INFO] Copying library: {source}")

            shutil.copy2(source, destination)
            return

    print(f"[WARN] Library {library_name} (sysconfig: {variable}) not found")


def package_python(
    src_dir: Path,
    dest_root: Path,
    config: PlatformConfig,
) -> None:
    """Package development files for a CPython installation."""

    python = find_python_executable(src_dir)
    sysconfig = get_sysconfig(python)

    # Copy headers.
    include_dir = Path(sysconfig["paths"]["include"])

    copy_directory(
        include_dir,
        dest_root / "include",
    )

    # Copy platform-specific linker libraries.
    for variable in config.library_vars:
        copy_library(
            src_dir,
            sysconfig,
            variable,
            dest_root,
        )

    # Preserve build configuration for downstream consumers.
    dest_root.mkdir(parents=True, exist_ok=True)

    metadata_file = dest_root / "sysconfig.json"

    metadata_file.write_text(
        json.dumps(sysconfig, indent=2),
        encoding="utf-8",
    )

    print(f"[INFO] Saved build configuration: {metadata_file}")


def main() -> None:
    """Entry point."""

    os_name = platform.system()
    config = PLATFORM_CONFIGS.get(os_name)

    if config is None:
        raise RuntimeError(f"Unsupported OS: {os_name}")

    python_dirs = get_uv_python_dirs()

    if not python_dirs:
        raise RuntimeError("No uv-managed CPython installations found.")

    with ThreadPoolExecutor(max_workers=min(len(python_dirs), 8)) as executor:
        futures = [
            executor.submit(
                package_python,
                python_dir,
                Path("dist") / python_dir.name,
                config,
            )
            for python_dir in python_dirs
        ]

        for future in futures:
            future.result()


if __name__ == "__main__":
    main()
