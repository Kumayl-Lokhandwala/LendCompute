"""Package dependencies for Node.js, Go and Rust projects.

Jobs never have network access, so a project's packages are installed in the setup step (network
on, once per machine, cached with the job's environment), the same way Python `requirements` are:

    node  package.json      npm ci (npm install without a lockfile)  -> /job/env/node/node_modules
    go    go.mod            go mod download                          -> /job/env/go/mod (GOMODCACHE)
    rust  Cargo.toml        cargo vendor                             -> /job/env/cargo/vendor

At run time the job finds them offline: node_modules is linked into the project, GOMODCACHE points at
the downloaded modules with GOPROXY=off, and Cargo uses the vendored crates via a generated config.
"""
from __future__ import annotations

import json
import re
import tomllib
from collections.abc import Iterable
from fnmatch import fnmatch
from pathlib import PurePosixPath

ECOSYSTEMS = ("node", "go", "rust")
LABELS = {"node": "npm packages", "go": "Go modules", "rust": "Cargo crates"}

# Files that decide what gets installed: their content is part of the environment's cache key.
MANIFEST_PATTERNS = {
    "node": ["package.json", "package-lock.json", "npm-shrinkwrap.json"],
    "go": ["go.mod", "go.sum"],
    "rust": ["Cargo.toml", "Cargo.lock", "**/Cargo.toml", ".cargo/config.toml"],
}
MAX_MANIFEST_BYTES = 4 * 1024**2


class DependencyError(ValueError):
    pass


def normalize(names: Iterable[str] | str | bool | None) -> list[str]:
    if names is None or names is False:
        return []
    if names is True:
        return list(ECOSYSTEMS)
    if isinstance(names, str):
        names = re.split(r"[,\s]+", names)
    aliases = {"npm": "node", "nodejs": "node", "js": "node", "golang": "go", "cargo": "rust"}
    chosen = set()
    for raw in names:
        name = aliases.get(raw.strip().lower(), raw.strip().lower())
        if not name or name == "none":
            continue
        if name not in ECOSYSTEMS:
            raise DependencyError(f"can't install dependencies for {raw!r}; choose from {', '.join(ECOSYSTEMS)}")
        chosen.add(name)
    return [name for name in ECOSYSTEMS if name in chosen]


def is_manifest(path: str) -> bool:
    if "node_modules/" in path or path.startswith(("target/", "vendor/")) or "/target/" in path:
        return False
    return any(fnmatch(path, pattern) for patterns in MANIFEST_PATTERNS.values() for pattern in patterns)


def _node_needs_install(content: bytes) -> bool:
    try:
        data = json.loads(content)
    except ValueError:
        return False
    return any(data.get(key) for key in ("dependencies", "devDependencies", "optionalDependencies"))


def _go_needs_install(content: bytes) -> bool:
    text = content.decode("utf-8", errors="replace")
    return re.search(r"^\s*require\b", text, re.MULTILINE) is not None


def _rust_needs_install(content: bytes) -> bool:
    try:
        data = tomllib.loads(content.decode("utf-8", errors="replace"))
    except tomllib.TOMLDecodeError:
        return False
    tables = [data.get(key) for key in ("dependencies", "dev-dependencies", "build-dependencies")]
    tables.append(data.get("workspace", {}).get("dependencies"))
    tables += [target.get("dependencies") for target in data.get("target", {}).values() if isinstance(target, dict)]
    return "workspace" in data or any(tables)


def detect(files: dict[str, bytes | None]) -> list[str]:
    """Which ecosystems a project needs installed. `files` maps project-relative paths to content
    (content is needed for package.json, go.mod and Cargo.toml at the project root)."""
    found = []
    if (content := files.get("package.json")) and _node_needs_install(content):
        found.append("node")
    if (content := files.get("go.mod")) and _go_needs_install(content) and "vendor/modules.txt" not in files:
        found.append("go")
    if (content := files.get("Cargo.toml")) and _rust_needs_install(content):
        found.append("rust")
    return found


def describe(ecosystems: Iterable[str]) -> str:
    return ", ".join(LABELS[name] for name in normalize(list(ecosystems))) or "none"


def manifest_files(paths: Iterable[str]) -> list[str]:
    return sorted(path for path in paths if is_manifest(PurePosixPath(path).as_posix()))
