#!/bin/sh
# Stop lending this machine. Running jobs get 30 seconds to save a checkpoint and are handed back
# to the coordinator, which moves them to another machine. Add --force to end the worker at once.
set -e
cd "$(dirname "$0")/.."
exec uv run --env-file .env mesh-agent stop "$@"
