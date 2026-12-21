"""Project bundles: a deterministic tar.gz of the files a job needs, plus the job spec (lc.toml)."""
from __future__ import annotations

import fnmatch
import gzip
import hashlib
import io
import os
import re
import tarfile
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from lc_agent import dependencies
from lc_agent.languages import LanguageError, detect, normalize
from lc_agent.legacy import prefer_new

MAX_BUNDLE_BYTES = 512 * 1024**2
DEFAULT_EXCLUDES = [
    ".git", ".hg", ".svn", ".venv", "venv", "__pycache__", "*.pyc", "node_modules", ".mypy_cache",
    ".pytest_cache", ".ruff_cache", ".ipynb_checkpoints", ".DS_Store", "lc-results", "lc-data", "mesh-results", "mesh-data", "*.db",
    # Never ship secrets to other people's machines.
    ".env", ".env.*", "*.pem", "*.key", ".ssh", ".aws", ".netrc", "node.json", "cli.env",
]


class BundleError(Exception):
    pass


# ---------------------------------------------------------------- spec

_SIZE = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*([kmgt]?)(i?b?)\s*$", re.IGNORECASE)
_DURATION = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*([smhd]?)\s*$", re.IGNORECASE)


def parse_memory(value: str | float) -> int:
    """'512M', '4GiB', '2g', 1073741824 -> bytes (binary units)."""
    if isinstance(value, (int, float)):
        return int(value)
    match = _SIZE.match(value)
    if not match:
        raise BundleError(f"cannot understand memory size {value!r} (try 512MiB or 4GiB)")
    number, unit = float(match[1]), match[2].lower()
    return int(number * 1024 ** {"": 0, "k": 1, "m": 2, "g": 3, "t": 4}[unit])


def parse_duration(value: str | float) -> int:
    """'90m', '6h', '1d', 3600 -> seconds."""
    if isinstance(value, (int, float)):
        return int(value)
    match = _DURATION.match(value)
    if not match:
        raise BundleError(f"cannot understand duration {value!r} (try 90m or 6h)")
    return int(float(match[1]) * {"": 1, "s": 1, "m": 60, "h": 3600, "d": 86400}[match[2].lower()])


@dataclass
class JobSpec:
    name: str | None = None
    command: list[str] | None = None
    cpus: int = 1
    memory: str | int = "1GiB"
    timeout: str | int = "1h"
    requirements: str | None = None
    setup: list[str] | None = None
    image: str | None = None
    # Languages the job needs (python, node, go, rust, java, c). None: detect from the command and files.
    languages: list[str] | str | None = None
    # Dependencies installed in the setup step (node, go, rust), true/false, or None to detect them.
    install: list[str] | str | bool | None = None
    env: dict[str, str] = field(default_factory=dict)
    exclude: list[str] = field(default_factory=list)

    @classmethod
    def load(cls, root: Path) -> JobSpec:
        path = prefer_new(root / "lc.toml", root / "mesh.toml")  # mesh.toml: before the rename
        if not path.exists():
            return cls()
        try:
            data = tomllib.loads(path.read_text(encoding="utf-8"))
        except tomllib.TOMLDecodeError as exc:
            raise BundleError(f"lc.toml: {exc}") from exc
        data = data.get("job", data)
        known = {key: data[key] for key in cls.__dataclass_fields__ if key in data}
        for key in ("command", "setup"):
            if isinstance(known.get(key), str):
                raise BundleError(f"lc.toml: {key} must be a list, e.g. [\"python\", \"train.py\"]")
        return cls(**known)

    def resolve_install(self, root: Path, files: list[Path]) -> bool:
        """Settle `install`: normalise what was given, or detect it from manifests. True if detected."""
        try:
            if self.install is not None:
                self.install = dependencies.normalize(self.install)
                return False
            roots = {"package.json", "go.mod", "Cargo.toml"}
            contents = {path.as_posix(): None for path in files}
            for name in roots & contents.keys():
                full = root / name
                if full.stat().st_size <= dependencies.MAX_MANIFEST_BYTES:
                    contents[name] = full.read_bytes()
            self.install = dependencies.detect(contents)
            return True
        except dependencies.DependencyError as exc:
            raise BundleError(str(exc)) from exc

    def resolve_languages(self, root: Path, files: list[Path]) -> bool:
        """Settle `languages` (and `install`): normalise what was given, or detect it. True if detected."""
        self.resolve_install(root, files)
        try:
            if self.image:
                self.languages = []
                return False
            if self.languages is not None:
                # Installing npm/Go/Cargo dependencies needs that language's toolchain.
                self.languages = normalize([*normalize(self.languages), *(self.install or [])])
                return False
            scripts = {}
            for path in files:
                relative = path.as_posix()
                readable = path.suffix == ".sh" or path.name in ("Makefile", "makefile")
                full = root / path
                scripts[relative] = full.read_bytes() if readable and full.stat().st_size < 1024**2 else None
            detected = detect(self.command, setup=self.setup, requirements=self.requirements, files=scripts)
            self.languages = normalize([*detected, *(self.install or [])])
            return True
        except LanguageError as exc:
            raise BundleError(str(exc)) from exc

    def request(self, bundle_sha256: str, name: str) -> dict:
        if not self.command:
            raise BundleError("no command: give one after `--` or set `command` in lc.toml")
        if self.languages is None or isinstance(self.languages, str):
            self.resolve_languages(Path("."), [])
        return {
            "name": (self.name or name)[:120], "required_cpu_cores": int(self.cpus),
            "required_memory_bytes": parse_memory(self.memory), "timeout_seconds": parse_duration(self.timeout),
            "bundle_sha256": bundle_sha256, "command": list(self.command), "requirements": self.requirements,
            "setup": list(self.setup) if self.setup else None, "image": self.image,
            "languages": list(self.languages or []), "install": list(self.install or []), "env": dict(self.env),
        }


# ---------------------------------------------------------------- bundle

def _ignore_patterns(root: Path, extra: list[str]) -> list[str]:
    patterns = DEFAULT_EXCLUDES + list(extra)
    for ignore_file in (root / ".lcignore", root / ".meshignore"):  # .meshignore: before the rename
        if ignore_file.exists():
            patterns += [line.strip() for line in ignore_file.read_text(encoding="utf-8").splitlines()
                         if line.strip() and not line.startswith("#")]
    return patterns


def _excluded(relative: str, patterns: list[str]) -> bool:
    parts = relative.split("/")
    for pattern in patterns:
        pattern = pattern.rstrip("/")
        if fnmatch.fnmatch(relative, pattern) or any(fnmatch.fnmatch(part, pattern) for part in parts):
            return True
    return False


def collect_files(root: Path, include: list[Path] | None = None, exclude: list[str] | None = None) -> list[Path]:
    """Files to ship, relative to root. With `include`, only those files (plus nothing else)."""
    root = root.resolve()
    patterns = _ignore_patterns(root, exclude or [])
    if include is not None:
        files = []
        for path in include:
            resolved = path.resolve()
            if not resolved.is_file():
                raise BundleError(f"{path} is not a file")
            if root not in resolved.parents:
                raise BundleError(f"{path} is outside the project folder {root}")
            files.append(resolved.relative_to(root))
        return sorted(set(files))
    files = []
    for current, dirs, names in os.walk(root):
        rel_dir = Path(current).relative_to(root)
        dirs[:] = sorted(d for d in dirs if not _excluded((rel_dir / d).as_posix(), patterns)
                         and not (Path(current) / d).is_symlink())
        for name in sorted(names):
            relative = rel_dir / name
            full = Path(current) / name
            if full.is_symlink() or not full.is_file() or _excluded(relative.as_posix(), patterns):
                continue
            files.append(relative)
    return files


@dataclass
class Bundle:
    data: bytes
    sha256: str
    files: int

    @property
    def size(self) -> int:
        return len(self.data)


def build_bundle(root: Path, files: list[Path], extra: dict[str, bytes] | None = None,
                 max_bytes: int = MAX_BUNDLE_BYTES) -> Bundle:
    """Deterministic: same content -> same bytes -> same SHA-256, so repeat uploads are skipped."""
    buffer = io.BytesIO()
    total = 0
    with gzip.GzipFile(fileobj=buffer, mode="wb", mtime=0, filename="") as gz, \
            tarfile.open(fileobj=gz, mode="w", format=tarfile.PAX_FORMAT) as tar:
        entries: list[tuple[str, bytes | Path]] = [(p.as_posix(), root / p) for p in files]
        entries += [(name, content) for name, content in (extra or {}).items()]
        for name, source in sorted(entries, key=lambda entry: entry[0]):
            if isinstance(source, Path):
                content = source.read_bytes()
                executable = os.access(source, os.X_OK)
            else:
                content, executable = source, False
            total += len(content)
            if total > max_bytes * 4:
                raise BundleError("project is too large; add a .lcignore or use exclude in lc.toml")
            info = tarfile.TarInfo(name)
            info.size, info.mtime, info.mode = len(content), 0, 0o755 if executable else 0o644
            tar.addfile(info, io.BytesIO(content))
    data = buffer.getvalue()
    if len(data) > max_bytes:
        raise BundleError(f"bundle is {len(data) / 1024**2:.0f} MiB; the limit is {max_bytes / 1024**2:.0f} MiB. "
                          "Exclude datasets and download them in a setup step instead.")
    return Bundle(data=data, sha256=hashlib.sha256(data).hexdigest(), files=len(entries))
