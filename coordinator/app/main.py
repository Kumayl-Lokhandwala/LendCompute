"""LendCompute coordinator: node registry, approval, scheduling, artifacts and logs.

Run it bound to 127.0.0.1 and publish it to friends with `tailscale serve` (see docs/SETUP.md).
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import secrets
import sqlite3
import tempfile
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Annotated, Any

from fastapi import FastAPI, Header, HTTPException, Query, Request, Response
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field, StringConstraints, field_validator, model_validator

REPO_ROOT = Path(__file__).resolve().parents[2]
# Admin token: CLI, dashboard, job submission, node approval. Keep it to yourself.
TOKEN = os.getenv("LEND_API_TOKEN", "")
# Join token: given to friends so their agents can *request* to join. It grants nothing else;
# a node can receive work only after an admin approves it.
JOIN_TOKEN = os.getenv("LEND_JOIN_TOKEN", "")


def _default(new: str, old: str) -> Path:
    """The new default location, unless only the one from before the rename (MeshCompute) exists."""
    return REPO_ROOT / old if not (REPO_ROOT / new).exists() and (REPO_ROOT / old).exists() else REPO_ROOT / new


DB_PATH = Path(os.getenv("LEND_DB_PATH") or _default("lendcompute.db", "meshcompute.db"))
DATA_DIR = Path(os.getenv("LEND_DATA_DIR") or _default("lc-data", "mesh-data"))


def _mb(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, str(default))) * 1024**2
    except ValueError:
        return default * 1024**2


MAX_BUNDLE_BYTES = _mb("LEND_MAX_BUNDLE_MB", 512)
MAX_OUTPUT_BYTES = _mb("LEND_MAX_OUTPUT_MB", 2048)
MAX_CHECKPOINT_BYTES = _mb("LEND_MAX_CHECKPOINT_MB", 4096)
MAX_LOG_BYTES = _mb("LEND_MAX_LOG_MB", 50)
MAX_LOG_CHUNK_BYTES = 1024**2
MAX_INPUT_BYTES = 1024**2
OFFLINE_AFTER_SECONDS = 15
# A running job's lease is renewed by every heartbeat that reports it. If the lease lapses
# (laptop closed, network lost, agent crashed) the job is handed to another node.
LEASE_SECONDS = 30
MAX_ATTEMPTS = 3
PENDING_EXPIRY = timedelta(hours=24)
MAX_PENDING_NODES = 20
ACTIVE_STATUSES = ("scheduled", "running")
FINISHED_STATUSES = ("completed", "failed", "cancelled")
SHA256 = re.compile(r"^[0-9a-f]{64}$")
# Languages a job can ask for; workers build an image per set (agent/lc_agent/languages.py).
LANGUAGES = ("python", "node", "go", "rust", "java", "c")
# Package managers the setup step can run (agent/lc_agent/dependencies.py); each needs its language.
INSTALLERS = ("node", "go", "rust")
IMAGE_REF = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/:@+-]{0,254}$")
ENV_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")
RESERVED_ENV = {"PATH", "HOME", "VIRTUAL_ENV", "PYTHONPATH", "LD_PRELOAD", "LD_LIBRARY_PATH", "USER"}

Arg = Annotated[str, StringConstraints(max_length=4096)]


# ---------------------------------------------------------------- models

class NodeData(BaseModel):
    node_id: uuid.UUID
    hostname: str = Field(min_length=1, max_length=255)
    operating_system: str = Field(max_length=255)
    cpu_logical_cores: int = Field(ge=1)
    total_ram_bytes: int = Field(ge=0)
    available_ram_bytes: int = Field(ge=0)
    cpu_utilization_percent: float = Field(ge=0, le=100)
    architecture: str = Field(max_length=64)
    # Owner policy, reported by the agent on every heartbeat.
    accepting_jobs: bool = True
    availability_reason: str = Field(default="", max_length=200)
    shared_cpu_cores: int | None = Field(default=None, ge=1)
    shared_memory_bytes: int | None = Field(default=None, ge=0)
    # Jobs the agent is running right now (a machine runs as many as fit in what its owner shares).
    current_job_ids: list[uuid.UUID] = Field(default_factory=list, max_length=256)
    # Capabilities: what this machine can and is willing to run.
    container_runtime: str | None = Field(default=None, max_length=64)
    allow_setup: bool = False
    allowed_images: list[Annotated[str, StringConstraints(max_length=255)]] = Field(
        default_factory=list, max_length=20)
    # Languages the worker builds job images for (older agents send none).
    languages: list[Annotated[str, StringConstraints(max_length=32)]] = Field(default_factory=list, max_length=16)
    max_job_seconds: int = Field(default=12 * 3600, ge=0)
    free_disk_bytes: int | None = Field(default=None, ge=0)


class Node(NodeData):
    last_heartbeat: datetime
    status: str
    approval: str = "pending"
    enrolled_at: datetime | None = None


class Approval(BaseModel):
    # What the machine's owner reads to the admin. Checked here; never sent back by the API.
    pairing_code: str = Field(min_length=1, max_length=32)


class Enrollment(BaseModel):
    node_id: uuid.UUID
    node_secret: str
    pairing_code: str
    approval: str


class HeartbeatResponse(BaseModel):
    approval: str
    abort_job_ids: list[uuid.UUID] = Field(default_factory=list)


class JobRequest(BaseModel):
    """A project job: an uploaded bundle (tar.gz of a folder) plus the command to run in it."""
    name: str = Field(min_length=1, max_length=120)
    required_cpu_cores: int = Field(default=1, ge=1, le=256)
    required_memory_bytes: int = Field(default=512 * 1024**2, gt=0)
    timeout_seconds: int = Field(default=3600, ge=10, le=7 * 86400)
    bundle_sha256: str
    command: list[Arg] = Field(min_length=1, max_length=64)
    input: Any = None
    requirements: str | None = Field(default=None, max_length=255)
    setup: list[Arg] | None = Field(default=None, max_length=64)
    image: str | None = Field(default=None, max_length=255)
    # Languages the job needs; the worker runs it in an image with exactly those toolchains.
    languages: list[str] = Field(default_factory=list, max_length=len(LANGUAGES))
    # Dependencies to install in the setup step: npm (node), Go modules (go), Cargo crates (rust).
    install: list[str] = Field(default_factory=list, max_length=len(INSTALLERS))
    env: dict[str, Arg] = Field(default_factory=dict, max_length=32)
    group_id: uuid.UUID | None = None
    group_index: int | None = Field(default=None, ge=0)

    @field_validator("languages")
    @classmethod
    def _languages(cls, value: list[str]) -> list[str]:
        unknown = [name for name in value if name not in LANGUAGES]
        if unknown:
            raise ValueError(f"unknown language {unknown[0]!r}; choose from {', '.join(LANGUAGES)}")
        return [name for name in LANGUAGES if name in value]

    @field_validator("install")
    @classmethod
    def _install(cls, value: list[str]) -> list[str]:
        unknown = [name for name in value if name not in INSTALLERS]
        if unknown:
            raise ValueError(f"can't install dependencies for {unknown[0]!r}; choose from {', '.join(INSTALLERS)}")
        return [name for name in INSTALLERS if name in value]

    @model_validator(mode="after")
    def _image_or_languages(self) -> JobRequest:
        if self.image and self.languages:
            raise ValueError("give either image or languages, not both")
        if self.requirements and not self.image and "python" not in self.languages:
            # pip installs the requirements, so the job needs Python whatever else it asked for.
            self.languages = [name for name in LANGUAGES if name in {"python", *self.languages}]
        if self.install and not self.image:
            # npm, go and cargo come with their language's image.
            self.languages = [name for name in LANGUAGES if name in {*self.install, *self.languages}]
        return self

    @field_validator("bundle_sha256")
    @classmethod
    def _sha(cls, value: str) -> str:
        if not SHA256.match(value):
            raise ValueError("bundle_sha256 must be a lowercase hex SHA-256")
        return value

    @field_validator("requirements")
    @classmethod
    def _relative(cls, value: str | None) -> str | None:
        if value is None:
            return None
        parts = Path(value).parts
        if not value or value.startswith(("/", "\\")) or ".." in parts or ":" in value:
            raise ValueError("requirements must be a relative path inside the project")
        return value

    @field_validator("image")
    @classmethod
    def _image(cls, value: str | None) -> str | None:
        if value is not None and not IMAGE_REF.match(value):
            raise ValueError("invalid image reference")
        return value

    @field_validator("env")
    @classmethod
    def _env(cls, value: dict[str, str]) -> dict[str, str]:
        for key in value:
            if not ENV_NAME.match(key) or key.upper() in RESERVED_ENV or key.upper().startswith(("LEND_", "MESH_")):
                raise ValueError(f"environment variable {key!r} is not allowed")
        return value

    @field_validator("input")
    @classmethod
    def _input(cls, value: Any) -> Any:
        if len(json.dumps(value)) > MAX_INPUT_BYTES:
            raise ValueError("input must serialize to at most 1 MiB of JSON")
        return value


class Job(BaseModel):
    job_id: uuid.UUID
    name: str
    required_cpu_cores: int
    required_memory_bytes: int
    timeout_seconds: int
    submitted_at: datetime
    started_at: datetime | None = None
    finished_at: datetime | None = None
    status: str
    node_id: uuid.UUID | None
    node_hostname: str | None = None
    bundle_sha256: str
    command: list[str]
    requirements: str | None = None
    setup: list[str] | None = None
    image: str | None = None
    languages: list[str] = Field(default_factory=list)
    install: list[str] = Field(default_factory=list)
    group_id: uuid.UUID | None = None
    group_index: int | None = None
    attempts: int = 0
    # For queued jobs: why no machine has taken it yet, per machine.
    waiting_reason: str | None = None
    lease_expires_at: datetime | None = None
    exit_code: int | None = None
    result: str | None = None
    error: str | None = None
    output_sha256: str | None = None
    output_size: int | None = None
    checkpoint_sha256: str | None = None
    log_size: int = 0


class ClaimedJob(Job):
    input: Any = None
    env: dict[str, str] = Field(default_factory=dict)


class JobResult(BaseModel):
    exit_code: int | None = None
    result: str | None = Field(default=None, max_length=65_536)
    error: str | None = Field(default=None, max_length=2000)
    # The node owner came back (or unplugged); the job should run elsewhere, not count as a failure.
    preempted: bool = False


class AuditEntry(BaseModel):
    at: datetime
    actor: str
    action: str
    target: str | None
    detail: str | None


# ---------------------------------------------------------------- database

NODE_COLUMNS = (
    ("accepting_jobs", "INTEGER NOT NULL DEFAULT 1"), ("availability_reason", "TEXT NOT NULL DEFAULT ''"),
    ("shared_cpu_cores", "INTEGER"), ("shared_memory_bytes", "INTEGER"), ("current_job_id", "TEXT"),
    ("approval", "TEXT NOT NULL DEFAULT 'pending'"), ("secret_hash", "TEXT"), ("pairing_code", "TEXT"), ("pairing_failures", "INTEGER NOT NULL DEFAULT 0"),
    ("enrolled_at", "TEXT"), ("current_jobs_json", "TEXT NOT NULL DEFAULT '[]'"), ("container_runtime", "TEXT"), ("allow_setup", "INTEGER NOT NULL DEFAULT 0"),
    ("allowed_images_json", "TEXT NOT NULL DEFAULT '[]'"), ("max_job_seconds", "INTEGER NOT NULL DEFAULT 0"),
    ("free_disk_bytes", "INTEGER"), ("languages_json", "TEXT NOT NULL DEFAULT '[]'"),
)
JOB_COLUMNS = (("languages_json", "TEXT NOT NULL DEFAULT '[]'"), ("install_json", "TEXT NOT NULL DEFAULT '[]'"))
JOBS_SCHEMA = """CREATE TABLE IF NOT EXISTS jobs (
    job_id TEXT PRIMARY KEY, name TEXT NOT NULL, required_cpu_cores INTEGER NOT NULL,
    required_memory_bytes INTEGER NOT NULL, timeout_seconds INTEGER NOT NULL, submitted_at TEXT NOT NULL,
    started_at TEXT, finished_at TEXT, status TEXT NOT NULL, node_id TEXT, bundle_sha256 TEXT NOT NULL,
    command_json TEXT NOT NULL, input_json TEXT NOT NULL DEFAULT 'null', requirements TEXT,
    setup_json TEXT, image TEXT, env_json TEXT NOT NULL DEFAULT '{}', group_id TEXT, group_index INTEGER,
    attempts INTEGER NOT NULL DEFAULT 0, lease_expires_at TEXT, exit_code INTEGER, result TEXT, error TEXT,
    output_sha256 TEXT, output_size INTEGER, checkpoint_sha256 TEXT, log_size INTEGER NOT NULL DEFAULT 0,
    languages_json TEXT NOT NULL DEFAULT '[]', install_json TEXT NOT NULL DEFAULT '[]'
)"""
_initialized: set[Path] = set()


def _init_schema(db: sqlite3.Connection) -> None:
    db.execute("""CREATE TABLE IF NOT EXISTS nodes (
        node_id TEXT PRIMARY KEY, hostname TEXT NOT NULL, operating_system TEXT NOT NULL,
        cpu_logical_cores INTEGER NOT NULL, total_ram_bytes INTEGER NOT NULL,
        available_ram_bytes INTEGER NOT NULL, cpu_utilization_percent REAL NOT NULL,
        architecture TEXT NOT NULL, last_heartbeat TEXT NOT NULL, status TEXT NOT NULL
    )""")
    columns = {row["name"] for row in db.execute("PRAGMA table_info(nodes)")}
    for name, definition in NODE_COLUMNS:
        if name not in columns:
            db.execute(f"ALTER TABLE nodes ADD COLUMN {name} {definition}")
    job_columns = {row["name"] for row in db.execute("PRAGMA table_info(jobs)")}
    if job_columns and "bundle_sha256" not in job_columns:
        # Jobs from the pre-bundle versions (built-in demo operations) are kept, but set aside.
        db.execute("ALTER TABLE jobs RENAME TO jobs_legacy_v1")
    db.execute(JOBS_SCHEMA)
    job_columns = {row["name"] for row in db.execute("PRAGMA table_info(jobs)")}
    for name, definition in JOB_COLUMNS:
        if name not in job_columns:
            db.execute(f"ALTER TABLE jobs ADD COLUMN {name} {definition}")
    db.execute("CREATE INDEX IF NOT EXISTS jobs_status ON jobs(status, submitted_at)")
    db.execute("CREATE INDEX IF NOT EXISTS jobs_group ON jobs(group_id)")
    db.execute("""CREATE TABLE IF NOT EXISTS artifacts (
        sha256 TEXT PRIMARY KEY, size INTEGER NOT NULL, kind TEXT NOT NULL, created_at TEXT NOT NULL)""")
    db.execute("""CREATE TABLE IF NOT EXISTS audit (
        id INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT NOT NULL, actor TEXT NOT NULL, action TEXT NOT NULL,
        target TEXT, detail TEXT)""")
    db.commit()


@contextmanager
def connection() -> Iterator[sqlite3.Connection]:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(DB_PATH, timeout=10)
    db.row_factory = sqlite3.Row
    try:
        if DB_PATH not in _initialized:
            _init_schema(db)
            _initialized.add(DB_PATH)
        yield db
        db.commit()
    finally:
        db.close()


def now() -> datetime:
    return datetime.now(UTC)


def audit(db: sqlite3.Connection, actor: str, action: str, target: str | None = None,
          detail: str | None = None) -> None:
    db.execute("INSERT INTO audit (at, actor, action, target, detail) VALUES (?,?,?,?,?)",
               (now().isoformat(), actor, action, target, (detail or "")[:500] or None))


# ---------------------------------------------------------------- authentication

def _record_auth_failure(kind: str) -> None:
    try:
        with connection() as db:
            audit(db, "unknown", "auth_failed", None, kind)
    except sqlite3.Error:
        pass


def auth(value: str | None) -> None:
    """Admin authentication."""
    if not TOKEN:
        raise HTTPException(503, "LEND_API_TOKEN is not configured")
    if not hmac.compare_digest(value or "", f"Bearer {TOKEN}"):
        _record_auth_failure("admin token")
        raise HTTPException(401, "Invalid API token")


def join_auth(value: str | None) -> None:
    if not JOIN_TOKEN:
        raise HTTPException(503, "Enrollment is closed (LEND_JOIN_TOKEN is not set)")
    if not hmac.compare_digest(value or "", f"Bearer {JOIN_TOKEN}"):
        _record_auth_failure("join token")
        raise HTTPException(401, "Invalid join token")


def hash_secret(secret: str) -> str:
    return hashlib.sha256(secret.encode()).hexdigest()


def pairing_code_for(secret: str) -> str:
    digest = hashlib.sha256(b"lendcompute-pairing:" + secret.encode()).hexdigest()[:8].upper()
    return f"{digest[:4]}-{digest[4:]}"


def node_auth(db: sqlite3.Connection, node_id: uuid.UUID, value: str | None,
              require_approved: bool = True) -> sqlite3.Row:
    """Authenticate a node by its own secret. Every node has a distinct, revocable credential."""
    row = db.execute("SELECT * FROM nodes WHERE node_id=?", (str(node_id),)).fetchone()
    presented = (value or "").removeprefix("Bearer ")
    if row is None or not row["secret_hash"] or not hmac.compare_digest(
            row["secret_hash"], hash_secret(presented)):
        raise HTTPException(401, "Invalid node credentials")
    if row["approval"] == "revoked":
        raise HTTPException(403, "Node access has been revoked")
    if require_approved and row["approval"] != "approved":
        raise HTTPException(403, "Node is awaiting admin approval")
    return row


def node_job(db: sqlite3.Connection, job_id: uuid.UUID, node_id: uuid.UUID,
             authorization: str | None) -> sqlite3.Row:
    """A node may touch a job's files only while that job is running on that node."""
    node_auth(db, node_id, authorization)
    row = db.execute("SELECT * FROM jobs WHERE job_id=?", (str(job_id),)).fetchone()
    if row is None:
        raise HTTPException(404, "Job not found")
    if row["node_id"] != str(node_id) or row["status"] != "running":
        raise HTTPException(409, "Job is not running on this node")
    return row


# ---------------------------------------------------------------- rows and models

def node_from_row(row: sqlite3.Row) -> Node:
    values = {key: row[key] for key in row.keys()  # noqa: SIM118 - sqlite3.Row iterates values
              if key not in ("secret_hash", "allowed_images_json", "current_jobs_json", "current_job_id",
                             "pairing_code", "pairing_failures", "languages_json")}
    values["languages"] = json.loads(row["languages_json"] or "[]")
    values["current_job_ids"] = json.loads(row["current_jobs_json"] or "[]")
    values["accepting_jobs"] = bool(values["accepting_jobs"])
    values["allow_setup"] = bool(values["allow_setup"])
    values["allowed_images"] = json.loads(row["allowed_images_json"] or "[]")
    return Node(**values)


def job_from_row(row: sqlite3.Row, model: type[Job] = Job) -> Job:
    values = {key: row[key] for key in row.keys()}  # noqa: SIM118
    values["command"] = json.loads(values.pop("command_json"))
    values["setup"] = json.loads(values.pop("setup_json") or "null")
    values["languages"] = json.loads(values.pop("languages_json", None) or "[]")
    values["install"] = json.loads(values.pop("install_json", None) or "[]")
    input_value = json.loads(values.pop("input_json") or "null")
    env = json.loads(values.pop("env_json") or "{}")
    if model is ClaimedJob:
        values.update(input=input_value, env=env)
    return model(**values)


JOB_SELECT = "SELECT j.*, n.hostname AS node_hostname FROM jobs j LEFT JOIN nodes n ON n.node_id = j.node_id"


def load_job(db: sqlite3.Connection, job_id: str, model: type[Job] = Job) -> Job:
    row = db.execute(f"{JOB_SELECT} WHERE j.job_id=?", (job_id,)).fetchone()
    if row is None:
        raise HTTPException(404, "Job not found")
    job = job_from_row(row, model)
    if job.status == "queued" and model is Job:
        job.waiting_reason = explain_waiting(db, row)
    return job


def _gib(value: int) -> str:
    return f"{value / 1024**3:.1f} GiB"


def _hours(seconds: int) -> str:
    return f"{seconds / 3600:g}h"


def why_node_cannot_run(node: sqlite3.Row, job: sqlite3.Row, used_cores: int, used_memory: int) -> str | None:
    """Plain-language reason a machine can't take a job, permanent problems first; None if it can."""
    cores, memory = node_capacity(node)
    if node["status"] != "online":
        return "offline"
    if not node["container_runtime"]:
        return "no Docker/Podman running"
    if job["required_cpu_cores"] > cores:
        return f"shares {cores} cores, job needs {job['required_cpu_cores']}"
    if job["required_memory_bytes"] > memory:
        return f"shares {_gib(memory)} RAM, job needs {_gib(job['required_memory_bytes'])}"
    if job["timeout_seconds"] > node["max_job_seconds"]:
        return (f"accepts jobs up to {_hours(node['max_job_seconds'])}, job asks for "
                f"{_hours(job['timeout_seconds'])} (lower --timeout or raise LEND_MAX_JOB_HOURS there)")
    if needs_setup(job) and not node["allow_setup"]:
        return "doesn't allow setup steps (LEND_ALLOW_SETUP=false)"
    if job["image"] and job["image"] not in json.loads(node["allowed_images_json"] or "[]"):
        return f"doesn't allow image {job['image']}"
    if missing := missing_languages(node, job):
        return f"doesn't offer {', '.join(missing)} (set LEND_LANGUAGES there, or update its LendCompute)"
    if not node["accepting_jobs"]:
        return f"not sharing right now: {node['availability_reason'] or 'paused'}"
    if job["required_memory_bytes"] > node["available_ram_bytes"]:
        return f"only {_gib(node['available_ram_bytes'])} RAM free right now"
    if job["required_cpu_cores"] > cores - used_cores or job["required_memory_bytes"] > memory - used_memory:
        return "busy with other jobs"
    return None


def explain_waiting(db: sqlite3.Connection, job: sqlite3.Row) -> str:
    nodes = db.execute("SELECT * FROM nodes WHERE approval='approved' ORDER BY hostname").fetchall()
    if not nodes:
        return "no approved machines yet"
    usage = {row["node_id"]: (row["cores"], row["memory"]) for row in db.execute(
        """SELECT node_id, SUM(required_cpu_cores) AS cores, SUM(required_memory_bytes) AS memory FROM jobs
           WHERE status IN ('scheduled','running') AND node_id IS NOT NULL GROUP BY node_id""")}
    reasons = []
    for node in nodes:
        reason = why_node_cannot_run(node, job, *usage.get(node["node_id"], (0, 0)))
        if reason is None:
            return "about to start"
        reasons.append(f"{node['hostname']}: {reason}")
    return "; ".join(reasons)[:500]


def refresh_node_status(db: sqlite3.Connection) -> None:
    cutoff = (now() - timedelta(seconds=OFFLINE_AFTER_SECONDS)).isoformat()
    db.execute("UPDATE nodes SET status=CASE WHEN last_heartbeat < ? THEN 'offline' ELSE 'online' END",
               (cutoff,))


# ---------------------------------------------------------------- artifacts and logs

def artifact_path(sha256: str) -> Path:
    return DATA_DIR / "artifacts" / sha256[:2] / sha256


def log_path(job_id: str) -> Path:
    return DATA_DIR / "logs" / f"{job_id}.log"


async def receive_artifact(request: Request, limit: int, kind: str, expected: str | None = None) -> tuple[str, int]:
    """Stream a request body to the content-addressed store, enforcing a size limit."""
    declared = request.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > limit:
        raise HTTPException(413, f"{kind} exceeds the {limit // 1024**2} MiB limit")
    staging = DATA_DIR / "artifacts" / "tmp"
    staging.mkdir(parents=True, exist_ok=True)
    digest, size = hashlib.sha256(), 0
    fd, temp_name = tempfile.mkstemp(dir=staging)
    try:
        with os.fdopen(fd, "wb") as handle:
            async for chunk in request.stream():
                size += len(chunk)
                if size > limit:
                    raise HTTPException(413, f"{kind} exceeds the {limit // 1024**2} MiB limit")
                digest.update(chunk)
                handle.write(chunk)
        sha256 = digest.hexdigest()
        if expected is not None and sha256 != expected:
            raise HTTPException(400, "Uploaded content does not match its SHA-256")
        target = artifact_path(sha256)
        target.parent.mkdir(parents=True, exist_ok=True)
        os.replace(temp_name, target)
    finally:
        if os.path.exists(temp_name):
            os.unlink(temp_name)
    with connection() as db:
        db.execute("INSERT OR IGNORE INTO artifacts (sha256, size, kind, created_at) VALUES (?,?,?,?)",
                   (sha256, size, kind, now().isoformat()))
    return sha256, size


def serve_artifact(sha256: str | None, filename: str) -> FileResponse:
    if not sha256 or not artifact_path(sha256).exists():
        raise HTTPException(404, "Not available")
    return FileResponse(artifact_path(sha256), media_type="application/gzip", filename=filename,
                        headers={"X-Content-SHA256": sha256})


def append_log(db: sqlite3.Connection, job_id: str, data: bytes) -> None:
    path = log_path(job_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    size = path.stat().st_size if path.exists() else 0
    if size >= MAX_LOG_BYTES:
        return
    if size + len(data) > MAX_LOG_BYTES:
        data = data[:MAX_LOG_BYTES - size] + b"\n[log limit reached; further output dropped]\n"
    with path.open("ab") as handle:
        handle.write(data)
    db.execute("UPDATE jobs SET log_size=? WHERE job_id=?", (size + len(data), job_id))


# ---------------------------------------------------------------- scheduling and recovery

def requeue(db: sqlite3.Connection, job_id: str, *, refund_attempt: bool = False) -> None:
    db.execute(
        "UPDATE jobs SET status='queued', node_id=NULL, lease_expires_at=NULL,"
        " attempts=MAX(0, attempts - ?) WHERE job_id=?", (1 if refund_attempt else 0, job_id))


def recover_jobs(db: sqlite3.Connection) -> None:
    """Return work stuck on unreachable or unavailable nodes to the queue."""
    current = now().isoformat()
    for row in db.execute("SELECT job_id, attempts FROM jobs WHERE status='running' AND lease_expires_at < ?",
                          (current,)).fetchall():
        if row["attempts"] >= MAX_ATTEMPTS:
            db.execute("UPDATE jobs SET status='failed', lease_expires_at=NULL, finished_at=?, error=?"
                       " WHERE job_id=?", (current, f"Lost contact with the worker {row['attempts']} times",
                                           row["job_id"]))
        else:
            requeue(db, row["job_id"])
    # Assigned but not yet claimed, and the node went away or stopped accepting work.
    for row in db.execute("""SELECT j.job_id FROM jobs j LEFT JOIN nodes n ON n.node_id = j.node_id
                             WHERE j.status='scheduled' AND (n.node_id IS NULL OR n.status != 'online'
                             OR n.approval != 'approved' OR n.accepting_jobs = 0)""").fetchall():
        requeue(db, row["job_id"])


def expire_pending(db: sqlite3.Connection) -> None:
    cutoff = (now() - PENDING_EXPIRY).isoformat()
    for row in db.execute("SELECT node_id, hostname FROM nodes WHERE approval='pending' AND enrolled_at < ?",
                          (cutoff,)).fetchall():
        db.execute("DELETE FROM nodes WHERE node_id=?", (row["node_id"],))
        audit(db, "system", "enrollment_expired", row["node_id"], row["hostname"])


def node_capacity(node: sqlite3.Row) -> tuple[int, int]:
    """CPU cores and memory this machine's owner lends out."""
    cores = min(node["cpu_logical_cores"], node["shared_cpu_cores"] or node["cpu_logical_cores"])
    cap = node["shared_memory_bytes"]
    return cores, min(node["total_ram_bytes"], cap if cap is not None else node["total_ram_bytes"])


def needs_setup(job: sqlite3.Row) -> bool:
    """Requirements, a setup command or dependency installs: all need the network-on setup step."""
    return bool(job["requirements"] or job["setup_json"] or json.loads(job["install_json"] or "[]"))


def missing_languages(node: sqlite3.Row, job: sqlite3.Row) -> list[str]:
    offered = set(json.loads(node["languages_json"] or "[]"))
    return [name for name in json.loads(job["languages_json"] or "[]") if name not in offered]


def node_can_run(node: sqlite3.Row, job: sqlite3.Row, used_cores: int = 0, used_memory: int = 0) -> bool:
    cores, memory = node_capacity(node)
    if job["required_cpu_cores"] > cores - used_cores or job["required_memory_bytes"] > memory - used_memory:
        return False
    if job["required_memory_bytes"] > node["available_ram_bytes"]:
        return False
    if not node["container_runtime"] or job["timeout_seconds"] > node["max_job_seconds"]:
        return False
    if needs_setup(job) and not node["allow_setup"]:
        return False
    if missing_languages(node, job):
        return False
    return not (job["image"] and job["image"] not in json.loads(node["allowed_images_json"] or "[]"))


def eligible_nodes(db: sqlite3.Connection, job: sqlite3.Row) -> list[sqlite3.Row]:
    """Machines with enough unreserved capacity, least loaded first."""
    usage = {row["node_id"]: (row["cores"], row["memory"]) for row in db.execute(
        """SELECT node_id, SUM(required_cpu_cores) AS cores, SUM(required_memory_bytes) AS memory FROM jobs
           WHERE status IN ('scheduled','running') AND node_id IS NOT NULL GROUP BY node_id""")}
    candidates = []
    for node in db.execute("SELECT * FROM nodes WHERE status='online' AND approval='approved' AND accepting_jobs=1"):
        used_cores, used_memory = usage.get(node["node_id"], (0, 0))
        if node_can_run(node, job, used_cores, used_memory):
            free_fraction = 1 - used_cores / max(node_capacity(node)[0], 1)
            candidates.append((node, free_fraction))
    # Prefer machines with the most free capacity, then lower CPU load, then a stable hostname order.
    candidates.sort(key=lambda item: (-item[1], item[0]["cpu_utilization_percent"], item[0]["hostname"].lower()))
    return [node for node, _free in candidates]


def assign_queued(db: sqlite3.Connection) -> None:
    """Give queued jobs, oldest first, to machines with room for them."""
    for row in db.execute("SELECT * FROM jobs WHERE status='queued' ORDER BY submitted_at, group_index"
                          ).fetchall():
        candidates = eligible_nodes(db, row)
        if candidates:
            db.execute("UPDATE jobs SET status='scheduled', node_id=? WHERE job_id=? AND status='queued'",
                       (candidates[0]["node_id"], row["job_id"]))


def maintain(db: sqlite3.Connection) -> None:
    db.execute("BEGIN IMMEDIATE")
    refresh_node_status(db)
    expire_pending(db)
    recover_jobs(db)
    assign_queued(db)


def write_heartbeat(db: sqlite3.Connection, data: NodeData) -> None:
    values = data.model_dump(exclude={"allowed_images", "languages"})
    values = {key: value for key, value in values.items() if key != "current_job_ids"}
    values.update(languages_json=json.dumps(data.languages),node_id=str(data.node_id), current_jobs_json=json.dumps([str(j) for j in data.current_job_ids]),
                  accepting_jobs=int(data.accepting_jobs), allow_setup=int(data.allow_setup),
                  allowed_images_json=json.dumps(data.allowed_images), last_heartbeat=now().isoformat())
    db.execute("""UPDATE nodes SET hostname=:hostname, operating_system=:operating_system,
        cpu_logical_cores=:cpu_logical_cores, total_ram_bytes=:total_ram_bytes,
        available_ram_bytes=:available_ram_bytes, cpu_utilization_percent=:cpu_utilization_percent,
        architecture=:architecture, accepting_jobs=:accepting_jobs, availability_reason=:availability_reason,
        shared_cpu_cores=:shared_cpu_cores, shared_memory_bytes=:shared_memory_bytes,
        current_jobs_json=:current_jobs_json, container_runtime=:container_runtime, allow_setup=:allow_setup,
        allowed_images_json=:allowed_images_json, languages_json=:languages_json, max_job_seconds=:max_job_seconds,
        free_disk_bytes=:free_disk_bytes, last_heartbeat=:last_heartbeat, status='online'
        WHERE node_id=:node_id""", values)


def reconcile_running(db: sqlite3.Connection, node_id: str, current: list[str]) -> list[str]:
    """Renew leases of the jobs the agent says it runs; abort ones it shouldn't; recover ones it lost."""
    aborts: list[str] = []
    lease = (now() + timedelta(seconds=LEASE_SECONDS)).isoformat()
    for job_id in current:
        row = db.execute("SELECT status, node_id FROM jobs WHERE job_id=?", (job_id,)).fetchone()
        if row is not None and row["status"] == "running" and row["node_id"] == node_id:
            db.execute("UPDATE jobs SET lease_expires_at=? WHERE job_id=?", (lease, job_id))
        else:
            aborts.append(job_id)  # cancelled, or already handed to another node
    # The agent restarted or dropped a job without reporting it: run it somewhere else now.
    for row in db.execute("SELECT job_id FROM jobs WHERE node_id=? AND status='running'", (node_id,)).fetchall():
        if row["job_id"] not in current:
            requeue(db, row["job_id"])
    return aborts


# ---------------------------------------------------------------- HTTP API: nodes

app = FastAPI(title="LendCompute Coordinator", version="0.4.0")


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok", "service": "lendcompute-coordinator"}


@app.post("/api/v1/nodes/enroll", response_model=Enrollment)
def enroll(data: NodeData, authorization: str | None = Header(default=None)) -> Enrollment:
    """A new agent asks to join. It gets its own secret but no work until an admin approves it."""
    join_auth(authorization)
    secret = secrets.token_urlsafe(32)
    code = pairing_code_for(secret)
    with connection() as db:
        db.execute("BEGIN IMMEDIATE")
        expire_pending(db)
        if db.execute("SELECT 1 FROM nodes WHERE node_id=?", (str(data.node_id),)).fetchone():
            raise HTTPException(409, "Node ID already enrolled")
        if db.execute("SELECT COUNT(*) FROM nodes WHERE approval='pending'").fetchone()[0] >= MAX_PENDING_NODES:
            raise HTTPException(429, "Too many nodes awaiting approval")
        current = now().isoformat()
        db.execute("""INSERT INTO nodes (node_id, hostname, operating_system, cpu_logical_cores,
            total_ram_bytes, available_ram_bytes, cpu_utilization_percent, architecture, last_heartbeat,
            status, approval, secret_hash, pairing_code, enrolled_at, accepting_jobs)
            VALUES (?,?,?,?,?,?,?,?,?, 'online', 'pending', ?,?,?, 0)""", (
            str(data.node_id), data.hostname, data.operating_system, data.cpu_logical_cores,
            data.total_ram_bytes, data.available_ram_bytes, data.cpu_utilization_percent, data.architecture,
            current, hash_secret(secret), code, current))
        write_heartbeat(db, data)
        audit(db, f"node:{data.hostname}", "enroll", str(data.node_id), "awaiting approval")
    return Enrollment(node_id=data.node_id, node_secret=secret, pairing_code=code, approval="pending")


@app.post("/api/v1/nodes/{node_id}/heartbeat", response_model=HeartbeatResponse)
def heartbeat(node_id: uuid.UUID, data: NodeData,
              authorization: str | None = Header(default=None)) -> HeartbeatResponse:
    if node_id != data.node_id:
        raise HTTPException(400, "Node ID mismatch")
    with connection() as db:
        db.execute("BEGIN IMMEDIATE")
        row = node_auth(db, node_id, authorization, require_approved=False)
        write_heartbeat(db, data)
        aborts: list[str] = []
        if row["approval"] == "approved":
            aborts = reconcile_running(db, str(node_id), [str(job_id) for job_id in data.current_job_ids])
        refresh_node_status(db)
        recover_jobs(db)
        assign_queued(db)
    return HeartbeatResponse(approval=row["approval"], abort_job_ids=[uuid.UUID(a) for a in aborts])


@app.get("/api/v1/nodes", response_model=list[Node])
def nodes(authorization: str | None = Header(default=None)) -> list[Node]:
    auth(authorization)
    with connection() as db:
        maintain(db)
        rows = db.execute("SELECT * FROM nodes ORDER BY hostname").fetchall()
    return [node_from_row(row) for row in rows]


@app.get("/api/v1/nodes/{node_id}", response_model=Node)
def node(node_id: uuid.UUID, authorization: str | None = Header(default=None)) -> Node:
    auth(authorization)
    for item in nodes(authorization):
        if item.node_id == node_id:
            return item
    raise HTTPException(404, "Node not found")


def set_approval(node_id: uuid.UUID, approval: str) -> Node:
    with connection() as db:
        maintain(db)
        row = db.execute("SELECT hostname FROM nodes WHERE node_id=?", (str(node_id),)).fetchone()
        if row is None:
            raise HTTPException(404, "Node not found")
        db.execute("UPDATE nodes SET approval=? WHERE node_id=?", (approval, str(node_id)))
        if approval != "approved":
            for job in db.execute("SELECT job_id FROM jobs WHERE node_id=? AND status IN ('scheduled','running')",
                                  (str(node_id),)).fetchall():
                requeue(db, job["job_id"], refund_attempt=True)
        audit(db, "admin", "approve" if approval == "approved" else "revoke", str(node_id), row["hostname"])
        assign_queued(db)
        updated = db.execute("SELECT * FROM nodes WHERE node_id=?", (str(node_id),)).fetchone()
    return node_from_row(updated)


MAX_PAIRING_FAILURES = 5


def normalize_pairing_code(code: str) -> str:
    return "".join(ch for ch in code.upper() if ch.isalnum())


@app.post("/api/v1/nodes/{node_id}/approve", response_model=Node)
def approve_node(node_id: uuid.UUID, body: Approval, authorization: str | None = Header(default=None)) -> Node:
    """Approve a pending machine. The admin must type the code shown on that machine: the coordinator never
    displays it, so approving proves the admin talked to the machine's owner."""
    auth(authorization)
    with connection() as db:
        row = db.execute("SELECT hostname, approval, pairing_code, pairing_failures FROM nodes WHERE node_id=?",
                         (str(node_id),)).fetchone()
        if row is None:
            raise HTTPException(404, "Node not found")
        if row["approval"] != "pending":
            raise HTTPException(409, f"Node is {row['approval']}, not pending")
        expected = normalize_pairing_code(row["pairing_code"] or "")
        matches = bool(expected) and hmac.compare_digest(normalize_pairing_code(body.pairing_code), expected)
        if not matches:
            # Record the failure before raising: an exception inside this block would roll it back.
            failures = row["pairing_failures"] + 1
            db.execute("UPDATE nodes SET pairing_failures=? WHERE node_id=?", (failures, str(node_id)))
            audit(db, "admin", "approve-failed", str(node_id), f"{row['hostname']}: wrong pairing code ({failures})")
            if failures >= MAX_PAIRING_FAILURES:
                db.execute("UPDATE nodes SET approval='revoked' WHERE node_id=?", (str(node_id),))
                audit(db, "coordinator", "revoke", str(node_id), "too many wrong pairing codes")
    if not matches:
        if failures >= MAX_PAIRING_FAILURES:
            raise HTTPException(403, "Too many wrong pairing codes; this enrollment was rejected. "
                                     "The machine must enroll again.")
        raise HTTPException(403, "Pairing code does not match; not approved")
    return set_approval(node_id, "approved")


@app.post("/api/v1/nodes/{node_id}/revoke", response_model=Node)
def revoke_node(node_id: uuid.UUID, authorization: str | None = Header(default=None)) -> Node:
    """Reject a pending node or cut off an approved one. Its credential stops working immediately."""
    auth(authorization)
    return set_approval(node_id, "revoked")


@app.delete("/api/v1/nodes/{node_id}", status_code=204)
def delete_node(node_id: uuid.UUID, authorization: str | None = Header(default=None)) -> None:
    auth(authorization)
    set_approval(node_id, "revoked")
    with connection() as db:
        db.execute("DELETE FROM nodes WHERE node_id=?", (str(node_id),))
        audit(db, "admin", "delete_node", str(node_id))


# ---------------------------------------------------------------- HTTP API: bundles and jobs

@app.head("/api/v1/bundles/{sha256}")
def bundle_exists(sha256: str, authorization: str | None = Header(default=None)) -> Response:
    auth(authorization)
    return Response(status_code=200 if SHA256.match(sha256) and artifact_path(sha256).exists() else 404)


@app.put("/api/v1/bundles/{sha256}")
async def upload_bundle(sha256: str, request: Request,
                        authorization: str | None = Header(default=None)) -> dict[str, Any]:
    auth(authorization)
    if not SHA256.match(sha256):
        raise HTTPException(400, "Invalid SHA-256")
    digest, size = await receive_artifact(request, MAX_BUNDLE_BYTES, "bundle", expected=sha256)
    return {"sha256": digest, "size": size}


@app.post("/api/v1/jobs", response_model=Job)
def submit_job(request: JobRequest, authorization: str | None = Header(default=None)) -> Job:
    auth(authorization)
    if not artifact_path(request.bundle_sha256).exists():
        raise HTTPException(422, "Upload the bundle before submitting the job")
    job_id = str(uuid.uuid4())
    with connection() as db:
        maintain(db)
        db.execute("""INSERT INTO jobs (job_id, name, required_cpu_cores, required_memory_bytes, timeout_seconds,
            submitted_at, status, bundle_sha256, command_json, input_json, requirements, setup_json, image,
            languages_json, install_json, env_json, group_id, group_index)
            VALUES (?,?,?,?,?,?, 'queued', ?,?,?,?,?,?,?,?,?,?,?)""", (
            job_id, request.name, request.required_cpu_cores, request.required_memory_bytes,
            request.timeout_seconds, now().isoformat(), request.bundle_sha256, json.dumps(request.command),
            json.dumps(request.input), request.requirements,
            json.dumps(request.setup) if request.setup else None, request.image, json.dumps(request.languages),
            json.dumps(request.install), json.dumps(request.env),
            str(request.group_id) if request.group_id else None, request.group_index))
        audit(db, "admin", "submit", job_id, f"{request.name}: {' '.join(request.command)[:200]}")
        assign_queued(db)
        job = load_job(db, job_id)
    return job


@app.get("/api/v1/nodes/{node_id}/jobs/next", response_model=ClaimedJob | None)
def next_job(node_id: uuid.UUID, authorization: str | None = Header(default=None)) -> ClaimedJob | None:
    with connection() as db:
        maintain(db)
        node_row = node_auth(db, node_id, authorization)
        if node_row["status"] != "online" or not node_row["accepting_jobs"]:
            return None
        row = db.execute("SELECT * FROM jobs WHERE node_id=? AND status='scheduled' ORDER BY submitted_at LIMIT 1",
                         (str(node_id),)).fetchone()
        if row is None:
            return None
        current = now()
        db.execute("UPDATE jobs SET status='running', attempts=attempts+1, lease_expires_at=?,"
                   " started_at=COALESCE(started_at, ?) WHERE job_id=? AND status='scheduled'",
                   ((current + timedelta(seconds=LEASE_SECONDS)).isoformat(), current.isoformat(), row["job_id"]))
        append_log(db, row["job_id"], f"\n=== attempt {row['attempts'] + 1} on {node_row['hostname']} at "
                                      f"{current.strftime('%Y-%m-%d %H:%M:%S')} UTC ===\n".encode())
        job = load_job(db, row["job_id"], ClaimedJob)
    return job  # type: ignore[return-value]


@app.get("/api/v1/jobs/{job_id}/bundle")
def download_bundle(job_id: uuid.UUID, node_id: uuid.UUID,
                    authorization: str | None = Header(default=None)) -> FileResponse:
    with connection() as db:
        row = node_job(db, job_id, node_id, authorization)
    return serve_artifact(row["bundle_sha256"], "bundle.tar.gz")


@app.post("/api/v1/jobs/{job_id}/logs", status_code=204)
async def post_logs(job_id: uuid.UUID, node_id: uuid.UUID, request: Request,
                    authorization: str | None = Header(default=None)) -> None:
    body = await request.body()
    if len(body) > MAX_LOG_CHUNK_BYTES:
        raise HTTPException(413, "Log chunk too large")
    with connection() as db:
        node_job(db, job_id, node_id, authorization)
        append_log(db, str(job_id), body)


@app.get("/api/v1/jobs/{job_id}/logs")
def get_logs(job_id: uuid.UUID, offset: int = Query(default=0, ge=0),
             limit: int = Query(default=MAX_LOG_CHUNK_BYTES, ge=1, le=MAX_LOG_CHUNK_BYTES),
             authorization: str | None = Header(default=None)) -> Response:
    auth(authorization)
    with connection() as db:
        job = load_job(db, str(job_id))
    path = log_path(str(job_id))
    data, size = b"", 0
    if path.exists():
        size = path.stat().st_size
        with path.open("rb") as handle:
            handle.seek(min(offset, size))
            data = handle.read(limit)
    return Response(content=data, media_type="text/plain; charset=utf-8",
                    headers={"X-Log-Size": str(size), "X-Job-Status": job.status})


@app.post("/api/v1/jobs/{job_id}/output")
async def upload_output(job_id: uuid.UUID, node_id: uuid.UUID, request: Request,
                        authorization: str | None = Header(default=None)) -> dict[str, Any]:
    with connection() as db:
        node_job(db, job_id, node_id, authorization)
    sha256, size = await receive_artifact(request, MAX_OUTPUT_BYTES, "output")
    with connection() as db:
        node_job(db, job_id, node_id, authorization)
        db.execute("UPDATE jobs SET output_sha256=?, output_size=? WHERE job_id=?", (sha256, size, str(job_id)))
    return {"sha256": sha256, "size": size}


@app.post("/api/v1/jobs/{job_id}/checkpoint")
async def upload_checkpoint(job_id: uuid.UUID, node_id: uuid.UUID, request: Request,
                            authorization: str | None = Header(default=None)) -> dict[str, Any]:
    with connection() as db:
        node_job(db, job_id, node_id, authorization)
    sha256, size = await receive_artifact(request, MAX_CHECKPOINT_BYTES, "checkpoint")
    with connection() as db:
        node_job(db, job_id, node_id, authorization)
        db.execute("UPDATE jobs SET checkpoint_sha256=? WHERE job_id=?", (sha256, str(job_id)))
    return {"sha256": sha256, "size": size}


@app.get("/api/v1/jobs/{job_id}/checkpoint")
def download_checkpoint(job_id: uuid.UUID, node_id: uuid.UUID | None = None,
                        authorization: str | None = Header(default=None)) -> FileResponse:
    with connection() as db:
        if node_id is not None:
            row = node_job(db, job_id, node_id, authorization)
        else:
            auth(authorization)
            row = db.execute("SELECT * FROM jobs WHERE job_id=?", (str(job_id),)).fetchone()
            if row is None:
                raise HTTPException(404, "Job not found")
    return serve_artifact(row["checkpoint_sha256"], "checkpoint.tar.gz")


@app.get("/api/v1/jobs/{job_id}/output")
def download_output(job_id: uuid.UUID, authorization: str | None = Header(default=None)) -> FileResponse:
    auth(authorization)
    with connection() as db:
        job = load_job(db, str(job_id))
    return serve_artifact(job.output_sha256, "output.tar.gz")


@app.post("/api/v1/jobs/{job_id}/result", response_model=Job)
def submit_result(job_id: uuid.UUID, result: JobResult, node_id: uuid.UUID,
                  authorization: str | None = Header(default=None)) -> Job:
    with connection() as db:
        db.execute("BEGIN IMMEDIATE")
        node_job(db, job_id, node_id, authorization)
        finished = now().isoformat()
        if result.preempted:
            requeue(db, str(job_id), refund_attempt=True)
            append_log(db, str(job_id), b"\n=== stopped on the worker; will resume on the next free machine ===\n")
        else:
            status = "completed" if result.exit_code == 0 and not result.error else "failed"
            db.execute("UPDATE jobs SET status=?, exit_code=?, result=?, error=?, lease_expires_at=NULL,"
                       " finished_at=? WHERE job_id=?",
                       (status, result.exit_code, result.result, result.error, finished, str(job_id)))
        assign_queued(db)
        job = load_job(db, str(job_id))
    return job


@app.post("/api/v1/jobs/{job_id}/cancel", response_model=Job)
def cancel_job(job_id: uuid.UUID, authorization: str | None = Header(default=None)) -> Job:
    """Cancel a job. A running job is stopped on its node at the node's next heartbeat."""
    auth(authorization)
    with connection() as db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT status FROM jobs WHERE job_id=?", (str(job_id),)).fetchone()
        if row is None:
            raise HTTPException(404, "Job not found")
        if row["status"] not in ("queued", *ACTIVE_STATUSES):
            raise HTTPException(409, f"Job is already {row['status']}")
        db.execute("UPDATE jobs SET status='cancelled', lease_expires_at=NULL, finished_at=? WHERE job_id=?",
                   (now().isoformat(), str(job_id)))
        audit(db, "admin", "cancel", str(job_id))
        assign_queued(db)
        job = load_job(db, str(job_id))
    return job


@app.get("/api/v1/jobs", response_model=list[Job])
def list_jobs(group_id: uuid.UUID | None = None, limit: int = Query(default=200, ge=1, le=10_000),
              authorization: str | None = Header(default=None)) -> list[Job]:
    auth(authorization)
    with connection() as db:
        maintain(db)
        if group_id:
            rows = db.execute(f"{JOB_SELECT} WHERE j.group_id=? ORDER BY j.group_index LIMIT ?",
                              (str(group_id), limit)).fetchall()
        else:
            rows = db.execute(f"{JOB_SELECT} ORDER BY j.submitted_at DESC LIMIT ?", (limit,)).fetchall()
        jobs = [job_from_row(row) for row in rows]
        for job, row in zip(jobs, rows, strict=True):
            if job.status == "queued":
                job.waiting_reason = explain_waiting(db, row)
    return jobs


@app.get("/api/v1/jobs/{job_id}", response_model=Job)
def get_job(job_id: uuid.UUID, authorization: str | None = Header(default=None)) -> Job:
    auth(authorization)
    with connection() as db:
        return load_job(db, str(job_id))


@app.get("/api/v1/audit", response_model=list[AuditEntry])
def get_audit(limit: int = Query(default=200, ge=1, le=5000),
              authorization: str | None = Header(default=None)) -> list[AuditEntry]:
    auth(authorization)
    with connection() as db:
        rows = db.execute("SELECT at, actor, action, target, detail FROM audit ORDER BY id DESC LIMIT ?",
                          (limit,)).fetchall()
    return [AuditEntry(**dict(row)) for row in rows]
