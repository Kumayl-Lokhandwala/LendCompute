"""Runs one project job inside a Docker or Podman container.

Layout inside the container:
    /job/src         the uploaded project (writable copy; not returned)
    /job/input       input.json for this job (read-only)
    /job/env         cached virtualenv + LEND_CACHE_DIR from the setup step (read-only when running)
    /job/output      returned to the submitter as output.tar.gz          ($LEND_OUTPUT_DIR)
    /job/checkpoint  saved periodically and when the job is preempted,
                     restored when it resumes on another machine          ($LEND_CHECKPOINT_DIR)
    /job/scratch     HOME and TMPDIR; discarded

Two phases:
    setup  (optional, only if the owner set LEND_ALLOW_SETUP): `pip install -r requirements` and/or the
           job's setup command, WITH network. Cached per (image, requirements, setup command).
    run    the job's command, with NO network.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import tarfile
import tempfile
import threading
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from .dependencies import manifest_files
from .languages import build_command, describe, dockerfile, image_for, normalize
from .legacy import job_aliases
from .policy import Policy, state_dir
from .runtime import JOB_LABEL, Runtime

LOG_FORWARD_SECONDS = 2.0
MONITOR_SECONDS = 15.0
STOP_GRACE_SECONDS = 30
TAIL_BYTES = 16_384
MAX_LOCAL_LOG_BYTES = 200 * 1024**2
CHECKPOINT_SYNC_SECONDS = float(os.getenv("LEND_CHECKPOINT_SYNC_SECONDS", "600"))
SETUP_TIMEOUT_SECONDS = float(os.getenv("LEND_SETUP_TIMEOUT_MINUTES", "30")) * 60
IMAGE_BUILD_TIMEOUT_SECONDS = float(os.getenv("LEND_IMAGE_BUILD_MINUTES", "30")) * 60
MAX_EXTRACT_BYTES = 4 * 1024**3
ENV_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")
RESERVED_ENV = {"PATH", "HOME", "VIRTUAL_ENV", "PYTHONPATH", "LD_PRELOAD", "LD_LIBRARY_PATH", "USER"}

# Points a job at the environment its setup step built (all read-only at run time, and offline).
ENV_ACTIVATE = """
if [ -d /job/env/venv/bin ]; then export PATH="/job/env/venv/bin:$PATH" VIRTUAL_ENV=/job/env/venv; fi
if [ -d /job/env/node/node_modules ]; then
  [ -e /job/src/node_modules ] || ln -s /job/env/node/node_modules /job/src/node_modules 2>/dev/null || true
  export PATH="/job/env/node/node_modules/.bin:$PATH"
fi
if [ -d /job/env/go/mod ]; then export GOMODCACHE=/job/env/go/mod GOPROXY=off GOSUMDB=off; fi
if [ -f /job/env/cargo/config.toml ]; then
  mkdir -p "$HOME/.cargo" && cp /job/env/cargo/config.toml "$HOME/.cargo/config.toml"
  [ -f /job/src/Cargo.lock ] || cp /job/env/cargo/Cargo.lock /job/src/Cargo.lock 2>/dev/null || true
  export CARGO_NET_OFFLINE=true
fi
"""
RUN_WRAPPER = 'umask 0000\n' + ENV_ACTIVATE + 'exec "$@"\n'
# The setup step: network on, project read-only, everything it installs goes to /job/env.
SETUP_WRAPPER = """umask 0000
set -e
mkdir -p /job/env/cache "$TMPDIR"
if [ -n "$LEND_REQUIREMENTS" ]; then
  echo "[lc] installing $LEND_REQUIREMENTS"
  python -m venv /job/env/venv
  /job/env/venv/bin/pip install --no-input --disable-pip-version-check -r "/job/src/$LEND_REQUIREMENTS"
fi
for ecosystem in $LEND_INSTALL; do
  case "$ecosystem" in
  node)
    echo "[lc] installing npm packages from package.json"
    mkdir -p /job/env/node
    for file in package.json package-lock.json npm-shrinkwrap.json .npmrc; do
      if [ -f "/job/src/$file" ]; then cp "/job/src/$file" /job/env/node/; fi
    done
    if [ -f /job/env/node/package-lock.json ] || [ -f /job/env/node/npm-shrinkwrap.json ]; then
      (cd /job/env/node && npm ci --no-audit --no-fund)
    else
      (cd /job/env/node && npm install --no-audit --no-fund)
    fi
    ;;
  go)
    echo "[lc] downloading Go modules from go.mod"
    mkdir -p /job/env/go/mod
    # -modcacherw: leave the module cache deletable, so old environments can be evicted.
    (cd /job/src && GOMODCACHE=/job/env/go/mod GOFLAGS=-modcacherw go mod download)
    ;;
  rust)
    echo "[lc] vendoring Cargo crates from Cargo.toml"
    # cargo vendor may write Cargo.lock, and the project is read-only here: work on a copy.
    rm -rf /job/scratch/cargo-project && mkdir -p /job/scratch/cargo-project /job/env/cargo
    (cd /job/src && tar --exclude=./target -cf - .) | (cd /job/scratch/cargo-project && tar -xf -)
    (cd /job/scratch/cargo-project && cargo vendor --versioned-dirs /job/env/cargo/vendor > /job/env/cargo/config.toml)
    cp /job/scratch/cargo-project/Cargo.lock /job/env/cargo/Cargo.lock
    rm -rf /job/scratch/cargo-project
    ;;
  esac
done
""" + ENV_ACTIVATE + """if [ "$#" -gt 0 ]; then echo "[lc] running setup command"; "$@"; fi
"""


# Several jobs can run at once on a machine: serialise building each cached environment, and never
# evict an environment that a running job is using.
_ENV_GUARD = threading.Lock()
_ENV_KEY_LOCKS: dict[str, threading.Lock] = {}
_ENVS_IN_USE: dict[Path, int] = {}


def _env_lock(key: str) -> threading.Lock:
    with _ENV_GUARD:
        return _ENV_KEY_LOCKS.setdefault(key, threading.Lock())


_BUILD_LOCKS: dict[str, threading.Lock] = {}


def _build_lock(tag: str) -> threading.Lock:
    """Jobs needing the same language image wait for one build instead of building it twice."""
    with _ENV_GUARD:
        return _BUILD_LOCKS.setdefault(tag, threading.Lock())


def _use_env(path: Path, delta: int) -> None:
    with _ENV_GUARD:
        count = _ENVS_IN_USE.get(path, 0) + delta
        if count > 0:
            _ENVS_IN_USE[path] = count
        else:
            _ENVS_IN_USE.pop(path, None)


class JobPreempted(Exception):
    """The job was stopped because the owner needs the machine back, or the coordinator cancelled it."""


class JobAPI(Protocol):
    def download_bundle(self, dest: Path) -> None: ...
    def download_checkpoint(self, dest: Path) -> None: ...
    def post_logs(self, data: bytes) -> None: ...
    def upload_output(self, path: Path) -> None: ...
    def upload_checkpoint(self, path: Path) -> None: ...


# ---------------------------------------------------------------- filesystem helpers

def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def dir_size(path: Path) -> int:
    total = 0
    for root, _dirs, files in os.walk(path, onerror=lambda _e: None):
        for name in files:
            try:
                total += os.lstat(os.path.join(root, name)).st_size
            except OSError:
                pass
    return total


def fingerprint(path: Path) -> tuple[int, int, float]:
    count, size, latest = 0, 0, 0.0
    for root, _dirs, files in os.walk(path, onerror=lambda _e: None):
        for name in files:
            try:
                stat = os.lstat(os.path.join(root, name))
            except OSError:
                continue
            count, size, latest = count + 1, size + stat.st_size, max(latest, stat.st_mtime)
    return count, size, latest


def open_to_container(path: Path) -> None:
    """Job containers run as an unprivileged user (uid 10001) that differs from the host user.
    The job's own directories are made world-writable; their parent (~/.lendcompute) stays 0700."""
    for root, dirs, files in os.walk(path):
        for name in dirs:
            os.chmod(os.path.join(root, name), 0o777)
        for name in files:
            full = os.path.join(root, name)
            if not os.path.islink(full):
                os.chmod(full, 0o666)
    os.chmod(path, 0o777)


def safe_extract(archive: Path, dest: Path, max_bytes: int = MAX_EXTRACT_BYTES) -> None:
    """Extract regular files and directories only; refuse links, devices and paths outside dest."""
    try:
        with tarfile.open(archive, "r:gz") as tar:
            members, total = [], 0
            for member in tar:
                if not (member.isfile() or member.isdir()):
                    continue
                total += member.size
                if total > max_bytes:
                    raise ValueError("archive expands beyond the allowed size")
                members.append(member)
            tar.extractall(dest, members=members, filter="data")
    except tarfile.TarError as exc:  # includes FilterError: absolute paths, "..", unsafe members
        raise ValueError(f"unsafe or corrupt archive: {exc}") from exc


def make_tar(source: Path, dest: Path) -> bool:
    """Pack a directory (regular files only). Returns False if there was nothing to pack."""
    paths = []
    for root, dirs, files in os.walk(source):
        dirs.sort()
        for name in sorted(files):
            full = Path(root) / name
            if full.is_file() and not full.is_symlink():
                paths.append(full)
    if not paths:
        return False

    def clean(info: tarfile.TarInfo) -> tarfile.TarInfo:
        info.uid = info.gid = 0
        info.uname = info.gname = ""
        info.mode = 0o644
        return info

    with tarfile.open(dest, "w:gz", compresslevel=6) as tar:
        for path in paths:
            tar.add(path, arcname=str(path.relative_to(source)), recursive=False, filter=clean)
    return True


def remove_tree(path: Path, runtime: Runtime | None = None, image: str | None = None) -> None:
    """Delete a job directory. Files a container created may be owned by a mapped uid the host user
    cannot delete (rootless Podman on Linux); fall back to deleting them from inside a container."""
    shutil.rmtree(path, ignore_errors=True)
    if path.exists() and runtime is not None and image:
        try:
            runtime.run("run", "--rm", "--pull=never", "--network=none", "--user=0",
                        "--mount", f"type=bind,source={path},target=/w", image,
                        "sh", "-c", "rm -rf /w/* /w/.[!.]* 2>/dev/null; true", timeout=300)
        except (OSError, subprocess.SubprocessError):  # best effort cleanup
            pass
        shutil.rmtree(path, ignore_errors=True)


# ---------------------------------------------------------------- logs

class LogForwarder:
    """Ships new bytes of the local job log to the coordinator every couple of seconds."""

    def __init__(self, path: Path, api: JobAPI):
        self.path, self.api, self.offset = path, api, 0
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._loop, daemon=True, name="log-forwarder")

    def start(self) -> None:
        self._thread.start()

    def _flush(self) -> None:
        try:
            with self.path.open("rb") as handle:
                handle.seek(self.offset)
                while chunk := handle.read(512 * 1024):
                    self.api.post_logs(chunk)
                    self.offset += len(chunk)
        except Exception:  # noqa: BLE001, S110 - network hiccups: the same bytes are retried next tick
            pass

    def _loop(self) -> None:
        while not self._stop.wait(LOG_FORWARD_SECONDS):
            self._flush()

    def stop(self) -> None:
        self._stop.set()
        self._thread.join(timeout=5)
        self._flush()


# ---------------------------------------------------------------- the job

@dataclass
class Paths:
    root: Path
    src: Path
    input: Path
    output: Path
    checkpoint: Path
    scratch: Path
    log: Path

    @classmethod
    def create(cls, job_id: str) -> Paths:
        base = state_dir() / "jobs"
        base.mkdir(parents=True, exist_ok=True)
        os.chmod(state_dir(), 0o700)
        root = Path(tempfile.mkdtemp(prefix=f"{job_id[:8]}-", dir=base))
        paths = cls(root, root / "src", root / "input", root / "output", root / "checkpoint",
                    root / "scratch", root / "job.log")
        for directory in (paths.src, paths.input, paths.output, paths.checkpoint, paths.scratch / "tmp"):
            directory.mkdir(parents=True, exist_ok=True)
        paths.log.touch()
        return paths


def safe_env(env: dict) -> dict[str, str]:
    return {key: str(value) for key, value in (env or {}).items()
            if ENV_NAME.match(key) and key.upper() not in RESERVED_ENV and not key.upper().startswith("LEND_")}


def env_cache_key(job: dict, image: str, src: Path) -> str:
    requirements = job.get("requirements")
    req_hash = sha256_file(src / requirements) if requirements and (src / requirements).is_file() else ""
    install = job.get("install") or []
    # Any change to a manifest or lockfile means a fresh install.
    manifests = {}
    if install:
        files = [path.relative_to(src).as_posix() for path in src.rglob("*") if path.is_file()]
        manifests = {name: sha256_file(src / name) for name in manifest_files(files)}
    material = json.dumps({"image": image, "requirements": req_hash, "setup": job.get("setup"),
                           "install": install, "manifests": manifests}, sort_keys=True)
    return hashlib.sha256(material.encode()).hexdigest()[:32]


class JobRun:
    def __init__(self, job: dict, runtime: Runtime, policy: Policy, api: JobAPI, cancel: threading.Event):
        self.job, self.runtime, self.policy, self.api, self.cancel = job, runtime, policy, api, cancel
        self.job_id = job["job_id"]
        self.languages = normalize(job.get("languages") or [])
        self.image = job.get("image") or (image_for(self.languages) if self.languages else policy.runner_image)
        self.cpus = max(1, int(job["required_cpu_cores"]))
        self.memory = int(job["required_memory_bytes"])
        self.timeout = min(int(job.get("timeout_seconds") or 3600), policy.max_job_seconds)
        self.paths: Paths | None = None
        self._last_checkpoint: tuple[int, int, float] | None = None

    # -- logging
    def note(self, message: str) -> None:
        assert self.paths is not None
        with self.paths.log.open("ab") as handle:
            handle.write(f"[lc] {message}\n".encode())

    # -- container plumbing
    def container_command(self, name: str, argv: list[str], *, network: bool, mounts: list[tuple[Path, str, bool]],
                          env: dict[str, str], memory: int) -> list[str]:
        args = ["run", "--rm", f"--name={name}", f"--label={JOB_LABEL}={self.job_id}", "--pull=never"]
        if not network:
            args.append("--network=none")
        args += [f"--cpus={self.cpus}", f"--memory={memory}", "--pids-limit=1024", "--read-only",
                 "--tmpfs", "/tmp:rw,noexec,nosuid,size=256m", "--cap-drop=ALL",
                 "--security-opt=no-new-privileges", "--user=10001:10001", "--workdir=/job/src"]
        for source, target, readonly in mounts:
            args += ["--mount", f"type=bind,source={source},target={target}" + (",readonly" if readonly else "")]
        for key, value in env.items():
            args += ["-e", f"{key}={value}"]
        return self.runtime.cmd(*args, self.image, *argv)

    def supervise(self, command: list[str], name: str, timeout: float, watch: list[Path],
                  sync_checkpoints: bool) -> tuple[int | None, str | None]:
        """Run a container to completion. Returns (exit_code, error). Raises JobPreempted."""
        assert self.paths is not None
        with self.paths.log.open("ab") as log:
            process = subprocess.Popen(command, stdout=log, stderr=subprocess.STDOUT)
        deadline = time.monotonic() + timeout
        next_check = time.monotonic() + MONITOR_SECONDS
        next_sync = time.monotonic() + CHECKPOINT_SYNC_SECONDS
        error: str | None = None
        while process.poll() is None:
            if self.cancel.is_set():
                self.note("stopping: the machine is needed back (sending SIGTERM, then SIGKILL after "
                          f"{STOP_GRACE_SECONDS}s)")
                self._stop(process, name)
                if sync_checkpoints:
                    self.sync_checkpoint()
                raise JobPreempted()
            current = time.monotonic()
            if current > deadline:
                error = f"timed out after {timeout / 60:.0f} minutes"
            elif current >= next_check:
                next_check = current + MONITOR_SECONDS
                used = sum(dir_size(path) for path in watch)
                if used > self.policy.max_job_disk_bytes:
                    error = f"used {used / 1024**3:.1f} GiB of disk, over this machine's limit"
                elif self.paths.log.stat().st_size > MAX_LOCAL_LOG_BYTES:
                    error = "produced more than 200 MiB of log output"
            if error is None and sync_checkpoints and current >= next_sync:
                next_sync = current + CHECKPOINT_SYNC_SECONDS
                self.sync_checkpoint()
            if error:
                self.note(f"stopping: {error}")
                self._stop(process, name)
                return None, error
            time.sleep(0.5)
        return process.returncode, None

    def _stop(self, process: subprocess.Popen, name: str) -> None:
        self.runtime.stop(name, STOP_GRACE_SECONDS)
        try:
            process.wait(timeout=STOP_GRACE_SECONDS + 30)
        except subprocess.TimeoutExpired:
            self.runtime.kill(name)
            process.kill()
            process.wait()

    # -- checkpoints
    def restore_checkpoint(self) -> None:
        assert self.paths is not None
        expected = self.job.get("checkpoint_sha256")
        if not expected:
            return
        archive = self.paths.root / "checkpoint-in.tar.gz"
        self.api.download_checkpoint(archive)
        if sha256_file(archive) != expected:
            raise ValueError("checkpoint download is corrupt")
        safe_extract(archive, self.paths.checkpoint)
        archive.unlink()
        self._last_checkpoint = fingerprint(self.paths.checkpoint)
        self.note("restored the latest checkpoint from a previous attempt")

    def sync_checkpoint(self) -> None:
        """Upload the checkpoint directory if it changed since the last upload."""
        assert self.paths is not None
        current = fingerprint(self.paths.checkpoint)
        if current[0] == 0 or current == self._last_checkpoint:
            return
        archive = self.paths.root / "checkpoint-out.tar.gz"
        try:
            if make_tar(self.paths.checkpoint, archive):
                self.api.upload_checkpoint(archive)
                self._last_checkpoint = current
                self.note(f"checkpoint saved ({current[1] / 1024**2:.1f} MiB)")
        except Exception as exc:  # noqa: BLE001 - a failed sync must not kill the job
            self.note(f"checkpoint upload failed: {exc}")
        finally:
            archive.unlink(missing_ok=True)

    # -- phases
    def ensure_image(self) -> None:
        if self.languages and not self.job.get("image"):
            missing = [name for name in self.languages if name not in self.policy.languages]
            if missing:
                raise ValueError(f"this machine doesn't offer {', '.join(missing)} (LEND_LANGUAGES)")
            with _build_lock(self.image):
                if not self.runtime.image_exists(self.image):
                    self.note(f"building the image for {describe(self.languages)}: the first job here that "
                              "needs it, so this takes a few minutes; later jobs reuse it")
                    self.build_image(dockerfile(self.languages, base=self.policy.runner_image))
                    self.note(f"built image {self.image}")
            return
        if self.image not in self.policy.allowed_images:
            raise ValueError(f"image {self.image} is not allowed on this machine")
        if self.runtime.image_exists(self.image):
            return
        if self.image == self.policy.runner_image:
            raise ValueError(f"runner image {self.image} is not built on this machine (run `lc setup worker`)")
        self.note(f"pulling allowed image {self.image}")
        if not self.runtime.pull(self.image):
            raise ValueError(f"could not pull image {self.image}")

    def build_image(self, text: str) -> None:
        """Build a language image on the host (the engine downloads toolchains; jobs never get network)."""
        assert self.paths is not None
        command, context = build_command(self.runtime.cmd, self.image, text)
        with context, self.paths.log.open("ab") as log:
            process = subprocess.Popen(command, stdout=log, stderr=subprocess.STDOUT)
            deadline = time.monotonic() + IMAGE_BUILD_TIMEOUT_SECONDS
            while process.poll() is None:
                if self.cancel.is_set() or time.monotonic() > deadline:
                    process.terminate()
                    try:
                        process.wait(timeout=30)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait()
                    if self.cancel.is_set():
                        raise JobPreempted()
                    raise ValueError(f"building the image took over {IMAGE_BUILD_TIMEOUT_SECONDS / 60:.0f} minutes "
                                     "(LEND_IMAGE_BUILD_MINUTES)")
                time.sleep(0.5)
        if process.returncode != 0:
            raise ValueError(f"building image {self.image} failed (exit code {process.returncode}); see the job log")

    def prepare_environment(self) -> Path | None:
        """Run the setup phase if the job needs one; return the cached environment directory."""
        assert self.paths is not None
        if not self.job.get("requirements") and not self.job.get("setup") and not self.job.get("install"):
            return None
        if not self.policy.allow_setup:
            raise ValueError("this machine does not allow setup steps (LEND_ALLOW_SETUP)")
        envs = state_dir() / "envs"
        envs.mkdir(parents=True, exist_ok=True)
        key = env_cache_key(self.job, self.image, self.paths.src)
        with _env_lock(key):
            env_dir = self._build_environment(envs, key)
        _use_env(env_dir, +1)
        return env_dir

    def _build_environment(self, envs: Path, key: str) -> Path:
        assert self.paths is not None
        env_dir = envs / key
        marker = env_dir / ".complete"
        if marker.exists():
            marker.touch()
            self.note(f"reusing cached environment {key[:12]}")
            return env_dir
        remove_tree(env_dir, self.runtime, self.policy.runner_image)
        env_dir.mkdir()
        os.chmod(env_dir, 0o777)
        pip_cache = state_dir() / "pip-cache"
        pip_cache.mkdir(exist_ok=True)
        os.chmod(pip_cache, 0o777)
        self.note(f"setting up environment {key[:12]} (network allowed for this step only)")
        name = f"lc-setup-{uuid.uuid4().hex[:12]}"
        env = {"HOME": "/job/scratch", "TMPDIR": "/job/scratch/tmp", "PIP_CACHE_DIR": "/job/pip-cache",
               "LEND_CACHE_DIR": "/job/env/cache", "LEND_REQUIREMENTS": self.job.get("requirements") or "",
               "LEND_INSTALL": " ".join(self.job.get("install") or []), "PYTHONUNBUFFERED": "1",
               # npm's download cache survives between environments, like pip's.
               "NPM_CONFIG_CACHE": "/job/pip-cache/npm"}
        command = self.container_command(
            name, ["sh", "-c", SETUP_WRAPPER, "sh", *(self.job.get("setup") or [])], network=True,
            mounts=[(self.paths.src, "/job/src", True), (env_dir, "/job/env", False),
                    (self.paths.scratch, "/job/scratch", False), (pip_cache, "/job/pip-cache", False)],
            env=env, memory=max(self.memory, 1024**3))
        code, error = self.supervise(command, name, SETUP_TIMEOUT_SECONDS, [env_dir, self.paths.scratch], False)
        if error or code != 0:
            remove_tree(env_dir, self.runtime, self.policy.runner_image)
            raise ValueError(f"setup step failed ({error or f'exit code {code}'}); see the job log")
        marker.touch()
        self.evict_environments(keep=env_dir)
        return env_dir

    def evict_environments(self, keep: Path) -> None:
        with _ENV_GUARD:
            in_use = set(_ENVS_IN_USE)
        envs = [path for path in (state_dir() / "envs").iterdir()
                if (path / ".complete").exists() and path != keep and path not in in_use]
        envs.sort(key=lambda path: (path / ".complete").stat().st_mtime)
        total = dir_size(state_dir() / "envs")
        while envs and total > self.policy.max_env_cache_bytes:
            oldest = envs.pop(0)
            total -= dir_size(oldest)
            remove_tree(oldest, self.runtime, self.policy.runner_image)

    def execute(self) -> dict:
        self.paths = paths = Paths.create(self.job_id)
        forwarder = LogForwarder(paths.log, self.api)
        forwarder.start()
        env_dir: Path | None = None
        try:
            self.ensure_image()
            archive = paths.root / "bundle.tar.gz"
            self.api.download_bundle(archive)
            if sha256_file(archive) != self.job["bundle_sha256"]:
                raise ValueError("bundle download is corrupt")
            safe_extract(archive, paths.src)
            archive.unlink()
            (paths.input / "input.json").write_text(json.dumps(self.job.get("input")), encoding="utf-8")
            self.restore_checkpoint()
            for directory in (paths.src, paths.input, paths.output, paths.checkpoint, paths.scratch):
                open_to_container(directory)
            env_dir = self.prepare_environment()

            name = f"lc-job-{uuid.uuid4().hex[:12]}"
            env = {
                "HOME": "/job/scratch", "TMPDIR": "/job/scratch/tmp", "PYTHONUNBUFFERED": "1",
                "LEND_JOB_ID": self.job_id, "LEND_ATTEMPT": str(self.job.get("attempts", 1)),
                "LEND_INPUT": "/job/input/input.json", "LEND_OUTPUT_DIR": "/job/output",
                "LEND_CHECKPOINT_DIR": "/job/checkpoint", "LEND_CACHE_DIR": "/job/env/cache",
                "LEND_CPUS": str(self.cpus), "OMP_NUM_THREADS": str(self.cpus),
                "MKL_NUM_THREADS": str(self.cpus),
            }
            env = {**env, **job_aliases(env), **safe_env(self.job.get("env") or {})}
            mounts = [(paths.src, "/job/src", False), (paths.input, "/job/input", True),
                      (paths.output, "/job/output", False), (paths.checkpoint, "/job/checkpoint", False),
                      (paths.scratch, "/job/scratch", False)]
            if env_dir is not None:
                mounts.append((env_dir, "/job/env", True))
            command = self.container_command(name, ["sh", "-c", RUN_WRAPPER, "sh", *self.job["command"]],
                                             network=False, mounts=mounts, env=env, memory=self.memory)
            self.note(f"running: {' '.join(self.job['command'])[:300]}")
            run_start = paths.log.stat().st_size
            code, error = self.supervise(command, name, self.timeout,
                                         [paths.src, paths.output, paths.checkpoint, paths.scratch], True)
            if code is not None:
                self.note(f"exited with code {code}")
            tail = self._tail(run_start)
            output = paths.root / "output.tar.gz"
            if make_tar(paths.output, output):
                self.note(f"uploading outputs ({output.stat().st_size / 1024**2:.1f} MiB compressed)")
                self.api.upload_output(output)
            if code not in (0, None) and error is None:
                error = f"exited with code {code}"
            return {"exit_code": code, "result": tail, "error": error}
        finally:
            forwarder.stop()
            if env_dir is not None:
                _use_env(env_dir, -1)
            remove_tree(paths.root, self.runtime, self.policy.runner_image)

    def _tail(self, start: int) -> str:
        assert self.paths is not None
        size = self.paths.log.stat().st_size
        with self.paths.log.open("rb") as handle:
            handle.seek(max(start, size - TAIL_BYTES))
            return handle.read().decode("utf-8", errors="replace")
