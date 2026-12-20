#!/bin/sh
# Start the coordinator on 127.0.0.1 (published to your tailnet by `tailscale serve`).
set -e
cd "$(dirname "$0")/.."
exec uv run --env-file .env python -m coordinator.app
