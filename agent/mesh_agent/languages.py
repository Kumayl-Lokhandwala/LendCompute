"""Language toolchains for job containers.

Every worker builds one small base image (Debian plus common CLI tools, no programming languages).
A job names the languages it needs; the worker builds an image for that exact set the first time a
job asks for it (layered on the base, so the base is stored once) and reuses it afterwards.

The Dockerfiles are generated here so that the base, every language and every combination stay in
step. `mesh-agent dockerfile python node` prints the one a worker would build.
"""
from __future__ import annotations

import re
import tempfile
from collections.abc import Iterable
from fnmatch import fnmatch
from pathlib import Path, PurePosixPath

# Bump when a fragment below changes, so workers build fresh images instead of reusing old ones.
VERSION = "0.3"
BASE_IMAGE = f"meshcompute/runner:{VERSION}"

# Canonical order: image names and Dockerfile layers follow it, so equal sets share cached layers.
LANGUAGES = ("python", "node", "go", "rust", "java", "c")
LABELS = {"python": "Python 3.12", "node": "Node.js (LTS)", "go": "Go", "rust": "Rust + Cargo",
          "java": "Java 21 (OpenJDK)", "c": "C/C++ (gcc, g++, make)"}
ALIASES = {
    "py": "python", "python3": "python",
    "js": "node", "nodejs": "node", "node.js": "node", "javascript": "node", "typescript": "node", "ts": "node",
    "golang": "go", "rs": "rust", "jdk": "java",
    "c++": "c", "cpp": "c", "cxx": "c", "cc": "c", "gcc": "c",
}

BASE_PACKAGES = ["ca-certificates", "git", "curl", "wget", "jq", "unzip", "zip", "xz-utils", "bzip2", "file", "less", "procps", "sqlite3", "tzdata", "netbase"]
# Shared libraries the official Python build links against (its /usr/local is copied onto the base).
PYTHON_LIBS = ["libbz2-1.0", "libffi8", "liblzma5", "libncursesw6", "libreadline8t64", "libsqlite3-0", "libssl3t64", "libuuid1", "zlib1g", "libexpat1", "libgdbm6t64", "libgdbm-compat4t64", "libdb5.3t64"]
APT_PACKAGES = {"python": PYTHON_LIBS, "node": ["libatomic1"], "rust": ["build-essential"], "java": ["default-jdk-headless"],
                "c": ["build-essential", "pkg-config"]}
STAGES = {"python": "python:3.12-slim-trixie", "node": "node:lts-trixie-slim", "go": "golang:1-trixie",
          "rust": "rust:1-slim-trixie"}
COPIES = {
    "python": ["COPY --from=python /usr/local/ /usr/local/", "RUN ldconfig"],
    "node": ["COPY --from=node /usr/local/bin/node /usr/local/bin/node",
             "COPY --from=node /usr/local/lib/node_modules /usr/local/lib/node_modules",
             ("RUN ln -s ../lib/node_modules/npm/bin/npm-cli.js /usr/local/bin/npm"
             " && ln -s ../lib/node_modules/npm/bin/npx-cli.js /usr/local/bin/npx")],
    "go": ["COPY --from=go /usr/local/go /usr/local/go"],
    "rust": ["COPY --from=rust /usr/local/rustup /usr/local/rustup",
             "COPY --from=rust /usr/local/cargo /usr/local/cargo"],
}
# The container is read-only at run time: toolchains live under /usr/local and caches go to HOME
# (scratch). GOTOOLCHAIN=local stops Go downloading toolchains. RUSTUP_TOOLCHAIN is left unset on
# purpose: naming a channel makes rustup try to update it, which fails on a read-only filesystem.
ENVS = {
    "python": ["LANG=C.UTF-8"],
    "node": ["NPM_CONFIG_UPDATE_NOTIFIER=false", "NPM_CONFIG_FUND=false"],
    "go": ["GOTOOLCHAIN=local", "GOTELEMETRY=off"],
    "rust": ["RUSTUP_HOME=/usr/local/rustup"],
}
PATHS = {"go": "/usr/local/go/bin", "rust": "/usr/local/cargo/bin"}


class LanguageError(ValueError):
    pass


def normalize(names: Iterable[str] | str | None) -> list[str]:
    """['C++', 'py', 'python'] -> ['python', 'c'] (canonical names, canonical order)."""
    if names is None:
        return []
    if isinstance(names, str):
        names = re.split(r"[,\s]+", names)
    chosen = set()
    for raw in names:
        name = raw.strip().lower()
        if not name or name == "none":  # "none": only the base image's CLI tools
            continue
        name = ALIASES.get(name, name)
        if name not in LANGUAGES:
            raise LanguageError(f"unknown language {raw!r}; choose from {', '.join(LANGUAGES)}")
        chosen.add(name)
    return [name for name in LANGUAGES if name in chosen]


def image_for(languages: Iterable[str]) -> str:
    chosen = normalize(languages)
    return f"meshcompute/runner-{'-'.join(chosen)}:{VERSION}" if chosen else BASE_IMAGE


def base_dockerfile() -> str:
    return "\n".join([
        "# MeshCompute base runner: common CLI tools, no programming languages.",
        "FROM debian:trixie-slim",
        "RUN apt-get update && apt-get install -y --no-install-recommends " + " ".join(BASE_PACKAGES)
        + " && rm -rf /var/lib/apt/lists/* /usr/share/doc /usr/share/man /usr/share/info",
        "RUN useradd --uid 10001 --no-create-home --shell /usr/sbin/nologin meshjob",
        "USER 10001:10001",
        "WORKDIR /job",
        "",
    ])


def dockerfile(languages: Iterable[str], base: str = BASE_IMAGE) -> str:
    chosen = normalize(languages)
    if not chosen:
        return base_dockerfile()
    lines = [f"# MeshCompute runner for: {', '.join(LABELS[name] for name in chosen)}"]
    lines += [f"FROM {STAGES[name]} AS {name}" for name in chosen if name in STAGES]
    lines += [f"FROM {base}", "USER root"]
    packages = list(dict.fromkeys(pkg for name in chosen for pkg in APT_PACKAGES.get(name, [])))
    if packages:
        # The JDK's installer expects man-page folders, which slim images (and the base) leave out.
        lines.append("RUN mkdir -p /usr/share/man/man1 && apt-get update"
                     " && apt-get install -y --no-install-recommends " + " ".join(packages)
                     + " && rm -rf /var/lib/apt/lists/* /usr/share/doc /usr/share/man /usr/share/info")
    for name in chosen:
        lines += COPIES.get(name, [])
    envs = [env for name in chosen for env in ENVS.get(name, [])]
    # One PATH entry: within a single ENV line, $PATH expands to the value from before the line.
    if paths := [PATHS[name] for name in chosen if name in PATHS]:
        envs.append(f"PATH={':'.join(paths)}:$PATH")
    if envs:
        lines.append("ENV " + " ".join(envs))
    lines += ["USER 10001:10001", "WORKDIR /job", ""]
    return "\n".join(lines)


def build_command(runtime_cmd, tag: str, text: str) -> tuple[list[str], tempfile.TemporaryDirectory]:
    """The `docker/podman build` command for a generated Dockerfile (empty build context).

    Returns the command and the temporary directory holding the Dockerfile; keep it until the build ends.
    """
    context = tempfile.TemporaryDirectory(prefix="mesh-image-")
    path = Path(context.name) / "Dockerfile"
    path.write_text(text, encoding="utf-8")
    return runtime_cmd("build", "-t", tag, "-f", str(path), context.name), context


# ---------------------------------------------------------------- detection (used by the CLI and SDK)

COMMAND_WORDS = {
    "python": "python", "python3": "python", "pip": "python", "pip3": "python",
    "node": "node", "npm": "node", "npx": "node",
    "go": "go", "cargo": "rust", "rustc": "rust",
    "java": "java", "javac": "java", "jar": "java",
    "gcc": "c", "g++": "c", "cc": "c", "c++": "c", "make": "c",
}
SHELLS = {"sh", "bash", "dash"}
FILE_MARKERS = {
    "python": ["*.py", "requirements*.txt", "pyproject.toml"],
    "node": ["package.json", "*.js", "*.mjs", "*.cjs"],
    "go": ["go.mod", "*.go"],
    "rust": ["Cargo.toml", "*.rs"],
    "java": ["*.java", "*.jar"],
    "c": ["Makefile", "makefile", "*.c", "*.cc", "*.cpp", "*.cxx", "*.h", "*.hpp"],
}
_TOKEN = re.compile(r"[A-Za-z0-9_.+/-]+")


def _words(text: str) -> set[str]:
    return {PurePosixPath(token).name for token in _TOKEN.findall(text)}


def detect(command: list[str] | None, *, setup: list[str] | None = None, requirements: str | None = None,
           files: dict[str, bytes | None] | None = None) -> list[str]:
    """Guess the languages a job needs from its commands and, failing that, its files.

    `files` maps project-relative paths to their content (content is only needed for shell scripts).
    """
    files = files or {}
    found: set[str] = {"python"} if requirements else set()
    needs_files = False
    for argv in (command, setup):
        if not argv:
            continue
        first = PurePosixPath(argv[0]).name
        if first in COMMAND_WORDS:
            found.add(COMMAND_WORDS[first])
        if first in SHELLS or first == "make":
            # A shell or make: look at what the command line, its script or the Makefile runs.
            text = " ".join(argv[1:])
            scripts = [arg.removeprefix("./") for arg in argv[1:] if arg.endswith(".sh")]
            if first == "make":
                scripts += ["Makefile", "makefile"]
            for script in scripts:
                if content := files.get(script):
                    text += " " + content.decode("utf-8", errors="replace")
            found |= {COMMAND_WORDS[word] for word in _words(text) if word in COMMAND_WORDS}
        elif first not in COMMAND_WORDS:
            needs_files = True  # a program from the project, e.g. ./simulate: go by its source files
    if needs_files or not found:
        for name, patterns in FILE_MARKERS.items():
            if any(fnmatch(PurePosixPath(path).name, pattern) for path in files for pattern in patterns):
                found.add(name)
    return normalize(found)


def describe(languages: Iterable[str]) -> str:
    chosen = normalize(languages)
    return ", ".join(LABELS[name] for name in chosen) if chosen else "none (base image)"

