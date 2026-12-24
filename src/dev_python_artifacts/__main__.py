"""Entry point for dev-python-artifacts"""

from __future__ import annotations

from pathlib import Path

import typer

from dev_python_artifacts.bsd_download import download_bsd_python
from dev_python_artifacts.utils import config_logging
from dev_python_artifacts.uv_download import uv_python_download
from dev_python_artifacts.uv_package_python import uv_package_python

app = typer.Typer()


@app.command()
def download() -> None:

    config_logging()

    dest_dir = Path.cwd() / "dist"
    dest_dir.mkdir(exist_ok=True)

    # uv_python_download()
    # uv_package_python()
    download_bsd_python(dest_dir)


def main():
    app()


if __name__ == "__main__":
    main()
