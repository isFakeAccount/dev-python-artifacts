#!/usr/bin/env python3
"""Download maintained CPython dev-kit headers from the FreeBSD package repository."""

from __future__ import annotations

import io
import logging
import re
import tarfile
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from os import PathLike, cpu_count
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Self

from pydantic import BaseModel, Field, TypeAdapter, field_validator
from requests.exceptions import HTTPError
from rich.progress import (
    BarColumn,
    DownloadColumn,
    Progress,
    TextColumn,
    TransferSpeedColumn,
)

from dev_python_artifacts.utils import fetch, get_python_versions_with_eol, stream_download_and_hash

logger = logging.getLogger(__name__)


FREEBSD_BASEURL = "https://pkg.freebsd.org"
_PY_PKG = re.compile(r"^python(\d{2,3})(t?)$")
MAX_DOWNLOAD_WORKERS = cpu_count() or 2


class Dependency(BaseModel, frozen=True):
    origin: str
    version: str


class FreeBSDPackage(BaseModel, frozen=True):
    name: str
    origin: str
    version: str
    comment: str
    maintainer: str
    abi: str
    arch: str
    prefix: str
    sum: str
    flatsize: int  # installed size in bytes
    pkgsize: int  # download size in bytes
    path: str
    repopath: str
    desc: str
    www: str = ""
    licenselogic: str = ""
    licenses: list[str] = Field(default_factory=list)
    categories: list[str] = Field(default_factory=list)
    deps: dict[str, Dependency] = Field(default_factory=dict)
    shlibs_required: list[str] = Field(default_factory=list)
    shlibs_provided: list[str] = Field(default_factory=list)
    options: dict[str, str] = Field(default_factory=dict)
    annotations: dict[str, str] = Field(default_factory=dict)

    @property
    def build_key(self) -> str:
        """Name of the directory this package's headers are extracted into."""
        variant = "+freethreaded" if self.name.endswith("t") else ""
        return f"cpython-{self.version}{variant}-freebsd-{self.normalized_arch}-{self.freebsd_abiname}"

    @property
    def url(self) -> str:
        """Download URL of the package within its repository."""
        return f"{FREEBSD_BASEURL}/{self.abi}/latest/{self.repopath}"

    @field_validator("version", mode="before")
    @classmethod
    def clean_version(cls, v: object) -> object:
        """Drop the package revision suffix, e.g. '3.12.16_1' becomes '3.12.16'."""
        if isinstance(v, str):
            return v.split("_", 1)[0]
        return v

    @property
    def normalized_arch(self) -> str:
        """Normalizes the arch field to path friendly name.

        The first two enteries are os and major ver so they are discarded. freebsd:16:aarch64 -> aarch64
        freebsd:16:x86:64 -> x86_64

        """
        arch_split = self.arch.split(":")
        return "_".join(arch_split[2:])

    @property
    def freebsd_abiname(self) -> str:
        """Returns the FreeBSD abi name excluding the arch. Mainly to make it consistent with uv python naming."""
        os_name, major_ver, _ = self.abi.split(":")
        return f"{os_name}{major_ver}".lower()

    @property
    def major_minor_ver(self) -> str:
        """Gets the major and minor number from the version field.

        Relevant for filtering python versions since we only care about the major and minor field. e.g 3.12

        """
        ver_split = self.version.split(".")
        return f"{ver_split[0]}.{ver_split[1]}"


PACKAGE_ADAPTER = TypeAdapter(FreeBSDPackage)


@dataclass(frozen=True)
class FreeBSDTarget:
    """Represents the FreeBSD Target like FreeBSD:14:amd64"""

    major_ver: int
    arch: str

    @classmethod
    def parse(cls, abi: str) -> Self:
        """Parse an ABI string like 'FreeBSD:14:amd64' into a target."""
        _, major_ver, arch = abi.split(":")
        return cls(int(major_ver), arch)

    def __str__(self) -> str:
        """Render the target back as its ABI string."""
        return f"FreeBSD:{self.major_ver}:{self.arch}"


def fetch_catalog(freebsdtar: FreeBSDTarget) -> list[FreeBSDPackage]:
    """Read one repository's packagesite.yaml (NDJSON) out of its packagesite.pkg."""
    url = f"{FREEBSD_BASEURL}/{freebsdtar}/latest/packagesite.pkg"
    archive = fetch(url)

    with tarfile.open(fileobj=io.BytesIO(archive), mode="r:*") as tar:
        try:
            member = tar.extractfile("packagesite.yaml")
        except KeyError:
            raise ValueError(f"{url}: archive has no packagesite.yaml") from None

        if member is None:
            raise ValueError(f"{url}: packagesite.yaml is not a regular file")

        data = member.read()

    return [PACKAGE_ADAPTER.validate_json(line) for line in data.splitlines() if line.strip()]


def filter_py_pkgs(all_pkgs: list[FreeBSDPackage]) -> list[FreeBSDPackage]:
    """Keep only CPython interpreter packages with a still-maintained version."""
    supported = get_python_versions_with_eol()
    python_pkgs: list[FreeBSDPackage] = []
    for package in all_pkgs:
        if _PY_PKG.match(package.name):
            python_pkgs.append(package)

    # Filter maintained python versions only
    maintained_ver = []
    for python_pkg in python_pkgs:
        if python_pkg.major_minor_ver in supported:
            maintained_ver.append(python_pkg)
    return maintained_ver


def find_latest_abi() -> list[FreeBSDTarget]:
    """Every ABI listed on the repo front page with major >= min_version."""
    index = fetch(FREEBSD_BASEURL + "/").decode(errors="replace")
    found = {FreeBSDTarget.parse(match) for match in re.findall(r"FreeBSD:\d+:[a-z0-9]+", index)}
    latest_major_ver = max(found, key=lambda freebsd_tar: freebsd_tar.major_ver).major_ver
    return [freebsd_tar for freebsd_tar in found if freebsd_tar.major_ver == latest_major_ver]


def install_pkg(pkg: FreeBSDPackage, dest: Path, progress: Progress) -> None:
    """Download, checksum-verify, and extract one package's headers into dest."""
    task_id = progress.add_task(pkg.build_key, total=pkg.pkgsize)
    try:
        with TemporaryDirectory() as tmp_dir:
            path = Path(tmp_dir) / pkg.name
            stream_download_and_hash(pkg.url, path, pkg.sum, on_progress=lambda n: progress.advance(task_id, n))

            with tarfile.open(path) as tar:
                headers = []
                for member in tar.getmembers():
                    parts = member.name.lstrip("/").split("/")
                    # usr/local/include/pythonX.Y/<rest>
                    if len(parts) > 4 and parts[:3] == ["usr", "local", "include"] and parts[3].startswith("python"):
                        headers.append(member.replace(name="/".join(parts[4:])))

                # Reuse the package's bar for extraction: reset to the uncompressed
                # header size, advanced by the generator as each member lands.
                progress.reset(task_id, total=sum(member.size for member in headers))

                def member_generator() -> Iterator[tarfile.TarInfo]:
                    for member in headers:
                        yield member
                        progress.update(task_id, advance=member.size)

                tar.extractall(path=dest / pkg.build_key / "include", members=member_generator(), filter="data")
    finally:
        progress.remove_task(task_id)


def bsd_download_python(dest: PathLike[str]) -> None:
    """Download and extract maintained CPython header kits for the latest FreeBSD release into dest."""
    freebsd_abis = find_latest_abi()
    abi_python_map: dict[FreeBSDTarget, list[FreeBSDPackage]] = {}
    for abi in freebsd_abis:
        try:
            pkgs = fetch_catalog(abi)
            python_pks = filter_py_pkgs(pkgs)
            abi_python_map.setdefault(abi, python_pks)
            logger.info("%s: %s Python Packages detected.", abi, len(python_pks))
        except HTTPError as e:
            if e.response is not None and e.response.status_code == 404:
                logger.info("%s: no ports repo, skipped", abi)

    total_bytes = sum(python_pkg.pkgsize for python_pkgs in abi_python_map.values() for python_pkg in python_pkgs)
    packages_num = sum(len(python_pkgs) for python_pkgs in abi_python_map.values())
    logger.info("Selected %s packages, Download size: %s GB", packages_num, total_bytes / 1e9)

    all_pkgs = [py_pkg for python_pkgs in abi_python_map.values() for py_pkg in python_pkgs]
    dest_path = Path(dest)
    dest_path.mkdir(parents=True, exist_ok=True)
    failures: list[tuple[FreeBSDPackage, Exception]] = []
    with (
        Progress(
            TextColumn("[progress.description]{task.description}"),
            BarColumn(),
            DownloadColumn(),
            TransferSpeedColumn(),
        ) as progress,
        ThreadPoolExecutor(max_workers=MAX_DOWNLOAD_WORKERS) as pool,
    ):
        futures = {pool.submit(install_pkg, pkg, dest_path, progress): pkg for pkg in all_pkgs}
        for future in as_completed(futures):
            pkg = futures[future]
            try:
                future.result()
            except Exception as exc:  # noqa: BLE001 - collected and re-raised as RuntimeError after all tasks finish
                failures.append((pkg, exc))

    for pkg, error in failures:
        logger.error("Failed to install %s: %s", pkg.build_key, error)

    if failures:
        failed = ", ".join(pkg.build_key for pkg, _ in failures)
        raise RuntimeError(f"{len(failures)}/{len(all_pkgs)} packages failed to install: {failed}") from failures[0][1]
    logger.info("Installed %s packages into %s", len(all_pkgs), dest_path)


if __name__ == "__main__":
    bsd_download_python(Path.cwd() / "dist")
