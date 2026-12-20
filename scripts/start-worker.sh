#!/bin/sh
# Start lending this machine's idle compute (Ctrl+C to stop).
set -e
cd "$(dirname "$0")/.."
exec uv run --env-file .env mesh-agent run
