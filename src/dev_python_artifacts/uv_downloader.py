#!/usr/bin/env python3
"""Download maintained CPython builds for SDK header extraction."""

from __future__ import annotations

import json
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from packaging.version import Version

from dev_python_artifacts.utils import OperatingSystem, get_python_versions_with_eol
from dev_python_artifacts.uv_package_python import uv_package_python


@dataclass(frozen=True, slots=True)
class PythonBuild:
    """A single CPython download, as described by `uv python list --output-format json`."""

    key: str
    version: Version
    os: str
    arch: str
    libc: str
    variant: str
    url: str

    @property
    def minor_version(self) -> str:
        """The major.minor part of the build's version, e.g. '3.14'."""
        return f"{self.version.release[0]}.{self.version.release[1]}"

    @classmethod
    def from_entry(cls, entry: dict[str, Any]) -> PythonBuild | None:
        """Build a PythonBuild from a `uv python list` JSON entry, or None when unusable."""

        if entry.get("implementation") != "cpython":
            return None

        try:
            version = Version(entry["version"])
        except ValueError:
            return None

        if len(version.release) < 3:
            return None

        return cls(
            key=entry["key"],
            version=version,
            os=entry["os"],
            arch=entry["arch"],
            libc=entry["libc"],
            variant=entry["variant"],
            url=entry["url"],
        )


def fetch_available_builds() -> dict[str, PythonBuild]:
    """Fetch every CPython build uv can download, across all platforms and architectures, keyed by build key."""

    result = subprocess.run(
        ["uv", "python", "list", "--all-arches", "--all-platforms", "--output-format", "json"],
        capture_output=True,
        text=True,
        check=True,
    )

    builds: dict[str, PythonBuild] = {}
    for entry in json.loads(result.stdout):
        build = PythonBuild.from_entry(entry)
        if build is None:
            continue

        # The x86_64 march family (linux only) ships equivalent dev-kit headers:
        # v2/v3/v4 are byte-identical to each other and differ from the baseline
        # only in a few pyconfig.h configure-probe lines. Keep the baseline as is
        # plus one variant (v2), which packaging renames to x86_64_v2_v3_v4; drop
        # the redundant v3/v4.
        if build.arch in {"x86_64_v3", "x86_64_v4"}:
            continue

        builds[build.key] = build

    return builds


def select_latest_builds(
    builds: dict[str, PythonBuild],
    supported_minor_versions: set[str],
) -> list[PythonBuild]:
    """Keep only the newest supported build for each platform/variant slot."""
    # Group by (minor, variant, os, arch, libc) so the same platform slot across
    # different OSes (e.g. windows vs macos x86_64) never collides.
    latest: dict[tuple[str, str, str, str, str], PythonBuild] = {}

    for build in builds.values():
        if build.minor_version not in supported_minor_versions:
            continue

        key = (build.minor_version, build.variant, build.os, build.arch, build.libc)

        current = latest.get(key)

        if current is None or build.version > current.version:
            latest[key] = build

    return sorted(latest.values(), key=lambda build: build.key)


def install_python_builds(builds: list[PythonBuild]) -> None:
    """Install the given builds via `uv python install --no-bin`."""
    if not builds:
        raise RuntimeError("No supported CPython builds were found.")

    subprocess.run(
        ["uv", "python", "install", "--no-bin", *(build.key for build in builds)],
        check=True,
    )


def multi_uv_download_python(dest_dir: Path, operating_systems: list[OperatingSystem] | None = None) -> None:
    """Download the latest maintained CPython build for each platform slot, optionally filtered to the given OSes, and package its dev files into dest_dir."""
    available_builds = fetch_available_builds()
    supported_minor_versions = get_python_versions_with_eol()

    selected_builds = select_latest_builds(
        available_builds,
        supported_minor_versions,
    )

    if operating_systems is not None:
        selected_os_values = {o.value for o in operating_systems}
        selected_builds = [build for build in selected_builds if build.os in selected_os_values]

    print(f"Selected {len(selected_builds)} CPython builds:")
    for build in selected_builds:
        print(f"  {build.key}")

    install_python_builds(selected_builds)

    if uv_package_python(dest_dir):
        raise RuntimeError("Some CPython installs packaged incompletely.")
