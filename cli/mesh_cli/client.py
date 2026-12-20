"""HTTP client for the coordinator's admin API, shared by the CLI, the SDK and the dashboard."""
from __future__ import annotations

import io
import tarfile
import tempfile
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any, Self

import httpx

from .bundle import Bundle
from .config import insecure_url_reason, load_settings

FINISHED = ("completed", "failed", "cancelled")


class MeshError(Exception):
    pass


def safe_extract(archive: Path, dest: Path) -> list[str]:
    """Extract regular files only, refusing links and paths that escape dest."""
    dest.mkdir(parents=True, exist_ok=True)
    try:
        with tarfile.open(archive, "r:gz") as tar:
            members = [member for member in tar if member.isfile() or member.isdir()]
            tar.extractall(dest, members=members, filter="data")
    except tarfile.TarError as exc:
        raise MeshError(f"refusing unsafe or corrupt archive from the worker: {exc}") from exc
    return [member.name for member in members if member.isfile()]


class MeshClient:
    def __init__(self, url: str | None = None, token: str | None = None, timeout: float = 30):
        settings = load_settings(url, token)
        if not settings.token:
            raise MeshError("No admin token. Run `mesh setup coordinator` on the coordinator machine, "
                            "or set MESH_API_TOKEN and MESH_COORDINATOR_URL.")
        if reason := insecure_url_reason(settings.url):
            raise MeshError(reason)
        self.url = settings.url
        self.http = httpx.Client(base_url=self.url, timeout=httpx.Timeout(timeout, write=600, read=600),
                                 headers={"Authorization": f"Bearer {settings.token}"})

    def close(self) -> None:
        self.http.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()

    # -- plumbing
    def request(self, method: str, path: str, **kwargs: Any) -> httpx.Response:
        try:
            response = self.http.request(method, path, **kwargs)
        except httpx.HTTPError as exc:
            raise MeshError(f"cannot reach the coordinator at {self.url}: {exc}") from exc
        if response.status_code >= 400:
            try:
                detail = response.json().get("detail", response.text)
            except ValueError:
                detail = response.text
            raise MeshError(f"{response.status_code}: {detail}")
        return response

    def get(self, path: str, **kwargs: Any) -> Any:
        return self.request("GET", path, **kwargs).json()

    def post(self, path: str, **kwargs: Any) -> Any:
        response = self.request("POST", path, **kwargs)
        return response.json() if response.content else None

    # -- nodes
    def nodes(self) -> list[dict]:
        return self.get("/api/v1/nodes")

    def resolve_node(self, prefix: str) -> dict:
        matches = [node for node in self.nodes() if node["node_id"].startswith(prefix)]
        if len(matches) != 1:
            raise MeshError(f"{'no' if not matches else 'more than one'} node matches {prefix!r}")
        return matches[0]

    def approve(self, node_id: str, pairing_code: str) -> dict:
        """The coordinator checks the code; it never reveals it."""
        return self.post(f"/api/v1/nodes/{node_id}/approve", json={"pairing_code": pairing_code})

    def revoke(self, node_id: str) -> dict:
        return self.post(f"/api/v1/nodes/{node_id}/revoke")

    def remove(self, node_id: str) -> None:
        self.request("DELETE", f"/api/v1/nodes/{node_id}")

    # -- jobs
    def jobs(self, group_id: str | None = None, limit: int = 200) -> list[dict]:
        params: dict[str, Any] = {"limit": limit}
        if group_id:
            params["group_id"] = group_id
        return self.get("/api/v1/jobs", params=params)

    def job(self, job_id: str) -> dict:
        return self.get(f"/api/v1/jobs/{job_id}")

    def resolve_job(self, prefix: str) -> dict:
        if len(prefix) == 36:
            return self.job(prefix)
        matches = [job for job in self.jobs(limit=5000) if job["job_id"].startswith(prefix)]
        if len(matches) != 1:
            raise MeshError(f"{'no' if not matches else 'more than one'} job matches {prefix!r}")
        return matches[0]

    def cancel(self, job_id: str) -> dict:
        return self.post(f"/api/v1/jobs/{job_id}/cancel")

    def audit(self, limit: int = 100) -> list[dict]:
        return self.get("/api/v1/audit", params={"limit": limit})

    def upload_bundle(self, bundle: Bundle) -> bool:
        """Upload unless the coordinator already has these exact bytes. Returns True if uploaded."""
        head = self.http.head(f"/api/v1/bundles/{bundle.sha256}")
        if head.status_code == 200:
            return False
        if head.status_code == 401:
            raise MeshError("401: invalid admin token")
        self.request("PUT", f"/api/v1/bundles/{bundle.sha256}", content=bundle.data,
                     headers={"Content-Type": "application/gzip"})
        return True

    def submit(self, request: dict) -> dict:
        return self.post("/api/v1/jobs", json=request)

    def logs(self, job_id: str, offset: int = 0) -> tuple[bytes, int, str]:
        response = self.request("GET", f"/api/v1/jobs/{job_id}/logs", params={"offset": offset})
        return response.content, int(response.headers.get("X-Log-Size", "0")), response.headers.get(
            "X-Job-Status", "")

    def _download(self, path: str, dest: Path) -> None:
        try:
            with self.http.stream("GET", path) as response:
                if response.status_code == 404:
                    raise MeshError("not available")
                response.raise_for_status()
                with dest.open("wb") as handle:
                    for chunk in response.iter_bytes(1024 * 1024):
                        handle.write(chunk)
        except httpx.HTTPError as exc:
            raise MeshError(f"download failed: {exc}") from exc

    def download_output(self, job_id: str, dest: Path) -> list[str]:
        """Download and unpack a job's output directory into dest. Returns the file names."""
        with tempfile.TemporaryDirectory() as tmp:
            archive = Path(tmp) / "output.tar.gz"
            self._download(f"/api/v1/jobs/{job_id}/output", archive)
            return safe_extract(archive, dest)

    def read_output_file(self, job_id: str, name: str, max_bytes: int = 64 * 1024**2) -> bytes | None:
        with tempfile.TemporaryDirectory() as tmp:
            archive = Path(tmp) / "output.tar.gz"
            self._download(f"/api/v1/jobs/{job_id}/output", archive)
            with tarfile.open(archive, "r:gz") as tar:
                for member in tar:
                    if member.isfile() and member.name.lstrip("./") == name and member.size <= max_bytes:
                        handle = tar.extractfile(member)
                        return handle.read() if handle else None
        return None

    def download_checkpoint(self, job_id: str, dest: Path) -> list[str]:
        with tempfile.TemporaryDirectory() as tmp:
            archive = Path(tmp) / "checkpoint.tar.gz"
            self._download(f"/api/v1/jobs/{job_id}/checkpoint", archive)
            return safe_extract(archive, dest)

    def wait(self, job_id: str, on_log: Callable[[bytes], None] | None = None, poll: float = 2.0,
             on_waiting: Callable[[str], None] | None = None) -> dict:
        """Block until the job finishes, streaming its log to on_log; on_waiting hears why it is still queued."""
        offset, last_reason = 0, None
        while True:
            if on_log is not None:
                while True:
                    data, size, _status = self.logs(job_id, offset)
                    if data:
                        on_log(data)
                        offset += len(data)
                    if not data or offset >= size:
                        break
            job = self.job(job_id)
            reason = job.get("waiting_reason") if job["status"] == "queued" else None
            if on_waiting is not None and reason and reason != last_reason:
                on_waiting(reason)
            last_reason = reason
            if job["status"] in FINISHED:
                if on_log is not None:
                    data, _size, _status = self.logs(job_id, offset)
                    if data:
                        on_log(data)
                return job
            time.sleep(poll)


def text_of(data: bytes) -> str:
    return io.TextIOWrapper(io.BytesIO(data), encoding="utf-8", errors="replace").read()
