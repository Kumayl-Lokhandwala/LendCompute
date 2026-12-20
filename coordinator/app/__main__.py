"""Start the coordinator: `uv run --env-file .env python -m coordinator.app`.

It binds to 127.0.0.1 by default so that only `tailscale serve` (or a local browser/CLI) can reach it.
"""
import os
import sys

import uvicorn


def main() -> None:
    host = os.getenv("MESH_BIND", "127.0.0.1")
    port = int(os.getenv("MESH_PORT", "8000"))
    if not os.getenv("MESH_API_TOKEN"):
        sys.exit("MESH_API_TOKEN is not set. Run `uv run mesh setup coordinator` first.")
    if host not in ("127.0.0.1", "localhost", "::1"):
        print(f"WARNING: listening on {host}. Anyone who can reach this address can talk to the coordinator "
              "over plain HTTP. Prefer MESH_BIND=127.0.0.1 behind `tailscale serve`.", file=sys.stderr)
    uvicorn.run("coordinator.app.main:app", host=host, port=port, log_level="info")


if __name__ == "__main__":
    main()
