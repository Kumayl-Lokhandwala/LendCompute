import hashlib
import io
import json
import os
import signal
import sys
import tarfile
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from lc_agent import executor, main, policy, runtime
from lc_agent.executor import JobPreempted, JobRun
from lc_agent.policy import Policy, availability
from lc_agent.runtime import Runtime, detect_runtime

FAKE_CONTAINER = str(Path(__file__).with_name("fake_container.py"))


@pytest.fixture(autouse=True)
def agent_home(monkeypatch, tmp_path):
    monkeypatch.setenv("LEND_AGENT_HOME", str(tmp_path / "home"))
    monkeypatch.setattr(policy.psutil, "sensors_battery", lambda: None)
    return tmp_path / "home"


def idle_for(monkeypatch, seconds):
    monkeypatch.setattr(policy, "user_idle_seconds", lambda: seconds)


# ---------------------------------------------------------------- sharing policy

def test_idle_machine_accepts_jobs(monkeypatch):
    idle_for(monkeypatch, 600)
    assert availability(Policy(), busy=False, cpu_percent=5) == (True, "idle")


def test_recent_owner_activity_blocks_new_jobs(monkeypatch):
    idle_for(monkeypatch, 20)
    ok, reason = availability(Policy(idle_seconds=300), busy=False, cpu_percent=5)
    assert not ok and "owner active" in reason


def test_owner_returning_preempts_running_job(monkeypatch):
    idle_for(monkeypatch, 2)
    assert availability(Policy(), busy=True, cpu_percent=100) == (False, "owner is using the machine")


def test_cpu_load_from_running_job_does_not_preempt_it(monkeypatch):
    idle_for(monkeypatch, 600)
    assert availability(Policy(), busy=True, cpu_percent=100)[0]
    assert not availability(Policy(), busy=False, cpu_percent=100)[0]


def test_unknown_idle_time_is_treated_as_not_idle(monkeypatch):
    idle_for(monkeypatch, None)
    assert not availability(Policy(), busy=False, cpu_percent=5)[0]
    assert availability(Policy(idle_seconds=0), busy=False, cpu_percent=5)[0]


def test_battery_power_blocks_sharing(monkeypatch):
    idle_for(monkeypatch, 600)
    monkeypatch.setattr(policy.psutil, "sensors_battery", lambda: SimpleNamespace(power_plugged=False, percent=90))
    assert availability(Policy(), busy=False, cpu_percent=5) == (False, "on battery power")
    assert availability(Policy(require_ac_power=False), busy=False, cpu_percent=5)[0]
    assert not availability(Policy(require_ac_power=False, min_battery_percent=95), busy=False, cpu_percent=5)[0]


def test_pause_switch(monkeypatch, capsys):
    idle_for(monkeypatch, 600)
    main.main(["pause"])
    assert availability(Policy(), busy=True, cpu_percent=5) == (False, "paused by owner")
    main.main(["resume"])
    assert availability(Policy(), busy=False, cpu_percent=5)[0]


def test_share_window_wraps_midnight():
    assert policy.in_share_window((22, 8), 23) and policy.in_share_window((22, 8), 3)
    assert not policy.in_share_window((22, 8), 12)
    assert policy.in_share_window((9, 17), 12) and policy.in_share_window(None, 12)


def test_policy_from_env(monkeypatch):
    for key, value in {"LEND_IDLE_SECONDS": "120", "LEND_SHARE_HOURS": "22-8", "LEND_SHARE_CPU_CORES": "2",
                       "LEND_SHARE_MEMORY_GB": "1.5", "LEND_REQUIRE_AC_POWER": "false", "LEND_ALLOW_SETUP": "yes",
                       "LEND_ALLOWED_IMAGES": "node:22-slim, rust:1", "LEND_MAX_JOB_HOURS": "2"}.items():
        monkeypatch.setenv(key, value)
    p = Policy.from_env()
    assert (p.idle_seconds, p.share_hours, p.share_cpu_cores) == (120, (22, 8), 2)
    assert p.share_memory_bytes == int(1.5 * 1024**3) and not p.require_ac_power and p.allow_setup
    assert p.allowed_images == [policy.DEFAULT_IMAGE, "node:22-slim", "rust:1"]
    assert p.max_job_seconds == 7200


def test_setup_steps_are_off_by_default(monkeypatch):
    monkeypatch.delenv("LEND_ALLOW_SETUP", raising=False)
    assert Policy.from_env().allow_setup is False


# ---------------------------------------------------------------- transport and credentials

@pytest.mark.parametrize("url,ok", [
    ("https://laptop.tail1234.ts.net", True), ("http://127.0.0.1:8000", True), ("http://localhost:8000", True),
    ("http://192.168.1.20:8000", True), ("http://100.101.102.103:8000", True), ("http://laptop.tail1.ts.net", True),
    ("http://8.8.8.8:8000", False), ("http://example.com", False), ("ftp://x", False),
])
def test_insecure_coordinator_urls_are_refused(monkeypatch, url, ok):
    monkeypatch.delenv("LEND_ALLOW_INSECURE", raising=False)
    assert (main.insecure_url_reason(url) is None) == ok


def test_credentials_saved_owner_only():
    main.save_credentials({"node_id": "6f2a3d1e-0000-4000-8000-000000000000", "node_secret": "s"})
    assert main.load_credentials()["node_secret"] == "s"
    assert (main.credentials_path().stat().st_mode & 0o777) == 0o600


# ---------------------------------------------------------------- runtime detection

def fake_engines(monkeypatch, installed, working):
    monkeypatch.setattr(runtime.shutil, "which", lambda name: f"/usr/bin/{name}" if name in installed else None)

    def fake_run(command, **_kwargs):
        name = Path(command[0]).name
        return SimpleNamespace(returncode=0 if name in working else 1, stdout="9.9.9\n" if name in working else "")

    monkeypatch.setattr(runtime.subprocess, "run", fake_run)


def test_detects_docker_when_only_docker_works(monkeypatch):
    fake_engines(monkeypatch, installed={"docker", "podman"}, working={"docker"})
    found, detail = detect_runtime("auto")
    assert found.name == "docker" and detail == "docker 9.9.9"


def test_prefers_podman_when_both_work(monkeypatch):
    fake_engines(monkeypatch, installed={"docker", "podman"}, working={"docker", "podman"})
    assert detect_runtime("auto")[0].name == "podman"
    assert detect_runtime("docker")[0].name == "docker"


def test_explains_installed_but_stopped_engine(monkeypatch):
    fake_engines(monkeypatch, installed={"docker"}, working=set())
    found, detail = detect_runtime("auto")
    assert found is None and "not running" in detail


def test_rejects_unknown_runtime():
    assert detect_runtime("lxc")[0] is None


def test_orphan_cleanup_uses_label(monkeypatch):
    calls = []

    def fake_run(self, *args, timeout=60):
        calls.append(args)
        listed = {f"label={runtime.JOB_LABEL}": "abc\ndef\n", f"label={runtime.LEGACY_JOB_LABEL}": "old\n"}
        return SimpleNamespace(returncode=0, stdout=listed.get(args[-1], "") if args[0] == "ps" else "")

    monkeypatch.setattr(Runtime, "run", fake_run)
    # Containers from this version and from before the rename (MeshCompute) are both cleaned up.
    assert Runtime("docker", "docker").kill_orphans() == 3
    assert calls[-1] == ("kill", "abc", "def", "old")


# ---------------------------------------------------------------- executor (with a fake container engine)

class FakeRuntime(Runtime):
    def cmd(self, *args):
        return [sys.executable, FAKE_CONTAINER, *args]

    def image_exists(self, image):
        return True

    def stop(self, container, grace_seconds):
        pid_file = Path(os.environ["FAKE_CONTAINER_DIR"], f"{container}.pid")
        for _ in range(50):
            if pid_file.exists():
                os.kill(int(pid_file.read_text()), signal.SIGTERM)
                return
            time.sleep(0.1)

    def kill(self, container):
        pass

    def run(self, *args, timeout=60):
        return SimpleNamespace(returncode=0, stdout="")


class FakeAPI:
    def __init__(self, bundle: bytes, checkpoint: bytes | None = None):
        self.bundle, self.checkpoint = bundle, checkpoint
        self.logs, self.outputs, self.checkpoints = [], [], []

    def download_bundle(self, dest):
        dest.write_bytes(self.bundle)

    def download_checkpoint(self, dest):
        dest.write_bytes(self.checkpoint)

    def post_logs(self, data):
        self.logs.append(data)

    def upload_output(self, path):
        self.outputs.append(path.read_bytes())

    def upload_checkpoint(self, path):
        self.checkpoints.append(path.read_bytes())

    @property
    def log_text(self):
        return b"".join(self.logs).decode()


def make_tar(files: dict[str, str | bytes]) -> bytes:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as tar:
        for name, content in files.items():
            data = content.encode() if isinstance(content, str) else content
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    return buffer.getvalue()


def read_tar(data: bytes) -> dict[str, str]:
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as tar:
        return {m.name: tar.extractfile(m).read().decode() for m in tar if m.isfile()}


@pytest.fixture
def fake_engine(monkeypatch, tmp_path):
    directory = tmp_path / "engine"
    directory.mkdir()
    monkeypatch.setenv("FAKE_CONTAINER_DIR", str(directory))
    monkeypatch.setattr(executor, "MONITOR_SECONDS", 0.2)
    monkeypatch.setattr(executor, "LOG_FORWARD_SECONDS", 0.1)
    monkeypatch.setattr(executor, "STOP_GRACE_SECONDS", 2)
    return directory


def job_for(bundle: bytes, **extra) -> dict:
    return {"job_id": "11111111-2222-3333-4444-555555555555", "name": "t", "required_cpu_cores": 2,
            "required_memory_bytes": 256 * 1024**2, "timeout_seconds": 60,
            "bundle_sha256": hashlib.sha256(bundle).hexdigest(), "command": [sys.executable, "main.py"],
            "input": None, "env": {}, "attempts": 1, **extra}


def run_job(job, api, pol=None, cancel=None):
    return JobRun(job, FakeRuntime("fake", "fake"), pol or Policy(), api, cancel or threading.Event()).execute()


MAIN_WRITES_RESULT = """
import json, os
data = json.load(open(os.environ["LEND_INPUT"]))
print("got", data, "threads", os.environ["OMP_NUM_THREADS"], "greeting", os.environ.get("GREETING"))
json.dump({"square": data["x"] ** 2}, open(os.path.join(os.environ["LEND_OUTPUT_DIR"], "result.json"), "w"))
"""


def test_job_runs_offline_with_input_env_and_outputs(fake_engine, agent_home):
    bundle = make_tar({"main.py": MAIN_WRITES_RESULT})
    api = FakeAPI(bundle)
    result = run_job(job_for(bundle, input={"x": 7}, env={"GREETING": "hi", "PATH": "/evil"}), api)
    assert result["exit_code"] == 0 and result["error"] is None
    assert "got {'x': 7} threads 2 greeting hi" in result["result"]
    assert json.loads(read_tar(api.outputs[0])["result.json"]) == {"square": 49}
    assert "got {'x': 7}" in api.log_text and "[lc] running" in api.log_text
    command = (fake_engine / "commands.log").read_text()
    for flag in ("--network=none", "--read-only", "--cap-drop=ALL", "--user=10001:10001", "--pull=never",
                 "--security-opt=no-new-privileges", f"--label={runtime.JOB_LABEL}="):
        assert flag in command
    assert "PATH=/evil" not in command
    assert not any((agent_home / "jobs").iterdir()), "job directory should be cleaned up"


def test_failing_job_reports_exit_code(fake_engine):
    bundle = make_tar({"main.py": "import sys; print('boom'); sys.exit(3)"})
    result = run_job(job_for(bundle), FakeAPI(bundle))
    assert result["exit_code"] == 3 and result["error"] == "exited with code 3" and "boom" in result["result"]


def test_corrupt_bundle_is_rejected(fake_engine):
    bundle = make_tar({"main.py": "print(1)"})
    with pytest.raises(ValueError, match="corrupt"):
        run_job(job_for(bundle, bundle_sha256="0" * 64), FakeAPI(bundle))


def test_path_traversal_in_bundle_is_rejected(fake_engine):
    bundle = make_tar({"../escape.py": "print(1)"})
    with pytest.raises(ValueError, match="unsafe"):
        run_job(job_for(bundle), FakeAPI(bundle))


def test_timeout_stops_the_job(fake_engine):
    bundle = make_tar({"main.py": "import time; time.sleep(30)"})
    started = time.monotonic()
    result = run_job(job_for(bundle, timeout_seconds=1), FakeAPI(bundle))
    assert "timed out" in result["error"] and time.monotonic() - started < 15


TRAINER = """
import os, signal, sys, time
ckpt = os.path.join(os.environ["LEND_CHECKPOINT_DIR"], "step.txt")
step = int(open(ckpt).read()) if os.path.exists(ckpt) else 0
print("resuming from step", step, flush=True)
def save_and_exit(*_):
    open(ckpt + ".tmp", "w").write(str(step)); os.replace(ckpt + ".tmp", ckpt); sys.exit(0)
signal.signal(signal.SIGTERM, save_and_exit)
while step < int(os.environ.get("STEPS", "1000000")):
    step += 1
    time.sleep(0.01)
open(os.path.join(os.environ["LEND_OUTPUT_DIR"], "final.txt"), "w").write(str(step))
"""


def test_preempted_job_saves_checkpoint_and_resumes_elsewhere(fake_engine):
    bundle = make_tar({"main.py": TRAINER})
    api = FakeAPI(bundle)
    cancel = threading.Event()
    threading.Timer(1.5, cancel.set).start()
    with pytest.raises(JobPreempted):
        run_job(job_for(bundle), api, cancel=cancel)
    assert api.checkpoints, "checkpoint should be uploaded when stopped"
    saved = int(read_tar(api.checkpoints[-1])["step.txt"])
    assert saved > 0
    # Second machine: restore the checkpoint and finish.
    checkpoint = api.checkpoints[-1]
    second = FakeAPI(bundle, checkpoint=checkpoint)
    result = run_job(job_for(bundle, checkpoint_sha256=hashlib.sha256(checkpoint).hexdigest(),
                             env={"STEPS": str(saved + 5)}), second)
    assert result["exit_code"] == 0
    assert f"resuming from step {saved}" in second.log_text
    assert read_tar(second.outputs[0])["final.txt"] == str(saved + 5)


SETUP_WRITES_CACHE = [sys.executable, "-c",
                      "import os; open(os.path.join(os.environ['LEND_CACHE_DIR'], 'data.txt'), 'w').write('dataset')"]
MAIN_READS_CACHE = "import os; print('cache says', open(os.path.join(os.environ['LEND_CACHE_DIR'], 'data.txt')).read())"


def test_setup_step_requires_owner_permission(fake_engine):
    bundle = make_tar({"main.py": MAIN_READS_CACHE})
    with pytest.raises(ValueError, match="does not allow setup"):
        run_job(job_for(bundle, setup=SETUP_WRITES_CACHE), FakeAPI(bundle), Policy(allow_setup=False))


def test_setup_runs_with_network_once_and_is_cached(fake_engine):
    bundle = make_tar({"main.py": MAIN_READS_CACHE})
    pol = Policy(allow_setup=True)
    first = FakeAPI(bundle)
    result = run_job(job_for(bundle, setup=SETUP_WRITES_CACHE), first, pol)
    assert result["exit_code"] == 0 and "cache says dataset" in result["result"]
    assert "network allowed for this step only" in first.log_text
    commands = (fake_engine / "commands.log").read_text().splitlines()
    assert "--network=none" not in commands[0], "setup step has network"
    assert "--network=none" in commands[1], "job step has no network"
    assert "/job/env,readonly" in commands[1]
    second = FakeAPI(bundle)
    assert run_job(job_for(bundle, setup=SETUP_WRITES_CACHE), second, pol)["exit_code"] == 0
    assert "reusing cached environment" in second.log_text
    assert len((fake_engine / "commands.log").read_text().splitlines()) == 3


def test_image_must_be_allowed_by_owner(fake_engine):
    bundle = make_tar({"main.py": "print(1)"})
    with pytest.raises(ValueError, match="not allowed"):
        run_job(job_for(bundle, image="someone/miner:latest"), FakeAPI(bundle))


# ---------------------------------------------------------------- worker thread

def wait_until_idle(worker, seconds=5):
    deadline = time.monotonic() + seconds
    while worker.busy and time.monotonic() < deadline:
        time.sleep(0.01)


def test_worker_runs_job_in_background_and_reports(monkeypatch):
    started, release, reports = threading.Event(), threading.Event(), []

    def slow_job(self, job, cancel, client):
        started.set()
        release.wait(5)
        return {"exit_code": 0, "result": "42", "error": None}

    monkeypatch.setattr(main.Worker, "execute", slow_job)
    monkeypatch.setattr(main.Worker, "_report", lambda self, client, job_id, result: reports.append((job_id, result)))
    worker = main.Worker("http://coordinator", "node", {}, Policy())
    worker.start({"job_id": "job-1", "name": "t"})
    assert started.wait(2)
    assert worker.busy and worker.current_job_ids == ["job-1"]
    release.set()
    wait_until_idle(worker)
    assert reports == [("job-1", {"exit_code": 0, "result": "42", "error": None})]


def test_worker_runs_several_jobs_and_stops_them_all(monkeypatch):
    reports, release = [], threading.Event()
    monkeypatch.setattr(main.Worker, "_report", lambda self, client, job_id, result: reports.append(job_id))

    def wait_for_cancel(self, job, cancel, client):
        cancel.wait(5)
        raise JobPreempted()

    monkeypatch.setattr(main.Worker, "execute", wait_for_cancel)
    worker = main.Worker("http://coordinator", "node", {}, Policy(share_cpu_cores=2))
    worker.start({"job_id": "a", "name": "t"})
    worker.start({"job_id": "b", "name": "t"})
    assert sorted(worker.current_job_ids) == ["a", "b"] and not worker.has_room
    worker.stop()
    wait_until_idle(worker)
    assert sorted(reports) == ["a", "b"] and worker.slot_freed.is_set()
    release.set()


def test_worker_reports_preemption_and_unexpected_errors(monkeypatch):
    reports = []
    monkeypatch.setattr(main.Worker, "_report", lambda self, client, job_id, result: reports.append(result))

    def cancellable(self, job, cancel, client):
        cancel.wait(5)
        raise JobPreempted()

    monkeypatch.setattr(main.Worker, "execute", cancellable)
    worker = main.Worker("http://coordinator", "node", {}, Policy())
    worker.start({"job_id": "job-2", "name": "t"})
    worker.stop("other-job")
    time.sleep(0.05)
    assert worker.busy
    worker.stop("job-2")
    wait_until_idle(worker)

    def broken(self, job, cancel, client):
        raise KeyError("surprise")

    monkeypatch.setattr(main.Worker, "execute", broken)
    worker.start({"job_id": "job-3", "name": "t"})
    wait_until_idle(worker)
    assert reports[0] == {"preempted": True}
    assert "agent error" in reports[1]["error"]


# ---------------------------------------------------------------- stopping

@pytest.mark.parametrize(("command", "expected"), [
    (["/repo/.venv/bin/python3", "/repo/.venv/bin/lc-agent", "run"], True),
    ([r"C:\repo\.venv\Scripts\lc-agent.exe", "run"], True),
    (["uv", "run", "--env-file", ".env", "lc-agent", "run"], False),
    (["/bin/zsh", "-c", "lc-agent run"], False),
    (["/repo/.venv/bin/python3", "/repo/.venv/bin/lc-agent", "stop"], False),
])
def test_stop_finds_only_the_agent_process(command, expected):
    from lc_agent.main import is_agent
    assert is_agent(command) is expected


def test_stop_when_not_running_cleans_up(agent_home, capsys):
    from lc_agent.main import stop, stop_request_path
    agent_home.mkdir(parents=True, exist_ok=True)
    stop_request_path().touch()
    stop([])
    assert "not running" in capsys.readouterr().out
    assert not stop_request_path().exists()


@pytest.mark.parametrize(("command", "expected"), [
    (["/repo/.venv/bin/python3", "-m", "coordinator.app"], True),
    (["uv", "run", "--env-file", ".env", "python", "-m", "coordinator.app"], False),
    (["/bin/zsh", "-c", "python -m coordinator.app"], False),
    (["/repo/.venv/bin/python3", "-m", "coordinator.app", "stop"], False),
])
def test_coordinator_stop_finds_only_the_server(command, expected):
    from coordinator.app.__main__ import _is_coordinator
    assert _is_coordinator(command) is expected
