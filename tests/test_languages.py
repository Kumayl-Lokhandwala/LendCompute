"""Language images: detection, generated Dockerfiles, and building an image the first time a job needs it."""
import sys
import threading
from pathlib import Path
from typing import ClassVar

import pytest
from mesh_agent.executor import JobRun
from mesh_agent.languages import (
    BASE_IMAGE,
    LanguageError,
    base_dockerfile,
    detect,
    dockerfile,
    image_for,
    normalize,
)
from mesh_agent.policy import Policy
from mesh_cli.bundle import BundleError, JobSpec
from test_agent import FakeAPI, FakeRuntime, agent_home, fake_engine, job_for, make_tar  # noqa: F401 - fixtures


@pytest.mark.parametrize(("command", "files", "expected"), [
    (["python", "train.py"], {}, ["python"]),
    (["node", "bench.js"], {}, ["node"]),
    (["cargo", "run", "--release"], {}, ["rust"]),
    (["go", "run", "."], {}, ["go"]),
    (["sh", "-c", "javac Main.java && java Main"], {}, ["java"]),
    (["bash", "run.sh"], {"run.sh": b"#!/bin/sh\ng++ -O2 sim.cpp -o sim\npython3 plot.py\n"}, ["python", "c"]),
    (["make", "run"], {"Makefile": b"run:\n\tgo build ./... && ./app\n", "main.go": None}, ["go", "c"]),
    (["./simulate", "--steps", "9"], {"simulate.c": None, "notes.txt": None}, ["c"]),
    (["sh", "-c", "echo hello"], {}, []),
])
def test_detects_languages_from_commands_and_files(command, files, expected):
    assert detect(command, files=files) == expected


def test_requirements_mean_python():
    assert detect(["sh", "-c", "node app.js"], requirements="requirements.txt") == ["python", "node"]


def test_normalize_accepts_aliases_and_orders_canonically():
    assert normalize("C++, py ,Python,golang") == ["python", "go", "c"]
    assert normalize(["js"]) == ["node"]
    assert normalize("none") == normalize([]) == []
    with pytest.raises(LanguageError, match="cobol"):
        normalize(["cobol"])


def test_image_names_follow_the_language_set():
    assert image_for([]) == BASE_IMAGE
    assert image_for(["c", "python"]) == image_for(["python", "c"]) == "meshcompute/runner-python-c:0.3"


def test_base_image_has_tools_but_no_languages():
    text = base_dockerfile()
    assert "FROM debian:trixie-slim" in text and " git " in text and "USER 10001:10001" in text
    for toolchain in ("python", "node", "golang", "rust", "jdk", "build-essential"):
        assert toolchain not in text


def test_language_dockerfile_layers_on_the_base_and_merges_path():
    text = dockerfile(["go", "rust", "java"])
    assert f"FROM {BASE_IMAGE}" in text and "FROM golang:1-trixie AS go" in text
    assert "default-jdk-headless" in text and "mkdir -p /usr/share/man/man1" in text
    assert text.count("PATH=") == 1 and "PATH=/usr/local/go/bin:/usr/local/cargo/bin:$PATH" in text
    assert "RUSTUP_TOOLCHAIN" not in text, "naming a channel makes rustup try to update a read-only install"
    assert text.rstrip().endswith("WORKDIR /job") and "USER 10001:10001" in text


def test_cli_detects_languages_from_the_project(tmp_path):
    (tmp_path / "run.sh").write_text("node build.js && cargo test\n")
    spec = JobSpec(command=["bash", "run.sh"])
    assert spec.resolve_languages(tmp_path, [Path("run.sh")]) is True
    assert spec.request("0" * 64, "demo")["languages"] == ["node", "rust"]


def test_cli_uses_languages_as_given_and_image_overrides_them(tmp_path):
    spec = JobSpec(command=["python", "x.py"], languages="python, c++")
    assert spec.resolve_languages(tmp_path, []) is False and spec.languages == ["python", "c"]
    custom = JobSpec(command=["python", "x.py"], image="myorg/tools:1", languages=["python"])
    custom.resolve_languages(tmp_path, [])
    assert custom.request("0" * 64, "demo")["languages"] == []
    with pytest.raises(BundleError, match="unknown language"):
        JobSpec(command=["x"], languages=["cobol"]).resolve_languages(tmp_path, [])


# ---------------------------------------------------------------- building on first use

class BuildingRuntime(FakeRuntime):
    """Starts with only the base image; `build` records the Dockerfile and 'builds' instantly."""
    built: ClassVar[set] = set()
    builds: ClassVar[list] = []

    def image_exists(self, image):
        return image == BASE_IMAGE or image in self.built

    def cmd(self, *args):
        if args and args[0] == "build":
            tag, dockerfile_path = args[2], args[4]
            BuildingRuntime.builds.append((tag, Path(dockerfile_path).read_text()))
            BuildingRuntime.built.add(tag)
            return [sys.executable, "-c", "print('STEP 1/4: FROM meshcompute/runner')"]
        return super().cmd(*args)


@pytest.fixture
def building(fake_engine):  # noqa: F811 - pytest fixture imported from test_agent
    BuildingRuntime.built, BuildingRuntime.builds = set(), []
    return BuildingRuntime("fake", "fake")


BUNDLE = make_tar({"main.py": "print('hi from the job')"})


def run_with(runtime, job, pol=None, api=None):
    api = api or FakeAPI(BUNDLE)
    return JobRun(job, runtime, pol or Policy(), api, threading.Event()).execute(), api


def test_language_image_is_built_once_then_reused(building):
    job = job_for(BUNDLE, languages=["node"])
    result, api = run_with(building, job)
    assert result["exit_code"] == 0, result
    assert [tag for tag, _ in building.builds] == ["meshcompute/runner-node:0.3"]
    assert f"FROM {BASE_IMAGE}" in building.builds[0][1]
    assert "building the image for Node.js" in api.log_text and "STEP 1/4" in api.log_text
    result, api = run_with(building, job)
    assert result["exit_code"] == 0 and len(building.builds) == 1
    assert "building the image" not in api.log_text


def test_jobs_without_languages_use_the_base_image(building):
    result, _api = run_with(building, job_for(BUNDLE))
    assert result["exit_code"] == 0 and building.builds == []


def test_owner_can_refuse_languages(building):
    job = job_for(BUNDLE, languages=["java"])
    with pytest.raises(ValueError, match="doesn't offer java"):
        run_with(building, job, Policy(languages=["python"]))
    assert building.builds == []


def test_failed_build_fails_the_job(building, monkeypatch):
    def failing_cmd(self, *args):
        if args and args[0] == "build":
            return [sys.executable, "-c", "import sys; print('E: unable to fetch'); sys.exit(100)"]
        return FakeRuntime.cmd(self, *args)
    monkeypatch.setattr(BuildingRuntime, "cmd", failing_cmd)
    api = FakeAPI(BUNDLE)
    with pytest.raises(ValueError, match=r"building image meshcompute/runner-go:0.3 failed \(exit code 100\)"):
        run_with(building, job_for(BUNDLE, languages=["go"]), api=api)
    assert "unable to fetch" in api.log_text
