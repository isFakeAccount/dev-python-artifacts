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
    uv run ruff format .github/scripts
    uv run ruff check .github/scripts --fix

# Run static analysis and linting
static:
    uv run mypy .github/scripts

# Runs all tasks
all: static fmt
