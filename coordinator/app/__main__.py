"""Start the coordinator: `uv run --env-file .env python -m coordinator.app`.
Stop it from another terminal: `uv run --env-file .env python -m coordinator.app stop`.

It binds to 127.0.0.1 by default so that only `tailscale serve` (or a local browser/CLI) can reach it.
"""
import itertools
import os
import sys
from pathlib import Path

import psutil
import uvicorn


def pid_path() -> Path:
    from .main import DATA_DIR

    return DATA_DIR / "coordinator.pid"


def _is_coordinator(command: list[str]) -> bool:
    """`python -m coordinator.app` itself: not the `uv run` launcher, a shell, or the stop command."""
    if not command or not command[0].replace("\\", "/").rsplit("/", 1)[-1].lower().startswith("python"):
        return False
    pairs = list(itertools.pairwise(command))
    return ("-m", "coordinator.app") in pairs and "stop" not in command


def running_pid() -> int | None:
    """The pid of a live coordinator started from this checkout, if any (ignores stale pid files)."""
    try:
        pid = int(pid_path().read_text().strip())
        if _is_coordinator(psutil.Process(pid).cmdline()):
            return pid
    except (OSError, ValueError, psutil.Error):
        pass
    # No pid file (e.g. started by an older version): look for one running from this folder.
    here = str(Path.cwd().resolve())
    for process in psutil.process_iter(["pid", "cmdline", "cwd"]):
        info = process.info
        if info["pid"] != os.getpid() and _is_coordinator(info["cmdline"] or []) and info["cwd"] == here:
            return info["pid"]
    return None


def stop(timeout: float = 30) -> None:
    pid = running_pid()
    if pid is None:
        pid_path().unlink(missing_ok=True)
        print("The coordinator is not running.")
        return
    process = psutil.Process(pid)
    # SIGTERM on macOS/Linux: uvicorn finishes open requests, then exits. On Windows this ends the process.
    process.terminate()
    try:
        process.wait(timeout=timeout)
    except psutil.TimeoutExpired:
        process.kill()
    except psutil.NoSuchProcess:
        pass
    pid_path().unlink(missing_ok=True)
    print(f"Coordinator stopped (pid {pid}). Workers keep retrying and reconnect when it starts again; "
          "jobs they were running carry on and report back then.")


def main() -> None:
    if sys.argv[1:2] == ["stop"]:
        stop()
        return
    host = os.getenv("MESH_BIND", "127.0.0.1")
    port = int(os.getenv("MESH_PORT", "8000"))
    if not os.getenv("MESH_API_TOKEN"):
        sys.exit("MESH_API_TOKEN is not set. Run `uv run mesh setup coordinator` first.")
    if (other := running_pid()) is not None and other != os.getpid():
        sys.exit(f"The coordinator is already running (pid {other}). Stop it with scripts/stop-coordinator first.")
    if host not in ("127.0.0.1", "localhost", "::1"):
        print(f"WARNING: listening on {host}. Anyone who can reach this address can talk to the coordinator "
              "over plain HTTP. Prefer MESH_BIND=127.0.0.1 behind `tailscale serve`.", file=sys.stderr)
    pid_path().parent.mkdir(parents=True, exist_ok=True)
    pid_path().write_text(str(os.getpid()))
    try:
        uvicorn.run("coordinator.app.main:app", host=host, port=port, log_level="info")
    finally:
        if running_pid() in (None, os.getpid()):
            pid_path().unlink(missing_ok=True)


if __name__ == "__main__":
    main()
