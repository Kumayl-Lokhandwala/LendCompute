import io
import json
import os
import subprocess
import sys
import tarfile
from pathlib import Path

import pytest
from mesh_cli import bundle, config, sdk
from mesh_cli.bundle import (
    BundleError,
    JobSpec,
    build_bundle,
    collect_files,
    parse_duration,
    parse_memory,
)
from mesh_cli.client import MeshError
from mesh_cli.tui import MeshDashboard


def names(data: bytes) -> list[str]:
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as tar:
        return sorted(member.name for member in tar)


def project(tmp_path: Path) -> Path:
    root = tmp_path / "proj"
    (root / "pkg").mkdir(parents=True)
    (root / "train.py").write_text("print('train')")
    (root / "pkg" / "model.py").write_text("X = 1")
    (root / "requirements.txt").write_text("numpy\n")
    for secret in (".env", ".env.local", "id.pem"):
        (root / secret).write_text("SECRET")
    for junk in (".git/config", "node_modules/a.js", "__pycache__/x.pyc", "data/raw/big.bin", "mesh-results/a"):
        (root / junk).parent.mkdir(parents=True, exist_ok=True)
        (root / junk).write_text("junk")
    (root / ".meshignore").write_text("# datasets are downloaded in setup\ndata/raw\n")
    return root


# ---------------------------------------------------------------- bundles

def test_bundle_excludes_secrets_and_junk(tmp_path):
    root = project(tmp_path)
    files = sorted(p.as_posix() for p in collect_files(root))
    assert files == [".meshignore", "pkg/model.py", "requirements.txt", "train.py"]


def test_bundle_is_deterministic(tmp_path):
    root = project(tmp_path)
    first = build_bundle(root, collect_files(root))
    os.utime(root / "train.py", (1, 1))
    second = build_bundle(root, collect_files(root))
    assert first.sha256 == second.sha256 and first.data == second.data
    (root / "train.py").write_text("print('changed')")
    assert build_bundle(root, collect_files(root)).sha256 != first.sha256


def test_bundle_skips_symlinks(tmp_path):
    root = project(tmp_path)
    (root / "link.py").symlink_to("/etc/passwd")
    assert "link.py" not in [p.as_posix() for p in collect_files(root)]


def test_single_file_bundle_and_outside_files(tmp_path):
    root = project(tmp_path)
    files = collect_files(root, [root / "train.py"])
    assert names(build_bundle(root, files, {"_extra.py": b"x"}).data) == ["_extra.py", "train.py"]
    with pytest.raises(BundleError, match="outside"):
        collect_files(root, [tmp_path / "elsewhere.py"]) if (tmp_path / "elsewhere.py").write_text("x") else None


def test_bundle_size_limit(tmp_path):
    root = tmp_path / "big"
    root.mkdir()
    (root / "blob.bin").write_bytes(os.urandom(4096))
    with pytest.raises(BundleError, match="limit"):
        build_bundle(root, collect_files(root), max_bytes=1024)


@pytest.mark.parametrize("text,expected", [("512M", 512 * 1024**2), ("4GiB", 4 * 1024**3), ("2g", 2 * 1024**3),
                                           ("1024", 1024), (1000, 1000)])
def test_parse_memory(text, expected):
    assert parse_memory(text) == expected


@pytest.mark.parametrize("text,expected", [("90m", 5400), ("6h", 21600), ("1d", 86400), ("45", 45), (30, 30)])
def test_parse_duration(text, expected):
    assert parse_duration(text) == expected


def test_spec_from_mesh_toml(tmp_path):
    root = project(tmp_path)
    (root / "mesh.toml").write_text('''
name = "tiny-llm"
command = ["python", "train.py", "--steps", "100"]
cpus = 4
memory = "6GiB"
timeout = "8h"
requirements = "requirements.txt"
setup = ["python", "download.py"]
[env]
WANDB_MODE = "offline"
''')
    request = JobSpec.load(root).request("a" * 64, "fallback")
    assert request["name"] == "tiny-llm" and request["command"][-1] == "100"
    assert request["required_cpu_cores"] == 4 and request["required_memory_bytes"] == 6 * 1024**3
    assert request["timeout_seconds"] == 8 * 3600 and request["setup"] == ["python", "download.py"]
    assert request["env"] == {"WANDB_MODE": "offline"}


def test_spec_requires_command(tmp_path):
    with pytest.raises(BundleError, match="no command"):
        JobSpec().request("a" * 64, "x")
    (tmp_path / "mesh.toml").write_text('command = "python train.py"')
    with pytest.raises(BundleError, match="must be a list"):
        JobSpec.load(tmp_path)


# ---------------------------------------------------------------- SDK harness

def test_sdk_entry_point_calls_function_and_writes_json(tmp_path):
    root = tmp_path / "src"
    (root / "lib").mkdir(parents=True)
    (root / "lib" / "work.py").write_text(
        "import helper\nfrom mesh_cli import Mesh\n\ndef square(x):\n"
        "    return {'x': x, 'sq': x * x, 'helper': helper.NAME, 'stub': Mesh.__name__}\n\n"
        "if __name__ == '__main__':\n    raise SystemExit('must not run as main')\n")
    (root / "lib" / "helper.py").write_text("NAME = 'local import works'\n")
    (root / sdk.ENTRY_NAME).write_text(sdk.ENTRY_SOURCE)
    (tmp_path / "input.json").write_text(json.dumps({"module": "lib/work.py", "function": "square", "arg": 9}))
    out = tmp_path / "out"
    out.mkdir()
    env = {**os.environ, "MESH_INPUT": str(tmp_path / "input.json"), "MESH_OUTPUT_DIR": str(out)}
    subprocess.run([sys.executable, sdk.ENTRY_NAME], cwd=root, env=env, check=True)
    assert json.loads((out / "result.json").read_text()) == {"value": {"x": 9, "sq": 81, "helper": "local import works",
                                                                    "stub": "_NoMeshInsideJobs"}}


def test_sdk_rejects_lambdas_and_nested_functions(monkeypatch):
    monkeypatch.setattr(sdk, "MeshClient", lambda *a, **k: object())
    mesh = sdk.Mesh()

    def nested(x):
        return x

    with pytest.raises(sdk.MeshError, match="top-level"):
        mesh.map(lambda x: x, [1])
    with pytest.raises(sdk.MeshError, match="top-level"):
        mesh.map(nested, [1])


def test_sdk_refuses_to_run_inside_a_job(monkeypatch):
    monkeypatch.setenv("MESH_JOB_ID", "x")
    with pytest.raises(RuntimeError, match="inside a MeshCompute job"):
        sdk.Mesh()


# ---------------------------------------------------------------- config

def test_env_file_merge_keeps_comments_and_is_private(tmp_path):
    path = tmp_path / ".env"
    path.write_text("# keep me\nMESH_API_TOKEN=old\nOTHER=1\n")
    config.write_env_file(path, {"MESH_API_TOKEN": "new", "MESH_PORT": "8000"})
    assert path.read_text() == "# keep me\nMESH_API_TOKEN=new\nOTHER=1\nMESH_PORT=8000\n"
    assert path.stat().st_mode & 0o777 == 0o600
    assert config.read_env_file(path)["MESH_API_TOKEN"] == "new"


def test_cli_settings_precedence(tmp_path, monkeypatch):
    stored = tmp_path / "cli.env"
    stored.write_text("MESH_COORDINATOR_URL=https://a.ts.net\nMESH_API_TOKEN=from-file\n")
    monkeypatch.setenv("MESH_CLI_CONFIG", str(stored))
    monkeypatch.delenv("MESH_API_TOKEN", raising=False)
    monkeypatch.delenv("MESH_COORDINATOR_URL", raising=False)
    assert config.load_settings().token == "from-file"
    monkeypatch.setenv("MESH_API_TOKEN", "from-env")
    assert config.load_settings().token == "from-env"


def test_default_excludes_cover_credentials():
    for secret in (".env", "node.json", "cli.env", "server.key"):
        assert bundle._excluded(secret, bundle.DEFAULT_EXCLUDES)


# ---------------------------------------------------------------- terminal dashboard

class FakeClient:
    url = "https://coordinator.tail.ts.net"

    def __init__(self):
        self.approved, self.cancelled = [], []

    def nodes(self):
        return [{"node_id": "n1" + "0" * 34, "hostname": "friend-laptop", "approval": "pending", "status": "online",
                 "current_job_ids": [], "accepting_jobs": False, "availability_reason": "", "container_runtime":
                 "docker", "cpu_logical_cores": 8, "total_ram_bytes": 16 * 1024**3, "cpu_utilization_percent": 3.0}]

    def jobs(self, limit=200):
        return [{"job_id": "j1" + "0" * 34, "name": "train", "status": "running", "node_hostname": "friend-laptop",
                 "attempts": 1, "error": None, "exit_code": None, "output_sha256": None}]

    def audit(self, limit=100):
        return [{"at": "2026-12-21T10:00:00+00:00", "actor": "admin", "action": "submit", "target": "j1",
                 "detail": "train"}]

    def logs(self, job_id, offset=0):
        data = b"epoch 1 loss 2.31\nepoch 2 loss 1.97\n"
        return (data[offset:], len(data), "running")

    def approve(self, node_id, pairing_code):
        # Stands in for the coordinator, which is where the code is checked.
        if pairing_code.replace("-", "").upper() != "ABCD1234":
            raise MeshError("Pairing code does not match; not approved")
        self.approved.append(node_id)

    def cancel(self, job_id):
        self.cancelled.append(job_id)


async def test_dashboard_shows_cluster_and_approves_with_pairing_code():
    client = FakeClient()
    app = MeshDashboard(client, refresh_seconds=60)
    async with app.run_test(size=(140, 40)) as pilot:
        await pilot.pause(0.5)
        nodes = app.query_one("#nodes")
        assert nodes.row_count == 1
        shown = " ".join(str(cell) for cell in nodes.get_row_at(0))
        assert "ABCD" not in shown
        assert "awaiting approval" in str(app.query_one("#summary").render())
        await pilot.press("a")
        await pilot.pause(0.2)
        for key in "WRONG-CODE":
            await pilot.press(key)
        await pilot.press("enter")
        await pilot.pause(0.3)
        assert client.approved == []
        await pilot.press("a")
        await pilot.pause(0.2)
        for key in "abcd-1234":
            await pilot.press(key)
        await pilot.press("enter")
        await pilot.pause(0.5)
        assert client.approved == ["n1" + "0" * 34]


async def test_dashboard_streams_selected_job_log_and_cancels():
    client = FakeClient()
    app = MeshDashboard(client, refresh_seconds=60)
    async with app.run_test(size=(140, 40)) as pilot:
        await pilot.press("2")
        await pilot.pause(0.5)
        app.query_one("#jobs").focus()
        app.job_selected(type("Evt", (), {"row_key": type("K", (), {"value": "j1" + "0" * 34})()})())
        await pilot.pause(0.6)
        log_text = "\n".join(str(line.text) for line in app.query_one("#log").lines)
        assert "epoch 2 loss 1.97" in log_text
        await pilot.press("c")
        await pilot.pause(0.2)
        await pilot.click("#ok")
        await pilot.pause(0.5)
        assert client.cancelled == ["j1" + "0" * 34]


# ---------------------------------------------------------------- setup wizard

def test_worker_setup_never_overwrites_coordinator_join_token(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from mesh_cli import main as cli_main
    from mesh_cli import setup
    from typer.testing import CliRunner

    env_file = tmp_path / ".env"
    env_file.write_text("MESH_API_TOKEN=" + "a" * 43 + "\nMESH_JOIN_TOKEN=" + "j" * 43 + "\n")
    monkeypatch.setattr(setup, "ENV_FILE", env_file)
    monkeypatch.setenv("MESH_AGENT_HOME", str(tmp_path / "home"))
    monkeypatch.setattr(setup, "_ensure_runtime", lambda: SimpleNamespace(name="podman"))
    monkeypatch.setattr(setup, "_build_image", lambda *a: None)
    monkeypatch.setattr(setup, "tailscale_status", lambda: None)
    monkeypatch.setattr(setup, "check_coordinator", lambda url: None)
    result = CliRunner().invoke(cli_main.app, ["setup", "worker", "--yes", "--url", "https://c.tail.ts.net",
                                               "--join-token", "different-token"])
    assert result.exit_code == 0, result.output
    values = config.read_env_file(env_file)
    assert values["MESH_JOIN_TOKEN"] == "j" * 43
    assert values["MESH_COORDINATOR_URL"] == "https://c.tail.ts.net"


def test_tailscale_status_parsing(monkeypatch):
    from types import SimpleNamespace

    from mesh_cli import setup

    monkeypatch.setattr(setup, "tailscale_executable", lambda: "/usr/bin/tailscale")
    payload = json.dumps({"BackendState": "Running", "Self": {"DNSName": "box.tail12.ts.net.",
                                                              "TailscaleIPs": ["100.64.1.2"]}})
    monkeypatch.setattr(setup.subprocess, "run", lambda *a, **k: SimpleNamespace(stdout=payload, returncode=0))
    assert setup.tailscale_status() == {"running": True, "dns_name": "box.tail12.ts.net", "ips": ["100.64.1.2"]}
    monkeypatch.setattr(setup, "tailscale_executable", lambda: None)
    assert setup.tailscale_status() is None


class TwoJobClient(FakeClient):
    """Your report: a queued job above a finished one. Refreshing must not switch or repeat the log."""

    def jobs(self, limit=200):
        return [{"job_id": "q1" + "0" * 34, "name": "tiny-llm", "status": "queued", "node_hostname": None,
                 "attempts": 0, "error": None, "exit_code": None, "output_sha256": None,
                 "waiting_reason": "EDITH: accepts jobs up to 3h, job asks for 6h"},
                {"job_id": "h1" + "0" * 34, "name": "hello", "status": "completed", "node_hostname": "EDITH",
                 "attempts": 1, "error": None, "exit_code": 0, "output_sha256": None}]

    def logs(self, job_id, offset=0):
        data = b"hello log line\n" if job_id.startswith("h1") else b""
        return (data[offset:], len(data), "completed")


async def test_dashboard_refresh_keeps_selected_log_and_shows_waiting_reason():
    app = MeshDashboard(TwoJobClient(), refresh_seconds=60)
    async with app.run_test(size=(160, 40)) as pilot:
        await pilot.press("2")
        await pilot.pause(0.5)
        table = app.query_one("#jobs")
        assert "3h" in str(table.get_row_at(0)[-1])
        table.focus()
        await pilot.press("down")
        await pilot.pause(0.5)
        for _ in range(4):
            app.action_refresh()
            await pilot.pause(0.3)
        assert app.log_job == "h1" + "0" * 34
        lines = [str(line.text) for line in app.query_one("#log").lines]
        assert lines[0].startswith("hello")
        assert sum("hello log line" in line for line in lines) == 1


async def test_dashboard_drops_log_answers_for_a_job_no_longer_selected():
    app = MeshDashboard(TwoJobClient(), refresh_seconds=60)
    async with app.run_test(size=(160, 40)) as pilot:
        await pilot.pause(0.5)
        app.log_job, app.log_offset = "q1" + "0" * 34, 0
        app.show([], TwoJobClient().jobs(), [], ("h1" + "0" * 34, 0, (b"hello log line\n", 15, "completed")))
        await pilot.pause(0.1)
        assert not any("hello log line" in str(line.text) for line in app.query_one("#log").lines)
        assert app.log_offset == 0


@pytest.mark.parametrize("size", [(140, 40), (80, 24)])
async def test_dashboard_fits_the_terminal_and_tab_keys_focus_the_table(size):
    """One row too many gave the whole screen a scrollbar that made it jump on every tab switch."""
    app = MeshDashboard(FakeClient(), refresh_seconds=60)
    async with app.run_test(size=size) as pilot:
        await pilot.pause(0.3)
        for key, table in (("2", "jobs"), ("3", "audit-table"), ("1", "nodes"), ("1", "nodes")):
            await pilot.press(key)
            await pilot.pause(0.2)
            assert app.screen.virtual_size.height <= app.screen.size.height
            assert not app.screen.show_vertical_scrollbar
            assert app.focused is not None and app.focused.id == table


def test_single_files_run_in_their_language():
    from mesh_agent.languages import detect
    from mesh_cli.main import single_file_command

    for name, language in [("a.py", "python"), ("a.js", "node"), ("a.ts", "node"), ("a.go", "go"),
                           ("Main.java", "java"), ("a.c", "c"), ("a.cpp", "c"), ("a.rs", "rust")]:
        command = single_file_command(name)
        assert command[-1] == name
        assert detect(command, files={name: None}) == [language], name
    with pytest.raises(BundleError, match="known: .py"):
        single_file_command("a.xyz")
