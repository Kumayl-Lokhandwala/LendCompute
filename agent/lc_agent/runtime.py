"""Container runtime abstraction: Docker or Podman, whichever the machine owner has.

Both CLIs accept the same flags for everything LendCompute uses, so the only differences handled
here are discovery and the engine's name.
"""
from __future__ import annotations

import os
import shutil
import subprocess
from dataclasses import dataclass

SUPPORTED = ("podman", "docker")
JOB_LABEL = "io.lendcompute.job"
LEGACY_JOB_LABEL = "io.meshcompute.job"  # containers started before the rename


@dataclass(frozen=True)
class Runtime:
    name: str          # "docker" or "podman"
    executable: str    # resolved path or command name
    version: str = ""

    def cmd(self, *args: str) -> list[str]:
        return [self.executable, *args]

    def run(self, *args: str, timeout: float = 60) -> subprocess.CompletedProcess:
        return subprocess.run(self.cmd(*args), capture_output=True, text=True, timeout=timeout, check=False)

    def image_exists(self, image: str) -> bool:
        try:
            return self.run("image", "inspect", image, timeout=30).returncode == 0
        except (OSError, subprocess.SubprocessError):
            return False

    def pull(self, image: str) -> bool:
        try:
            return self.run("pull", image, timeout=1800).returncode == 0
        except (OSError, subprocess.SubprocessError):
            return False

    def stop(self, container: str, grace_seconds: int) -> None:
        """SIGTERM, then SIGKILL after the grace period (lets jobs save a checkpoint)."""
        try:
            self.run("stop", "-t", str(grace_seconds), container, timeout=grace_seconds + 30)
        except (OSError, subprocess.SubprocessError):
            self.kill(container)

    def kill(self, container: str) -> None:
        try:
            self.run("kill", container, timeout=30)
        except (OSError, subprocess.SubprocessError):
            pass

    def kill_orphans(self) -> int:
        """Kill job containers left behind if a previous agent process died without cleaning up."""
        try:
            ids: list[str] = []
            for label in (JOB_LABEL, LEGACY_JOB_LABEL):
                listed = self.run("ps", "-q", "--filter", f"label={label}", timeout=30)
                ids += listed.stdout.split() if listed.returncode == 0 else []
            if ids:
                self.run("kill", *ids, timeout=60)
            return len(ids)
        except (OSError, subprocess.SubprocessError):
            return 0


def _probe(name: str) -> Runtime | None:
    executable = shutil.which(name)
    if not executable:
        return None
    try:
        # Both commands talk to the engine, so they fail if the daemon or Podman VM is not running.
        # (`podman info` also works for native Linux Podman, which has no separate server.)
        args = (["info", "--format", "{{.Version.Version}}"] if name == "podman"
                else ["version", "--format", "{{.Server.Version}}"])
        result = subprocess.run([executable, *args], capture_output=True, text=True, timeout=20, check=False)
    except (OSError, subprocess.SubprocessError):
        return None
    if result.returncode != 0 or not result.stdout.strip():
        return None
    return Runtime(name=name, executable=executable, version=result.stdout.strip().splitlines()[0])


def detect_runtime(preference: str | None = None) -> tuple[Runtime | None, str]:
    """Find a working container engine. Returns (runtime, explanation).

    LEND_CONTAINER_RUNTIME may be "auto" (default), "docker" or "podman".
    """
    preference = (preference or os.getenv("LEND_CONTAINER_RUNTIME", "auto")).strip().lower()
    candidates = SUPPORTED if preference in ("", "auto") else (preference,)
    if any(name not in SUPPORTED for name in candidates):
        return None, f"unsupported container runtime {preference!r}; use docker, podman or auto"
    problems = []
    for name in candidates:
        runtime = _probe(name)
        if runtime is not None:
            return runtime, f"{runtime.name} {runtime.version}"
        if shutil.which(name):
            hint = "start Docker Desktop/OrbStack" if name == "docker" else "run `podman machine start`"
            problems.append(f"{name} is installed but not running ({hint})")
    if problems:
        return None, "; ".join(problems)
    return None, "no container runtime found; install Docker or Podman"
