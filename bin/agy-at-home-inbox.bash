#!/usr/bin/env bash
# agy-at-home-inbox launcher for Git Bash / any bash on Windows. Copy into a folder on PATH, e.g. ~/.local/bin.
# Set AGY_ROOT if the repo is not at ~/agy-at-home.
AGY_ROOT="${AGY_ROOT:-$HOME/agy-at-home}"
if [ -x "$AGY_ROOT/server/.venv/Scripts/python.exe" ]; then
  PY="$AGY_ROOT/server/.venv/Scripts/python.exe"
else
  PY="${PY:-python}"
fi
exec "$PY" -I "$AGY_ROOT/bin/agy-at-home-inbox" "$@"
