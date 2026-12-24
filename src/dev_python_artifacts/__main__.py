"""Entry point for dev-python-artifacts"""

from __future__ import annotations

from pathlib import Path
from typing import Annotated

import typer

from dev_python_artifacts.bsd_downloader import bsd_download_python
from dev_python_artifacts.utils import OperatingSystem, config_logging
from dev_python_artifacts.uv_downloader import multi_uv_download_python

app = typer.Typer()

_DEFAULT_DEST_DIR = Path("dist")


@app.command()
def download(
    dest_dir: Annotated[
        Path,
        typer.Option(
            file_okay=False,
            writable=True,
            resolve_path=True,
            help="Directory to write the dev-kits into.",
        ),
    ] = _DEFAULT_DEST_DIR,
    os: Annotated[
        list[OperatingSystem] | None,
        typer.Option(help="Only download for these OSes; downloads all supported OSes when omitted."),
    ] = None,
) -> None:
    """Download dev-kit headers."""

    uv_oses = {OperatingSystem.WINDOWS, OperatingSystem.MACOS, OperatingSystem.LINUX}

    if os is None or uv_oses & set(os):
        multi_uv_download_python(dest_dir, os)

    if os is None or OperatingSystem.FREEBSD in os:
        bsd_download_python(dest_dir)


def main() -> None:
    """Run the command line interface."""
    config_logging()
    app()


if __name__ == "__main__":
    main()
