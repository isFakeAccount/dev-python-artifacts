"""Entry point for dev-python-artifacts"""

from __future__ import annotations

from pathlib import Path
from typing import Annotated

import typer

from dev_python_artifacts.bsd_download import download_bsd_python
from dev_python_artifacts.utils import config_logging
from dev_python_artifacts.uv_download import uv_python_download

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
) -> None:
    """Download dev-kit headers."""

    uv_python_download(dest_dir)
    download_bsd_python(dest_dir)


def main() -> None:
    """Run the command line interface."""
    config_logging()
    app()


if __name__ == "__main__":
    main()
