"""Compatibility with installs made before the project was renamed from MeshCompute to LendCompute.

Old settings (MESH_*), the old state folder (~/.meshcompute), old project files (mesh.toml, .meshignore)
and old job variables keep working, so nobody has to redo their setup after updating.
"""
from __future__ import annotations

import os
from collections.abc import MutableMapping
from pathlib import Path

OLD_PREFIX, NEW_PREFIX = "MESH_", "LEND_"
OLD_HOME, NEW_HOME = ".meshcompute", ".lendcompute"


def new_key(key: str) -> str:
    """MESH_SHARE_CPU_CORES -> LEND_SHARE_CPU_CORES; other names unchanged."""
    return NEW_PREFIX + key[len(OLD_PREFIX):] if key.startswith(OLD_PREFIX) else key


def adopt_old_settings(environ: MutableMapping[str, str] = os.environ) -> None:
    """Make MESH_* settings apply under their LEND_* names. A LEND_* value that is already set wins."""
    for key, value in list(environ.items()):
        if key.startswith(OLD_PREFIX):
            environ.setdefault(new_key(key), value)


def prefer_new(new: Path, old: Path) -> Path:
    """The new location, unless only the old one exists (an install from before the rename)."""
    return old if not new.exists() and old.exists() else new


def home_dir() -> Path:
    return prefer_new(Path.home() / NEW_HOME, Path.home() / OLD_HOME)


def job_aliases(env: dict[str, str]) -> dict[str, str]:
    """Old MESH_* names for the LEND_* variables a job sees, for scripts written before the rename."""
    return {OLD_PREFIX + key[len(NEW_PREFIX):]: value for key, value in env.items() if key.startswith(NEW_PREFIX)}
