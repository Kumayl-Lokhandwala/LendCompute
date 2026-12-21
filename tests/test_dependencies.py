"""Installing Node.js, Go and Rust dependencies in the setup step."""
from pathlib import Path

import pytest
from mesh_agent.dependencies import DependencyError, detect, manifest_files, normalize
from mesh_agent.executor import SETUP_WRAPPER, env_cache_key
from mesh_cli.bundle import BundleError, JobSpec


def test_detects_projects_that_have_dependencies():
    assert detect({"package.json": b'{"dependencies": {"ms": "2.1.3"}}'}) == ["node"]
    assert detect({"package.json": b'{"name": "no-deps"}'}) == []
    assert detect({"go.mod": b"module x\n\ngo 1.22\n\nrequire github.com/google/uuid v1.6.0\n"}) == ["go"]
    assert detect({"go.mod": b"module x\n\ngo 1.22\n"}) == [], "standard library only"
    assert detect({"go.mod": b"module x\nrequire a/b v1.0.0\n", "vendor/modules.txt": None}) == [], "vendored"
    assert detect({"Cargo.toml": b'[package]\nname = "d"\n\n[dependencies]\nitoa = "1"\n'}) == ["rust"]
    assert detect({"Cargo.toml": b'[package]\nname = "d"\n'}) == []
    assert detect({"Cargo.toml": b'[workspace]\nmembers = ["a"]\n'}) == ["rust"]


def test_install_names_are_normalised():
    assert normalize("cargo, npm") == ["node", "rust"]
    assert normalize(True) == ["node", "go", "rust"] and normalize(False) == normalize("none") == []
    with pytest.raises(DependencyError):
        normalize(["maven"])


def test_manifests_decide_the_cache_key(tmp_path):
    (tmp_path / "package.json").write_text('{"dependencies": {"ms": "2.1.3"}}')
    (tmp_path / "index.js").write_text("console.log(1)")
    job = {"install": ["node"]}
    first = env_cache_key(job, "img", tmp_path)
    (tmp_path / "index.js").write_text("console.log(2)")
    assert env_cache_key(job, "img", tmp_path) == first, "source changes don't reinstall"
    (tmp_path / "package-lock.json").write_text("{}")
    assert env_cache_key(job, "img", tmp_path) != first, "a new lockfile does"
    assert manifest_files(["Cargo.toml", "crates/a/Cargo.toml", "target/x/Cargo.toml", "src/main.rs"]) == [
        "Cargo.toml", "crates/a/Cargo.toml"]


def test_setup_script_runs_each_package_manager():
    assert "npm ci" in SETUP_WRAPPER and "go mod download" in SETUP_WRAPPER and "cargo vendor" in SETUP_WRAPPER


def test_cli_detects_installs_and_adds_their_language(tmp_path):
    (tmp_path / "package.json").write_text('{"dependencies": {"ms": "2.1.3"}}')
    spec = JobSpec(command=["python", "report.py"])
    spec.resolve_languages(tmp_path, [Path("package.json"), Path("report.py")])
    request = spec.request("0" * 64, "demo")
    assert request["install"] == ["node"] and request["languages"] == ["python", "node"]
    skipped = JobSpec(command=["python", "report.py"], install=[])
    skipped.resolve_languages(tmp_path, [Path("package.json")])
    assert skipped.request("0" * 64, "demo")["install"] == []
    with pytest.raises(BundleError, match="maven"):
        JobSpec(command=["x"], install=["maven"]).resolve_languages(tmp_path, [])
