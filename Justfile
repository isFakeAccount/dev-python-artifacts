# Justfile for project tasks
set windows-shell := ["powershell.exe", "-NoLogo", "-Command"]

default:
    just --choose

ls:
    just --list

# Format the Justfile
just-fmt:
    just --fmt --unstable

# Run code and docstring formatting and linter
fmt:
    uv run docstrfmt src/
    uv run ruff format src/
    uv run ruff check src/ --fix

# Run static analysis and linting
static:
    uv run mypy src/

# Runs all tasks
all: static fmt
