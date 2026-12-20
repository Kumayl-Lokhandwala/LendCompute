#!/bin/sh
# MeshCompute coordinator setup (macOS / Linux). Run from anywhere: ./scripts/setup-coordinator.sh
set -e
cd "$(dirname "$0")/.."
if ! command -v uv >/dev/null 2>&1; then
  echo "MeshCompute needs uv (a Python package manager). Install it, open a new terminal, and run this again:"
  echo "  curl -LsSf https://astral.sh/uv/install.sh | sh"
  echo "  (details: https://docs.astral.sh/uv/getting-started/installation/)"
  exit 1
fi
exec uv run mesh setup coordinator "$@"
