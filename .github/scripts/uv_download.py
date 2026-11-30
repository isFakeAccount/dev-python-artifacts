#!/usr/bin/env python3
"""Download maintained CPython builds for SDK header extraction."""

from __future__ import annotations

import json
import subprocess
from collections.abc import Iterable
from urllib.request import urlopen

from packaging.version import Version


def list_available_versions() -> list[str]:
    result = subprocess.run(
        ["uv", "python", "list", "--all-arches"],
        capture_output=True,
        text=True,
        check=True,
    )

    return list(dict.fromkeys(line.split()[0] for line in result.stdout.splitlines() if line.startswith("cpython-")))


def get_python_versions_with_eol() -> set[str]:
    with urlopen("https://endoflife.date/api/v1/products/python") as response:
        eol_data = json.loads(response.read())

    return {release["name"] for release in eol_data["result"]["releases"] if release["isMaintained"]}


def parse_build(build: str) -> tuple[str, str, Version] | None:
    """Return (minor_version, target, version) for a CPython build."""

    if not build.startswith("cpython-"):
        return None

    name = build.removeprefix("cpython-")
    version_string, separator, target = name.partition("-")

    if not separator:
        return None

    version_part = version_string.split("+", maxsplit=1)[0]

    try:
        version = Version(version_part)
    except ValueError:
        return None

    if len(version.release) < 3:
        return None

    minor_version = f"{version.release[0]}.{version.release[1]}"

    return minor_version, target, version


def get_build_variant(build: str) -> str:
    """Extract the local build variant, such as freethreaded."""

    version_string = build.removeprefix("cpython-").split("-", maxsplit=1)[0]
    _, separator, variant = version_string.partition("+")

    return variant if separator else ""


def normalize_target(target: str) -> str:
    """Treat x86_64 microarchitecture variants as one SDK target."""

    for suffix in ("_v2", "_v3", "_v4"):
        target = target.replace(f"x86_64{suffix}", "x86_64")

    return target


def select_latest_builds(
    builds: Iterable[str],
    supported_minor_versions: set[str],
) -> list[str]:
    latest: dict[tuple[str, str, str], tuple[Version, str]] = {}

    for build in builds:
        parsed = parse_build(build)
        if parsed is None:
            continue

        minor_version, target, version = parsed

        if minor_version not in supported_minor_versions:
            continue

        variant = get_build_variant(build)
        normalized_target = normalize_target(target)

        key = (minor_version, variant, normalized_target)

        current = latest.get(key)

        if current is None or version > current[0]:
            latest[key] = (version, build)

    return sorted(build for _, build in latest.values())


def install_python_versions(python_versions: list[str]) -> None:
    if not python_versions:
        raise RuntimeError("No supported CPython builds were found.")

    subprocess.run(
        ["uv", "python", "install", "--no-bin", *python_versions],
        check=True,
    )


def main() -> None:
    available_builds = list_available_versions()
    supported_minor_versions = get_python_versions_with_eol()

    selected_builds = select_latest_builds(
        available_builds,
        supported_minor_versions,
    )

    print(f"Selected {len(selected_builds)} CPython builds:")
    for build in selected_builds:
        print(f"  {build}")

    install_python_versions(selected_builds)


if __name__ == "__main__":
    main()
