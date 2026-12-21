"""LendCompute agent: lends this machine's idle CPU to the coordinator, on the owner's terms.

    lc-agent run       enroll (first time) and serve jobs
    lc-agent pause     stop sharing now; a running job is checkpointed and moves elsewhere
    lc-agent resume
    lc-agent status    show what the agent sees (runtime, idle time, policy)
    lc-agent stop      shut a running agent down cleanly (running jobs checkpoint and move elsewhere)
"""
import ipaddress
import itertools
import json
import os
import platform
import shutil
import signal
import sys
import threading
import time
import uuid
from pathlib import Path
from urllib.parse import urlparse

import httpx
import psutil

from .executor import STOP_GRACE_SECONDS, JobPreempted, JobRun
from .languages import LanguageError, base_dockerfile, dockerfile, image_for
from .policy import Policy, availability, pause_path, state_dir, user_idle_seconds
from .runtime import Runtime, detect_runtime

HEARTBEAT_SECONDS = 5
RUNTIME_RECHECK_SECONDS = 60
TAILSCALE_NET = ipaddress.ip_network("100.64.0.0/10")


# ---------------------------------------------------------------- transport security

def insecure_url_reason(url: str) -> str | None:
    """Refuse to send credentials over plain HTTP unless the network itself is private or encrypted."""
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
    if os.getenv("LEND_ALLOW_INSECURE", "").lower() in ("1", "true", "yes"):
        return None
    return (f"refusing to use plain HTTP to {host}: tokens would cross the network unencrypted. "
            "Use the https://<machine>.<tailnet>.ts.net address from `tailscale serve`.")


# ---------------------------------------------------------------- local state

# How long a clean shutdown waits for running jobs to checkpoint and be handed back.
DRAIN_SECONDS = STOP_GRACE_SECONDS + 90


def pid_path() -> Path:
    return state_dir() / "agent.pid"


def stop_request_path() -> Path:
    """`lc-agent stop` creates this file; the running agent sees it within a heartbeat. A file works the
    same on every OS (Windows has no SIGTERM to send to a console process)."""
    return state_dir() / "stop-requested"


def is_agent(command: list[str]) -> bool:
    """`lc-agent run` itself (python plus the script, or the Windows .exe), not `uv run` or a shell."""
    names = [part.replace("\\", "/").rsplit("/", 1)[-1].lower() for part in command]  # Windows paths too
    if not names or names[0].startswith(("uv", "sh", "bash", "zsh", "pwsh", "powershell")):
        return False
    return any(name in ("lc-agent", "lc-agent.exe", "mesh-agent", "mesh-agent.exe") and following == "run"
               for name, following in itertools.pairwise(names))


def running_agent_pid() -> int | None:
    """The pid of a live `lc-agent run` on this machine, if any (ignores stale pid files)."""
    try:
        pid = int(pid_path().read_text().strip())
        if is_agent(psutil.Process(pid).cmdline()):
            return pid
    except (OSError, ValueError, psutil.Error):
        pass
    # No pid file (e.g. started by an older version): look for one running from this folder.
    here = str(Path.cwd().resolve())
    for process in psutil.process_iter(["pid", "cmdline", "cwd"]):
        info = process.info
        if info["pid"] != os.getpid() and is_agent(info["cmdline"] or []) and info["cwd"] == here:
            return info["pid"]
    return None


def credentials_path() -> Path:
    return Path(os.getenv("LEND_AGENT_STATE", str(state_dir() / "node.json")))


def load_credentials() -> dict | None:
    try:
        data = json.loads(credentials_path().read_text(encoding="utf-8"))
        uuid.UUID(data["node_id"])
        if isinstance(data.get("node_secret"), str) and data["node_secret"]:
            return data
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return None


def save_credentials(data: dict) -> None:
    path = credentials_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(".tmp")
    # The node secret is this machine's only credential: readable by the owner only.
    fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        json.dump(data, handle)
    os.replace(temp, path)


def hardware(node_id: str) -> dict:
    vm = psutil.virtual_memory()
    state_dir().mkdir(parents=True, exist_ok=True)
    return {
        "node_id": node_id, "hostname": platform.node(), "operating_system": platform.platform(),
        "cpu_logical_cores": psutil.cpu_count(logical=True) or 1, "total_ram_bytes": vm.total,
        "available_ram_bytes": vm.available, "cpu_utilization_percent": psutil.cpu_percent(interval=0.2),
        "architecture": platform.machine(), "free_disk_bytes": shutil.disk_usage(state_dir()).free,
    }


# ---------------------------------------------------------------- coordinator file transfer

class HttpJobAPI:
    """Per-job file transfer. The coordinator only allows it while the job runs on this node."""

    def __init__(self, client: httpx.Client, url: str, node_id: str, job_id: str):
        self.client, self.base, self.params = client, f"{url}/api/v1/jobs/{job_id}", {"node_id": node_id}

    def _download(self, path: str, dest: Path) -> None:
        with self.client.stream("GET", f"{self.base}/{path}", params=self.params) as response:
            response.raise_for_status()
            with dest.open("wb") as handle:
                for chunk in response.iter_bytes(1024 * 1024):
                    handle.write(chunk)

    def _upload(self, path: str, source: Path) -> None:
        with source.open("rb") as handle:
            response = self.client.post(f"{self.base}/{path}", params=self.params, content=handle,
                                        headers={"Content-Length": str(source.stat().st_size)})
        response.raise_for_status()

    def download_bundle(self, dest: Path) -> None:
        self._download("bundle", dest)

    def download_checkpoint(self, dest: Path) -> None:
        self._download("checkpoint", dest)

    def post_logs(self, data: bytes) -> None:
        self.client.post(f"{self.base}/logs", params=self.params, content=data).raise_for_status()

    def upload_output(self, path: Path) -> None:
        self._upload("output", path)

    def upload_checkpoint(self, path: Path) -> None:
        self._upload("checkpoint", path)


class Worker:
    """Runs jobs on background threads, as many at once as the coordinator assigns (it packs jobs by the
    cores and memory the owner shares). The heartbeat loop never waits for a job."""

    def __init__(self, url: str, node_id: str, headers: dict, policy: Policy):
        self.url, self.node_id, self.headers, self.policy = url, node_id, headers, policy
        self.runtime: Runtime | None = None
        self.max_jobs = policy.share_cpu_cores or (psutil.cpu_count(logical=True) or 1)
        self.slot_freed = threading.Event()
        self._lock = threading.Lock()
        self._jobs: dict[str, threading.Event] = {}

    @property
    def current_job_ids(self) -> list[str]:
        with self._lock:
            return list(self._jobs)

    @property
    def busy(self) -> bool:
        return bool(self.current_job_ids)

    @property
    def has_room(self) -> bool:
        return len(self.current_job_ids) < self.max_jobs

    def start(self, job: dict) -> None:
        with self._lock:
            if job["job_id"] in self._jobs:
                return
            cancel = self._jobs[job["job_id"]] = threading.Event()
        threading.Thread(target=self._run, args=(job, cancel), daemon=True, name=f"job-{job['job_id'][:8]}").start()

    def stop(self, job_id: str | None = None) -> None:
        """Stop one job, or every job (owner came back, paused, or unplugged)."""
        with self._lock:
            for running_id, cancel in self._jobs.items():
                if job_id is None or job_id == running_id:
                    cancel.set()

    def execute(self, job: dict, cancel: threading.Event, client: httpx.Client) -> dict:
        if self.runtime is None:
            raise ValueError("no container runtime available")
        api = HttpJobAPI(client, self.url, self.node_id, job["job_id"])
        return JobRun(job, self.runtime, self.policy, api, cancel).execute()

    def _run(self, job: dict, cancel: threading.Event) -> None:
        job_id = job["job_id"]
        timeout = httpx.Timeout(30, read=600, write=600)
        try:
            with httpx.Client(timeout=timeout, headers=self.headers) as client:
                try:
                    result = self.execute(job, cancel, client)
                    state = "completed" if result.get("exit_code") == 0 and not result.get("error") else "failed"
                    print(f"Job {job_id[:8]} {state}: {result.get('error') or 'exit 0'}", flush=True)
                except JobPreempted:
                    result = {"preempted": True}
                    print(f"Job {job_id[:8]} stopped; it will resume on another machine", flush=True)
                except (ValueError, OSError, httpx.HTTPError) as exc:
                    result = {"error": str(exc)[:2000]}
                    print(f"Job {job_id[:8]} failed: {exc}", flush=True)
                except Exception as exc:  # noqa: BLE001 - always report, never leave the job hanging
                    result = {"error": f"agent error: {type(exc).__name__}: {exc}"[:2000]}
                    print(f"Job {job_id[:8]} failed with an agent error: {exc!r}", flush=True)
                self._report(client, job_id, result)
        finally:
            # Cleared only after reporting, so heartbeats keep the lease alive until then.
            with self._lock:
                self._jobs.pop(job_id, None)
            self.slot_freed.set()

    def _report(self, client: httpx.Client, job_id: str, result: dict) -> None:
        for attempt in range(5):
            try:
                response = client.post(f"{self.url}/api/v1/jobs/{job_id}/result",
                                       params={"node_id": self.node_id}, json=result)
                if response.status_code == 409:
                    print(f"Job {job_id[:8]} was cancelled or reassigned; result discarded", flush=True)
                    return
                response.raise_for_status()
                return
            except httpx.HTTPError as exc:
                print(f"Could not report job {job_id[:8]} ({exc}); retrying", flush=True)
                time.sleep(2 * (attempt + 1))


# ---------------------------------------------------------------- main loop

def enroll(client: httpx.Client, url: str, join_token: str) -> dict:
    node_id = str(uuid.uuid4())
    response = client.post(f"{url}/api/v1/nodes/enroll", json={**hardware(node_id), "accepting_jobs": False},
                           headers={"Authorization": f"Bearer {join_token}"})
    response.raise_for_status()
    data = response.json()
    credentials = {"node_id": data["node_id"], "node_secret": data["node_secret"],
                   "pairing_code": data["pairing_code"], "coordinator_url": url}
    save_credentials(credentials)
    return credentials


class RuntimeState:
    """Container engine discovery, re-checked periodically (the owner may start Docker later)."""

    def __init__(self, policy: Policy):
        self.policy = policy
        self.runtime: Runtime | None = None
        self.problem = "not checked yet"
        self._checked = 0.0

    def refresh(self, force: bool = False) -> None:
        interval = RUNTIME_RECHECK_SECONDS * (10 if self.runtime is not None else 1)
        if not force and time.monotonic() - self._checked < interval:
            return
        self._checked = time.monotonic()
        runtime, detail = detect_runtime()
        if runtime is None:
            self.runtime, self.problem = None, detail
        elif not runtime.image_exists(self.policy.runner_image):
            self.runtime, self.problem = None, f"runner image not built for {runtime.name} (run `lc setup worker`)"
        else:
            if self.runtime is None:
                print(f"Using {detail}", flush=True)
                if killed := runtime.kill_orphans():
                    print(f"Stopped {killed} job container(s) left over from a previous run", flush=True)
            self.runtime, self.problem = runtime, ""


def capabilities(policy: Policy, runtime: Runtime | None) -> dict:
    return {
        "container_runtime": runtime.name if runtime else None,
        "allow_setup": policy.allow_setup,
        "allowed_images": policy.allowed_images,
        "languages": policy.languages,
        "max_job_seconds": policy.max_job_seconds,
        "shared_cpu_cores": policy.share_cpu_cores,
        "shared_memory_bytes": policy.share_memory_bytes,
    }


def run() -> None:
    url = os.getenv("LEND_COORDINATOR_URL", "http://127.0.0.1:8000").rstrip("/")
    if reason := insecure_url_reason(url):
        raise SystemExit(reason)
    if (other := running_agent_pid()) is not None and other != os.getpid():
        raise SystemExit(f"The worker is already running (pid {other}). Stop it with scripts/stop-worker first.")
    state_dir().mkdir(parents=True, exist_ok=True)
    pid_path().write_text(str(os.getpid()))
    stop_request_path().unlink(missing_ok=True)
    try:
        _serve(url)
    finally:
        if running_agent_pid() in (None, os.getpid()):
            pid_path().unlink(missing_ok=True)


def _serve(url: str) -> None:
    policy = Policy.from_env()
    runtimes = RuntimeState(policy)
    runtimes.refresh(force=True)
    if runtimes.runtime is None:
        print(f"Container runtime problem: {runtimes.problem}. Will keep checking.", flush=True)
    credentials = load_credentials()
    with httpx.Client(timeout=15) as client:
        while credentials is None:
            join_token = os.getenv("LEND_JOIN_TOKEN", "")
            if not join_token:
                raise SystemExit("Set LEND_JOIN_TOKEN (ask the coordinator admin) to enroll this machine")
            try:
                credentials = enroll(client, url, join_token)
            except (httpx.HTTPError, OSError) as exc:
                print(f"Enrollment failed: {exc}; retrying in {HEARTBEAT_SECONDS} seconds", flush=True)
                time.sleep(HEARTBEAT_SECONDS)
        node_id = credentials["node_id"]
        headers = {"Authorization": f"Bearer {credentials['node_secret']}"}
        worker = Worker(url, node_id, headers, policy)
        stopping = _install_stop_handlers(worker)
        last_notice = ""
        while not stopping.is_set():
            if stop_request_path().exists():
                stopping.set()
                break
            try:
                runtimes.refresh()
                worker.runtime = runtimes.runtime
                data = hardware(node_id)
                accepting, reason = availability(policy, busy=worker.busy,
                                                 cpu_percent=data["cpu_utilization_percent"])
                if worker.busy and not accepting:
                    worker.stop()
                if runtimes.runtime is None and not worker.busy:
                    accepting, reason = False, runtimes.problem
                data.update(capabilities(policy, runtimes.runtime), accepting_jobs=accepting,
                            availability_reason=reason[:200], current_job_ids=worker.current_job_ids)
                response = client.post(f"{url}/api/v1/nodes/{node_id}/heartbeat", json=data, headers=headers)
                if response.status_code in (401, 403):
                    worker.stop()
                    raise SystemExit("This node's access was revoked or its credentials are invalid. "
                                     f"Delete {credentials_path()} to request access again.")
                response.raise_for_status()
                status = response.json()
                for job_id in status.get("abort_job_ids", []):
                    worker.stop(job_id)
                notice = reason
                if status["approval"] != "approved":
                    notice = (f"Waiting for admin approval. Pairing code: {credentials['pairing_code']} "
                              f"(node {node_id[:8]})")
                elif accepting:
                    # Take every job assigned to us that fits, not just one per heartbeat.
                    while worker.has_room:
                        claim = client.get(f"{url}/api/v1/nodes/{node_id}/jobs/next", headers=headers)
                        claim.raise_for_status()
                        job = claim.json()
                        if not job:
                            break
                        print(f"Starting job {job['job_id'][:8]} ({job['name']})", flush=True)
                        worker.start(job)
                    if worker.busy:
                        notice = f"running {len(worker.current_job_ids)} job(s)"
                if notice != last_notice:
                    print(f"Status: {notice}", flush=True)
                    last_notice = notice
            except (httpx.HTTPError, OSError) as exc:
                print(f"Coordinator unavailable: {exc}; retrying in {HEARTBEAT_SECONDS} seconds", flush=True)
            # Wake early when a job finishes so the next one starts right away.
            worker.slot_freed.wait(HEARTBEAT_SECONDS)
            worker.slot_freed.clear()
        drain(worker, client, url, node_id, headers, policy, runtimes)


def _install_stop_handlers(worker: "Worker") -> threading.Event:
    """Ctrl+C or SIGTERM: stop cleanly. A second Ctrl+C quits at once."""
    stopping = threading.Event()

    def request(signum, _frame) -> None:
        if stopping.is_set():
            raise KeyboardInterrupt
        print("\nStopping (press Ctrl+C again to quit immediately)…", flush=True)
        stopping.set()
        worker.slot_freed.set()

    for name in ("SIGINT", "SIGTERM", "SIGBREAK"):
        if hasattr(signal, name):
            signal.signal(getattr(signal, name), request)
    return stopping


def drain(worker: "Worker", client: httpx.Client, url: str, node_id: str, headers: dict, policy: Policy,
          runtimes: "RuntimeState") -> None:
    """Take no new jobs, give running ones their checkpoint window, and hand them back to the coordinator.

    Heartbeats continue meanwhile so their leases don't lapse before each job reports it was stopped.
    """
    stop_request_path().unlink(missing_ok=True)
    if worker.busy:
        print(f"Handing {len(worker.current_job_ids)} running job(s) back; each gets {STOP_GRACE_SECONDS}s "
              "to save a checkpoint…", flush=True)
        worker.stop()
    deadline = time.monotonic() + DRAIN_SECONDS
    while True:
        data = hardware(node_id)
        data.update(capabilities(policy, runtimes.runtime), accepting_jobs=False,
                    availability_reason="shutting down", current_job_ids=worker.current_job_ids)
        try:
            client.post(f"{url}/api/v1/nodes/{node_id}/heartbeat", json=data, headers=headers)
        except (httpx.HTTPError, OSError):
            pass
        if not worker.busy or time.monotonic() > deadline:
            break
        worker.slot_freed.wait(2)
        worker.slot_freed.clear()
    if worker.busy:
        print("Some jobs did not stop in time; the coordinator will move them when their lease ends.", flush=True)
    print("Stopped.", flush=True)


def stop(args: list[str]) -> None:
    """`lc-agent stop [--force] [--timeout SECONDS]`: ask the running agent to shut down and wait."""
    force = "--force" in args
    timeout = DRAIN_SECONDS + 30.0
    if "--timeout" in args:
        try:
            timeout = float(args[args.index("--timeout") + 1])
        except (IndexError, ValueError):
            raise SystemExit("usage: lc-agent stop [--force] [--timeout SECONDS]") from None
    pid = running_agent_pid()
    if pid is None:
        stop_request_path().unlink(missing_ok=True)
        print("The worker is not running.")
        return
    if force:
        _force_stop(pid)
        return
    state_dir().mkdir(parents=True, exist_ok=True)
    stop_request_path().touch()
    print(f"Asked the worker (pid {pid}) to stop. Running jobs get {STOP_GRACE_SECONDS}s to checkpoint and are "
          "handed back…", flush=True)
    try:
        psutil.Process(pid).wait(timeout=timeout)
    except psutil.TimeoutExpired:
        raise SystemExit(f"The worker is still stopping after {timeout:.0f}s. "
                         "Run the stop script again with --force to end it now.") from None
    except psutil.NoSuchProcess:
        pass
    print("Worker stopped.")


def _force_stop(pid: int) -> None:
    try:
        process = psutil.Process(pid)
        process.terminate()
        process.wait(timeout=15)
    except psutil.TimeoutExpired:
        process.kill()
    except psutil.NoSuchProcess:
        pass
    stop_request_path().unlink(missing_ok=True)
    pid_path().unlink(missing_ok=True)
    runtime, _detail = detect_runtime()
    killed = runtime.kill_orphans() if runtime else 0
    print(f"Worker ended{f'; stopped {killed} job container(s)' if killed else ''}. "
          "Its jobs move to another machine when their lease ends.")


def status() -> None:
    policy = Policy.from_env()
    runtime, detail = detect_runtime()
    credentials = load_credentials()
    accepting, reason = availability(policy, busy=False, cpu_percent=psutil.cpu_percent(interval=0.5))
    idle = user_idle_seconds()
    print(f"Node:              {credentials['node_id'] if credentials else 'not enrolled'}")
    if credentials:
        print(f"Pairing code:      {credentials['pairing_code']}")
    print(f"Coordinator:       {os.getenv('LEND_COORDINATOR_URL', '(LEND_COORDINATOR_URL not set)')}")
    print(f"Container runtime: {detail}")
    if runtime:
        built = runtime.image_exists(policy.runner_image)
        print(f"Runner image:      {policy.runner_image} ({'built' if built else 'NOT BUILT'})")
        if policy.languages:
            ready = [name for name in policy.languages if runtime.image_exists(image_for([name]))]
            print(f"Languages offered: {', '.join(policy.languages)} (built on first use; "
                  f"single-language images ready: {', '.join(ready) or 'none yet'})")
        else:
            print("Languages offered: none (LEND_LANGUAGES=none): only jobs that need no language run here")
    print(f"Setup steps:       {'allowed (jobs may install packages)' if policy.allow_setup else 'not allowed'}")
    print(f"User idle:         {'unknown' if idle is None else f'{idle:.0f}s'}")
    print(f"Would accept jobs: {'yes' if accepting else 'no'} ({reason})")


def main(argv: list[str] | None = None) -> None:
    args = sys.argv[1:] if argv is None else argv
    command = args[0] if args else "run"
    if command == "run":
        run()
    elif command == "pause":
        state_dir().mkdir(parents=True, exist_ok=True)
        pause_path().touch()
        print("Sharing paused. A running job will be checkpointed and moved to another machine.")
    elif command == "resume":
        pause_path().unlink(missing_ok=True)
        print("Sharing resumed.")
    elif command == "status":
        status()
    elif command == "stop":
        stop(args[1:])
    elif command == "dockerfile":
        # Shows exactly what this worker would build for a job, e.g. `lc-agent dockerfile python node`.
        try:
            print(dockerfile(args[1:]) if args[1:] else base_dockerfile(), end="")
        except LanguageError as exc:
            raise SystemExit(str(exc)) from exc
    else:
        raise SystemExit("usage: lc-agent [run|pause|resume|status|stop|dockerfile [languages...]]")


if __name__ == "__main__":
    main()
