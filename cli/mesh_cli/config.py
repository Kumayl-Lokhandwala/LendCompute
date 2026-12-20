"""Where the CLI finds the coordinator and the admin token.

Order: environment variables, then ~/.meshcompute/cli.env (written by `mesh setup coordinator`).
"""
from __future__ import annotations

import ipaddress
import os
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse

TAILSCALE_NET = ipaddress.ip_network("100.64.0.0/10")


def config_path() -> Path:
    return Path(os.getenv("MESH_CLI_CONFIG", str(Path.home() / ".meshcompute" / "cli.env"))).expanduser()


def read_env_file(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    try:
        lines = path.read_text(encoding="utf-8-sig").splitlines()
    except OSError:
        return values
    for line in lines:
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        values[key.strip()] = value.strip().strip('"').strip("'")
    return values


def write_env_file(path: Path, updates: dict[str, str], header: str = "") -> None:
    """Merge updates into a KEY=VALUE file, keeping comments and other keys. Written owner-only."""
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        lines = path.read_text(encoding="utf-8-sig").splitlines()
    except OSError:
        lines = [f"# {line}" for line in header.splitlines()] if header else []
    remaining = dict(updates)
    output = []
    for line in lines:
        stripped = line.strip()
        key = stripped.split("=", 1)[0].strip() if "=" in stripped and not stripped.startswith("#") else None
        if key in remaining:
            output.append(f"{key}={remaining.pop(key)}")
        else:
            output.append(line)
    output += [f"{key}={value}" for key, value in remaining.items()]
    temp = path.with_suffix(path.suffix + ".tmp")
    fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write("\n".join(output) + "\n")
    os.replace(temp, path)
    os.chmod(path, 0o600)


@dataclass
class Settings:
    url: str
    token: str


def load_settings(url: str | None = None, token: str | None = None) -> Settings:
    stored = read_env_file(config_path())
    return Settings(
        url=(url or os.getenv("MESH_COORDINATOR_URL") or stored.get("MESH_COORDINATOR_URL")
             or "http://127.0.0.1:8000").rstrip("/"),
        token=token or os.getenv("MESH_API_TOKEN") or stored.get("MESH_API_TOKEN", ""),
    )


def insecure_url_reason(url: str) -> str | None:
    """Refuse to send the admin token over plain HTTP unless the network is private or encrypted."""
    parsed = urlparse(url)
    if parsed.scheme == "https":
        return None
    if parsed.scheme != "http" or not parsed.hostname:
        return f"invalid coordinator URL {url!r}"
    host = parsed.hostname
    if host == "localhost" or host.endswith(".ts.net"):
        return None
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        address = None
    if address is not None and (address.is_loopback or address.is_private or address in TAILSCALE_NET):
        return None
    if os.getenv("MESH_ALLOW_INSECURE", "").lower() in ("1", "true", "yes"):
        return None
    return f"refusing to send the admin token over plain HTTP to {host}; use the https:// tailnet address"
