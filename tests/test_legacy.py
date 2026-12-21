"""Installs made before the rename from MeshCompute to LendCompute keep working."""
from pathlib import Path

from lc_agent import legacy
from lc_cli.bundle import JobSpec, collect_files
from lc_cli.config import read_env_file, write_env_file


def test_old_settings_apply_under_new_names():
    env = {"MESH_SHARE_CPU_CORES": "4", "MESH_ALLOW_SETUP": "true", "LEND_ALLOW_SETUP": "false", "PATH": "/bin"}
    legacy.adopt_old_settings(env)
    assert env["LEND_SHARE_CPU_CORES"] == "4"
    assert env["LEND_ALLOW_SETUP"] == "false"  # an explicit new value wins
    assert "LEND_PATH" not in env


def test_old_home_is_used_until_the_new_one_exists(tmp_path, monkeypatch):
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    assert legacy.home_dir() == tmp_path / ".lendcompute"  # fresh install
    (tmp_path / ".meshcompute").mkdir()
    assert legacy.home_dir() == tmp_path / ".meshcompute"  # existing install keeps its credentials
    (tmp_path / ".lendcompute").mkdir()
    assert legacy.home_dir() == tmp_path / ".lendcompute"


def test_env_file_with_old_keys_is_read_and_rewritten(tmp_path):
    path = tmp_path / ".env"
    path.write_text("# my settings\nMESH_API_TOKEN=old-token\nMESH_SHARE_HOURS=22-8\n"
                    "MESH_PORT=8000\nLEND_PORT=9000\nOTHER=1\n")
    values = read_env_file(path)
    assert values["LEND_API_TOKEN"] == "old-token" and values["LEND_PORT"] == "9000"

    write_env_file(path, {"LEND_API_TOKEN": "new-token"})
    text = path.read_text()
    assert "MESH_" not in text
    assert "LEND_API_TOKEN=new-token" in text and "LEND_SHARE_HOURS=22-8" in text
    assert text.count("LEND_PORT=") == 1 and "LEND_PORT=9000" in text
    assert "# my settings" in text and "OTHER=1" in text


def test_old_project_files_still_apply(tmp_path):
    (tmp_path / "mesh.toml").write_text('command = ["python", "job.py"]\ncpus = 3\n')
    (tmp_path / ".meshignore").write_text("secret-data\n")
    (tmp_path / "job.py").write_text("print(1)\n")
    (tmp_path / "secret-data").write_text("x")
    assert JobSpec.load(tmp_path).cpus == 3
    names = {p.name for p in collect_files(tmp_path)}
    assert "secret-data" not in names and {"job.py", "mesh.toml"} <= names

    (tmp_path / "lc.toml").write_text("cpus = 5\n")  # the new file takes precedence
    assert JobSpec.load(tmp_path).cpus == 5


def test_jobs_also_see_old_variable_names():
    aliases = legacy.job_aliases({"LEND_OUTPUT_DIR": "/job/output", "HOME": "/job/scratch"})
    assert aliases == {"MESH_OUTPUT_DIR": "/job/output"}
