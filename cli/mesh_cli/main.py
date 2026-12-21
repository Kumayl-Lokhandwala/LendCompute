"""`mesh`: run work on friends' idle machines and manage the cluster."""
from __future__ import annotations

import json
import shlex
import sys
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

import typer
from mesh_agent.dependencies import describe as describe_install
from mesh_agent.languages import describe
from rich.console import Console
from rich.progress import BarColumn, MofNCompleteColumn, Progress, TextColumn, TimeElapsedColumn
from rich.table import Table

from . import setup as setup_commands
from .bundle import BundleError, JobSpec, build_bundle, collect_files
from .client import FINISHED, MeshClient, MeshError

app = typer.Typer(help="Run work on friends' idle machines over your tailnet.", no_args_is_help=True,
                  pretty_exceptions_enable=False)
app.add_typer(setup_commands.app, name="setup")
app.command("doctor")(setup_commands.doctor)
console = Console()
err = Console(stderr=True)


def client() -> MeshClient:
    try:
        return MeshClient()
    except MeshError as exc:
        err.print(f"[red]{exc}[/red]")
        raise typer.Exit(1) from exc


def fail(exc: Exception) -> typer.Exit:
    err.print(f"[red]{exc}[/red]")
    return typer.Exit(1)


def gib(value: float | None) -> str:
    return "—" if value is None else f"{value / 1024**3:.1f}"


def ago(stamp: str | None) -> str:
    if not stamp:
        return "—"
    seconds = (datetime.now().astimezone() - datetime.fromisoformat(stamp)).total_seconds()
    for unit, size in (("d", 86400), ("h", 3600), ("m", 60)):
        if seconds >= size:
            return f"{seconds / size:.0f}{unit} ago"
    return f"{max(0, seconds):.0f}s ago"


# ---------------------------------------------------------------- submitting work

# How `mesh run <file>` runs one source file. Compiled languages build into $HOME (scratch space; /tmp is
# mounted noexec) and run the result.
_COMPILE = 'mkdir -p "$HOME/bin" && {} -o "$HOME/bin/prog" "$0" && exec "$HOME/bin/prog"'
SINGLE_FILE_RUNNERS = {
    ".py": ["python"], ".sh": ["bash"], ".js": ["node"], ".mjs": ["node"], ".cjs": ["node"], ".ts": ["node"],
    ".go": ["go", "run"], ".java": ["java"],
    ".c": ["sh", "-c", _COMPILE.format("gcc -O2")], ".cpp": ["sh", "-c", _COMPILE.format("g++ -O2")],
    ".cc": ["sh", "-c", _COMPILE.format("g++ -O2")], ".rs": ["sh", "-c", _COMPILE.format("rustc -O")],
}


def single_file_command(name: str) -> list[str]:
    runner = SINGLE_FILE_RUNNERS.get(Path(name).suffix.lower())
    if runner is None:
        known = ", ".join(SINGLE_FILE_RUNNERS)
        raise BundleError(f"don't know how to run {name} (known: {known}); give a command after `--`")
    return [*runner, name]


def _spec_for(target: Path, command: list[str], *, name: str | None, cpus: int | None, memory: str | None,
              timeout: str | None, requirements: str | None, setup: str | None, image: str | None,
              env: list[str], lang: list[str] | None = None,
              no_install: bool = False) -> tuple[Path, list[Path] | None, JobSpec, str]:
    """Work out the project root, files and spec for `mesh run`/`mesh map`."""
    if not target.exists():
        raise BundleError(f"{target} does not exist")
    if target.is_dir():
        root, files = target.resolve(), None
        spec = JobSpec.load(root)
        default_name = root.name
    else:
        # A single file ships alone (plus its requirements file); mesh.toml applies to folder targets.
        root = target.resolve().parent
        spec = JobSpec()
        files = [target.resolve()]
        default_name = target.stem
        if not command:
            spec.command = single_file_command(target.name)
    if command:
        spec.command = command
    overrides = {"name": name, "cpus": cpus, "memory": memory, "timeout": timeout,
                 "requirements": requirements, "image": image}
    for key, value in overrides.items():
        if value is not None:
            setattr(spec, key, value)
    if setup is not None:
        spec.setup = shlex.split(setup)
    if lang:
        spec.languages = [name for value in lang for name in value.split(",")]
    if no_install:
        spec.install = []
    for item in env:
        key, sep, value = item.partition("=")
        if not sep:
            raise BundleError(f"--env needs KEY=VALUE, got {item!r}")
        spec.env[key] = value
    if files is not None and spec.requirements:
        files.append((root / spec.requirements).resolve())
    return root, files, spec, spec.name or default_name


def _upload(mesh: MeshClient, root: Path, files: list[Path] | None, spec: JobSpec) -> str:
    collected = collect_files(root, files, spec.exclude)
    install_given = spec.install is not None
    if spec.resolve_languages(root, collected):
        err.print(f"[dim]languages: {describe(spec.languages)} (detected; change with --lang or `languages` in "
                  "mesh.toml)[/dim]")
    elif not spec.image:
        err.print(f"[dim]languages: {describe(spec.languages)}[/dim]")
    if spec.install:
        how = "" if install_given else " (detected; skip with --no-install)"
        err.print(f"[dim]dependencies: {describe_install(spec.install)}{how}, installed once per machine in the "
                  "setup step (the worker's owner must allow setup steps)[/dim]")
    bundle = build_bundle(root, collected)
    uploaded = mesh.upload_bundle(bundle)
    note = "uploaded" if uploaded else "already on the coordinator"
    err.print(f"[dim]bundle {bundle.sha256[:12]}: {bundle.files} files, {bundle.size / 1024**2:.1f} MiB ({note})[/dim]")
    return bundle.sha256


def _write_log(data: bytes) -> None:
    sys.stdout.write(data.decode("utf-8", errors="replace"))
    sys.stdout.flush()


def _fetch_outputs(mesh: MeshClient, job: dict, results: Path) -> Path | None:
    if not job.get("output_sha256"):
        return None
    dest = results / f"{job['name']}-{job['job_id'][:8]}"
    mesh.download_output(job["job_id"], dest)
    return dest


LangOption = typer.Option(None, "--lang", "-l", help="Languages the job needs, e.g. node or python,c "
                          "(python, node, go, rust, java, c, or none; default: detected from the command)")
NoInstallOption = typer.Option(False, "--no-install", help="Don't install package.json / go.mod / Cargo.toml "
                               "dependencies in the setup step (they are detected by default)")
RunCommand = typer.Argument(None, help="Command to run, after `--` (e.g. -- python train.py --epochs 3)")


@app.command()
def run(
    target: Path = typer.Argument(..., help="A script (train.py) or a project folder (with optional mesh.toml)"),
    command: list[str] = RunCommand,
    name: str = typer.Option(None, help="Job name"),
    cpus: int = typer.Option(None, min=1, help="CPU cores (default 1, or mesh.toml)"),
    memory: str = typer.Option(None, help="Memory, e.g. 2GiB (default 1GiB, or mesh.toml)"),
    timeout: str = typer.Option(None, help="Time limit, e.g. 90m or 8h (default 1h, or mesh.toml)"),
    requirements: str = typer.Option(None, help="requirements.txt to pip-install in a cached setup step"),
    setup: str = typer.Option(None, help="Setup command run once with network access, e.g. 'python download.py'"),
    image: str = typer.Option(None, help="Container image (must be allowed by the worker's owner)"),
    lang: list[str] = LangOption,
    no_install: bool = NoInstallOption,
    env: list[str] = typer.Option([], "--env", "-e", help="KEY=VALUE environment variable for the job"),
    detach: bool = typer.Option(False, "--detach", "-d", help="Submit and return immediately"),
    results: Path = typer.Option(Path("mesh-results"), help="Where to put downloaded outputs"),
):
    """Run a script or project on a free machine, stream its log, and download its outputs."""
    mesh = client()
    try:
        root, files, spec, job_name = _spec_for(target, command or [], name=name, cpus=cpus, memory=memory,
                                                timeout=timeout, requirements=requirements, setup=setup,
                                                image=image, env=env, lang=lang, no_install=no_install)
        sha = _upload(mesh, root, files, spec)
        job = mesh.submit(spec.request(sha, job_name))
    except (BundleError, MeshError) as exc:
        raise fail(exc) from exc
    err.print(f"[green]submitted[/green] {job['job_id']} ({job['status']})")
    if job.get("waiting_reason"):
        err.print(f"[yellow]waiting:[/yellow] {job['waiting_reason']}")
    if detach:
        err.print(f"follow with: mesh logs -f {job['job_id'][:8]}")
        return
    try:
        job = mesh.wait(job["job_id"], on_log=_write_log,
                        on_waiting=lambda reason: err.print(f"[yellow]waiting:[/yellow] {reason}"))
    except KeyboardInterrupt:
        err.print(f"\n[yellow]Stopped watching. The job keeps running: mesh logs -f {job['job_id'][:8]} "
                  f"or mesh cancel {job['job_id'][:8]}[/yellow]")
        raise typer.Exit(130) from None
    except MeshError as exc:
        raise fail(exc) from exc
    colour = "green" if job["status"] == "completed" else "red"
    err.print(f"\n[{colour}]{job['status']}[/{colour}] on {job.get('node_hostname') or '?'}"
              + (f": {job['error']}" if job.get("error") else ""))
    try:
        if dest := _fetch_outputs(mesh, job, results):
            err.print(f"outputs: {dest}")
    except MeshError as exc:
        err.print(f"[yellow]could not download outputs: {exc}[/yellow]")
    raise typer.Exit(0 if job["status"] == "completed" else 1)


def _read_inputs(path: Path) -> list[Any]:
    text = path.read_text(encoding="utf-8")
    if path.suffix == ".json":
        data = json.loads(text)
        if not isinstance(data, list):
            raise BundleError(f"{path} must contain a JSON list")
        return data
    items = []
    for number, line in enumerate(text.splitlines(), 1):
        if not line.strip():
            continue
        if path.suffix == ".jsonl":
            try:
                items.append(json.loads(line))
            except json.JSONDecodeError as exc:
                raise BundleError(f"{path}:{number}: {exc}") from exc
        else:
            items.append(line.strip())
    return items


@app.command("map")
def map_command(
    target: Path = typer.Argument(..., help="Script or project folder to run once per input"),
    command: list[str] = RunCommand,
    inputs: Path = typer.Option(..., "--inputs", "-i", help="Inputs: .jsonl (one JSON per line), .json list, "
                                                            "or text (one string per line)"),
    name: str = typer.Option(None), cpus: int = typer.Option(None, min=1), memory: str = typer.Option(None),
    timeout: str = typer.Option(None), requirements: str = typer.Option(None), setup: str = typer.Option(None),
    image: str = typer.Option(None), lang: list[str] = LangOption, no_install: bool = NoInstallOption,
    env: list[str] = typer.Option([], "--env", "-e"),
    results: Path = typer.Option(Path("mesh-results")),
):
    """Run the same script once per input, spread across all free machines, and collect the results.

    Each job reads its input from the JSON file at $MESH_INPUT and may write $MESH_OUTPUT_DIR/result.json.
    """
    mesh = client()
    try:
        items = _read_inputs(inputs)
        if not items:
            raise BundleError(f"{inputs} has no inputs")
        root, files, spec, job_name = _spec_for(target, command or [], name=name, cpus=cpus, memory=memory,
                                                timeout=timeout, requirements=requirements, setup=setup,
                                                image=image, env=env, lang=lang, no_install=no_install)
        sha = _upload(mesh, root, files, spec)
        group = str(uuid.uuid4())
        base = spec.request(sha, job_name)
        jobs = [mesh.submit({**base, "name": f"{base['name']}[{index}]", "input": item, "group_id": group,
                             "group_index": index}) for index, item in enumerate(items)]
    except (BundleError, MeshError, OSError, json.JSONDecodeError) as exc:
        raise fail(exc) from exc
    err.print(f"[green]submitted {len(jobs)} jobs[/green] (group {group[:8]})")
    try:
        with Progress(TextColumn("[bold]{task.description}"), BarColumn(), MofNCompleteColumn(),
                      TextColumn("{task.fields[detail]}"), TimeElapsedColumn(), console=err) as progress:
            task = progress.add_task(job_name, total=len(jobs), detail="")
            while True:
                current = mesh.jobs(group_id=group, limit=len(jobs))
                counts: dict[str, int] = {}
                for job in current:
                    counts[job["status"]] = counts.get(job["status"], 0) + 1
                done = sum(counts.get(state, 0) for state in FINISHED)
                detail = "  ".join(f"{state} {count}" for state, count in sorted(counts.items()))
                progress.update(task, completed=done, detail=detail)
                if done == len(jobs):
                    break
                time.sleep(2)
    except KeyboardInterrupt:
        err.print(f"\n[yellow]Stopped watching; jobs keep running (group {group}).[/yellow]")
        raise typer.Exit(130) from None
    out_dir = results / f"{job_name}-{group[:8]}"
    out_dir.mkdir(parents=True, exist_ok=True)
    failures = 0
    with (out_dir / "results.jsonl").open("w", encoding="utf-8") as summary:
        for job in sorted(current, key=lambda job: job["group_index"]):
            index = job["group_index"]
            record: dict[str, Any] = {"index": index, "input": items[index], "status": job["status"],
                                      "exit_code": job.get("exit_code"), "node": job.get("node_hostname")}
            if job.get("output_sha256"):
                try:
                    mesh.download_output(job["job_id"], out_dir / str(index))
                    result_file = out_dir / str(index) / "result.json"
                    if result_file.exists():
                        record["result"] = json.loads(result_file.read_text(encoding="utf-8"))
                except (MeshError, json.JSONDecodeError) as exc:
                    record["download_error"] = str(exc)
            if "result" not in record:
                record["stdout_tail"] = (job.get("result") or "")[-2000:]
            if job["status"] != "completed":
                failures += 1
                record["error"] = job.get("error")
            summary.write(json.dumps(record) + "\n")
    err.print(f"{len(jobs) - failures}/{len(jobs)} completed. Results: {out_dir / 'results.jsonl'}")
    raise typer.Exit(0 if failures == 0 else 1)


# ---------------------------------------------------------------- watching work

@app.command()
def jobs(limit: int = typer.Option(30, help="How many recent jobs")):
    """List recent jobs."""
    mesh = client()
    try:
        rows = mesh.jobs(limit=limit)
    except MeshError as exc:
        raise fail(exc) from exc
    table = Table("Job", "Name", "Status", "Node", "Tries", "CPU", "Mem GiB", "Submitted", "Exit / error / waiting")
    for job in rows:
        outcome = (job.get("error") or ("" if job.get("exit_code") is None else f"exit {job['exit_code']}")
                   or job.get("waiting_reason") or "")
        table.add_row(job["job_id"][:8], job["name"], job["status"], job.get("node_hostname") or "—",
                      str(job["attempts"]), str(job["required_cpu_cores"]), gib(job["required_memory_bytes"]),
                      ago(job["submitted_at"]), outcome[:120])
    console.print(table)


@app.command()
def job(job_id: str):
    """Show one job (an 8-character prefix is enough)."""
    mesh = client()
    try:
        console.print_json(data=mesh.resolve_job(job_id))
    except MeshError as exc:
        raise fail(exc) from exc


@app.command()
def logs(job_id: str, follow: bool = typer.Option(False, "--follow", "-f", help="Keep streaming until it ends")):
    """Print a job's log."""
    mesh = client()
    try:
        found = mesh.resolve_job(job_id)
        if follow:
            mesh.wait(found["job_id"], on_log=_write_log)
            return
        offset = 0
        while True:
            data, size, _status = mesh.logs(found["job_id"], offset)
            _write_log(data)
            offset += len(data)
            if not data or offset >= size:
                break
    except KeyboardInterrupt:
        raise typer.Exit(130) from None
    except MeshError as exc:
        raise fail(exc) from exc


@app.command()
def download(job_id: str, dest: Path = typer.Option(None, help="Destination folder"),
             checkpoint: bool = typer.Option(False, help="Download the latest checkpoint instead of outputs")):
    """Download a job's outputs (or its latest checkpoint)."""
    mesh = client()
    try:
        found = mesh.resolve_job(job_id)
        target = dest or Path("mesh-results") / f"{found['name']}-{found['job_id'][:8]}"
        files = (mesh.download_checkpoint if checkpoint else mesh.download_output)(found["job_id"], target)
    except MeshError as exc:
        raise fail(exc) from exc
    console.print(f"{len(files)} files in {target}")


@app.command()
def cancel(job_id: str):
    """Cancel a queued or running job."""
    mesh = client()
    try:
        found = mesh.cancel(mesh.resolve_job(job_id)["job_id"])
    except MeshError as exc:
        raise fail(exc) from exc
    console.print(f"{found['job_id'][:8]} {found['status']}")


# ---------------------------------------------------------------- the cluster

@app.command()
def status():
    """Show machines: approval, availability and capacity."""
    mesh = client()
    try:
        rows = mesh.nodes()
    except MeshError as exc:
        raise fail(exc) from exc
    table = Table("Node", "Host", "Approval", "Status", "Sharing", "Runtime", "Cores", "RAM GiB", "CPU %")
    for node in rows:
        if node["current_job_ids"]:
            sharing = f"running {len(node['current_job_ids'])} job(s)"
        else:
            sharing = "ready" if node["accepting_jobs"] else (node["availability_reason"] or "not accepting")
        table.add_row(node["node_id"][:8], node["hostname"], node["approval"], node["status"], sharing,
                      node.get("container_runtime") or "—", str(node["cpu_logical_cores"]),
                      gib(node["total_ram_bytes"]), f"{node['cpu_utilization_percent']:.0f}")
    console.print(table)


@app.command()
def approve(node_id: str, pairing_code: str = typer.Option(
        ..., prompt="Pairing code (ask the machine's owner to read it from their screen)")):
    """Approve a pending machine with the pairing code its owner reads to you."""
    mesh = client()
    try:
        node = mesh.resolve_node(node_id)
        mesh.approve(node["node_id"], pairing_code)
    except MeshError as exc:
        raise fail(exc) from exc
    console.print(f"[green]approved {node['hostname']} ({node['node_id'][:8]})[/green]")


@app.command()
def revoke(node_id: str):
    """Reject a pending machine or cut off an approved one immediately."""
    mesh = client()
    try:
        node = mesh.resolve_node(node_id)
        mesh.revoke(node["node_id"])
    except MeshError as exc:
        raise fail(exc) from exc
    console.print(f"[yellow]revoked {node['hostname']} ({node['node_id'][:8]})[/yellow]")


@app.command()
def remove(node_id: str):
    """Forget a machine entirely."""
    mesh = client()
    try:
        node = mesh.resolve_node(node_id)
        mesh.remove(node["node_id"])
    except MeshError as exc:
        raise fail(exc) from exc
    console.print(f"removed {node['hostname']}")


@app.command()
def audit(limit: int = typer.Option(50)):
    """Security log: enrollments, approvals, submissions, failed logins."""
    mesh = client()
    try:
        rows = mesh.audit(limit)
    except MeshError as exc:
        raise fail(exc) from exc
    table = Table("When", "Actor", "Action", "Target", "Detail")
    for row in rows:
        table.add_row(ago(row["at"]), row["actor"], row["action"], (row["target"] or "")[:8], row["detail"] or "")
    console.print(table)


@app.command()
def dashboard():
    """Live terminal dashboard: machines, jobs, logs, approvals."""
    from .tui import MeshDashboard

    mesh = client()
    MeshDashboard(mesh).run()


if __name__ == "__main__":
    app()
