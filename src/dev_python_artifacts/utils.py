"""Provides utility functions for dev python artifacts"""

import json
import logging.config
import tomllib
from collections.abc import Callable
from enum import StrEnum
from hashlib import blake2b, sha256
from importlib.resources import files
from os import PathLike
from pathlib import Path
from typing import Protocol
from urllib.request import urlopen

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

_ZBASE32 = "ybndrfg8ejkmcpqxot1uwisza345h769"


class OperatingSystem(StrEnum):
    """Operating systems this tool can download Python SDKs for."""

    WINDOWS = "windows"
    MACOS = "macos"
    LINUX = "linux"
    FREEBSD = "freebsd"


class Hasher(Protocol):
    def update(self, data: bytes, /) -> None: ...
    def checksum(self) -> str: ...


class Sha256Hasher:
    def __init__(self, prefix: str = "") -> None:
        """Start a new SHA-256 hash with an optional prefix for checksum()."""
        self._hasher = sha256()
        self._prefix = prefix

    def update(self, data: bytes, /) -> None:
        """Feed more data into the running hash."""
        self._hasher.update(data)

    def checksum(self) -> str:
        """Return the hex digest, prefixed if one was given."""
        return self._prefix + self._hasher.hexdigest()


class PkgBlake2bHasher:
    def __init__(self, prefix: str = "") -> None:
        """Start a new BLAKE2b-512 hash with an optional prefix for checksum()."""
        self._hasher = blake2b()
        self._prefix = prefix

    def update(self, data: bytes, /) -> None:
        """Feed more data into the running hash."""
        self._hasher.update(data)

    def checksum(self) -> str:
        """Return the digest in pkg's z-base-32 encoding, prefixed if one was given."""
        number = int.from_bytes(self._hasher.digest(), "little")
        bits = self._hasher.digest_size * 8
        encoded = "".join(_ZBASE32[(number >> i) & 31] for i in range(0, bits, 5))
        return self._prefix + encoded


def determine_hasher(checksum: str) -> Hasher:
    """Return a new hasher that matches the format of ``checksum``.

    :raises ValueError: If the checksum type is not supported.

    """
    kind, separator, _ = checksum.partition("$")
    if not separator:
        return Sha256Hasher()
    if kind == "1":
        return Sha256Hasher(prefix="1$")
    if kind == "2":
        return PkgBlake2bHasher(prefix="2$")
    raise ValueError(f"Unsupported checksum type: {kind!r}")


_RETRY = Retry(
    total=5,
    backoff_factor=1.0,
    backoff_jitter=0.5,
    status_forcelist=(429, 500, 502, 503, 504),
    allowed_methods=frozenset({"GET"}),
)


def _retry_session() -> requests.Session:
    """Return a session that retries transient server failures with backoff.

    pkg.freebsd.org rate-limits bursts of concurrent downloads with 429, so retries are required rather than optional
    polish. ``Retry-After`` headers are honoured when present.

    """
    session = requests.Session()
    adapter = HTTPAdapter(max_retries=_RETRY)
    session.mount("https://", adapter)
    session.mount("http://", adapter)
    return session


def stream_download_and_hash(
    url: str,
    file_path: str | PathLike[str],
    target_sha256: str | None = None,
    on_progress: Callable[[int], None] | None = None,
) -> None:
    """Stream a file from a URL to disk, verifying its SHA-256 if one is given.

    :param url: The URL to download the file from.
    :param file_path: The path to save the downloaded file.
    :param target_sha256: The expected SHA-256 hex digest, or None to skip verification.
    :param on_progress: Called with the size of each downloaded chunk, for progress reporting.

    :raises ConnectionError: If the HTTP request fails.
    :raises ValueError: If the checksum doesn't match.
    :raises OSError: If there is an error writing the file to disk.

    """
    hasher = determine_hasher(target_sha256) if target_sha256 is not None else None
    dest_path = Path(file_path)
    part_path = dest_path.with_name(dest_path.name + ".part")

    try:
        with (
            _retry_session() as session,
            session.get(url, stream=True, timeout=(10, 60)) as response,
        ):
            response.raise_for_status()

            with part_path.open("wb") as fp:
                for chunk in response.iter_content(chunk_size=1024 * 1024):
                    fp.write(chunk)

                    if hasher is not None:
                        hasher.update(chunk)

                    if on_progress is not None:
                        on_progress(len(chunk))

        if target_sha256 is not None and hasher is not None and hasher.checksum() != target_sha256.lower():
            raise ValueError(f"Hash mismatch for {url}")

        part_path.replace(file_path)
    except requests.RequestException as err:
        raise ConnectionError(f"Failed to download {url}: {err}") from err
    finally:
        part_path.unlink(missing_ok=True)


def get_python_versions_with_eol() -> set[str]:
    """Fetches Python versions that are still maintained.

    :returns: set of strs with Python versions.

    """
    with urlopen("https://endoflife.date/api/v1/products/python") as response:
        eol_data = json.loads(response.read())

    return {release["name"] for release in eol_data["result"]["releases"] if release["isMaintained"]}


def fetch(url: str) -> bytes:
    """Download a URL and return the response body.

    :param str url: The URL to fetch.

    :returns: The raw response body.

    :raises requests.HTTPError: If the server returns a 4xx or 5xx status.
    :raises requests.ConnectionError: If the server cannot be reached.
    :raises requests.Timeout: If the connection or a read times out.

    """
    with _retry_session() as session:
        response = session.get(url, timeout=180)
        response.raise_for_status()
        return response.content


def config_logging() -> None:
    """Configure root logging from the package's bundled logging.toml."""
    toml_text = (files("dev_python_artifacts") / "logging.toml").read_bytes().decode("utf-8")
    logging.config.dictConfig(tomllib.loads(toml_text))
