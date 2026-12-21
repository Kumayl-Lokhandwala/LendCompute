"""`mesh setup coordinator`, `mesh setup worker` and `mesh doctor`: get from `git clone` to running."""
from __future__ import annotations

import json
import os
import platform
import secrets
import shutil
import subprocess
from pathlib import Path

import httpx
import psutil
import typer
from mesh_agent.languages import (
    LanguageError,
    base_dockerfile,
    build_command,
    describe,
    dockerfile,
    image_for,
    normalize,
)
from mesh_agent.main import credentials_path, insecure_url_reason
from mesh_agent.policy import DEFAULT_IMAGE
from mesh_agent.runtime import Runtime, detect_runtime
from rich.console import Console
from rich.panel import Panel
from rich.table import Table

from .config import config_path, read_env_file, write_env_file

app = typer.Typer(help="Set up this machine as the coordinator or as a worker.", no_args_is_help=True)
console = Console()
REPO_ROOT = Path(__file__).resolve().parents[2]
ENV_FILE = REPO_ROOT / ".env"
TAILSCALE_MAC_APP = "/Applications/Tailscale.app/Contents/MacOS/Tailscale"


# ---------------------------------------------------------------- tailscale

def tailscale_executable() -> str | None:
    found = shutil.which("tailscale")
    if found:
        return found
    if platform.system() == "Darwin" and Path(TAILSCALE_MAC_APP).exists():
        return TAILSCALE_MAC_APP
    return None


def tailscale_status() -> dict | None:
    """{'running': bool, 'dns_name': 'laptop.tail1234.ts.net', 'ips': [...]}, or None if not installed."""
    executable = tailscale_executable()
    if not executable:
        return None
    try:
        result = subprocess.run([executable, "status", "--json"], capture_output=True, text=True, timeout=15,
                                check=False)
        data = json.loads(result.stdout or "{}")
    except (OSError, subprocess.SubprocessError, json.JSONDecodeError):
        return {"running": False, "dns_name": "", "ips": []}
    me = data.get("Self") or {}
    return {"running": data.get("BackendState") == "Running", "dns_name": (me.get("DNSName") or "").rstrip("."),
            "ips": me.get("TailscaleIPs") or []}


def _token_ok(value: str | None) -> bool:
    return bool(value) and len(value) >= 32 and "replace" not in value


# ---------------------------------------------------------------- coordinator

@app.command()
def coordinator(
    port: int = typer.Option(8000, help="Local port the coordinator listens on (127.0.0.1 only)"),
    rotate_join_token: bool = typer.Option(False, help="Issue a new join token (old one stops working)"),
    serve: bool = typer.Option(None, "--serve/--no-serve", help="Publish with `tailscale serve` (asks if unset)"),
):
    """Prepare this machine to run the coordinator and publish it to your tailnet over HTTPS."""
    console.rule("MeshCompute coordinator setup")
    current = read_env_file(ENV_FILE)
    admin = current.get("MESH_API_TOKEN") if _token_ok(current.get("MESH_API_TOKEN")) else secrets.token_urlsafe(32)
    join = current.get("MESH_JOIN_TOKEN")
    if rotate_join_token or not _token_ok(join):
        join = secrets.token_urlsafe(32)
    write_env_file(ENV_FILE, {"MESH_API_TOKEN": admin, "MESH_JOIN_TOKEN": join, "MESH_BIND": "127.0.0.1",
                              "MESH_PORT": str(port)}, header="MeshCompute settings for this machine. Keep private.")
    write_env_file(config_path(), {"MESH_COORDINATOR_URL": f"http://127.0.0.1:{port}", "MESH_API_TOKEN": admin},
                   header="MeshCompute CLI settings (admin). Keep private.")
    console.print(f"[green]✓[/green] tokens saved to {ENV_FILE} and {config_path()} (owner-only permissions)")

    public_url = None
    status = tailscale_status()
    if status is None:
        console.print("[yellow]![/yellow] Tailscale is not installed. Install it from https://tailscale.com/download "
                      "and sign in, then run this command again.")
    elif not status["running"]:
        console.print("[yellow]![/yellow] Tailscale is installed but not connected. Open the Tailscale app (or run "
                      "`tailscale up`), then run this command again.")
    else:
        public_url = f"https://{status['dns_name']}"
        console.print(f"[green]✓[/green] Tailscale connected as {status['dns_name']}")
        if serve is None:
            serve = typer.confirm(f"Publish the coordinator at {public_url} with `tailscale serve`?", default=True)
        if serve:
            executable = tailscale_executable()
            assert executable is not None
            result = subprocess.run([executable, "serve", "--bg", f"http://127.0.0.1:{port}"],
                                    capture_output=True, text=True, timeout=120, check=False)
            if result.returncode == 0:
                console.print(f"[green]✓[/green] tailscale serve: {public_url} → http://127.0.0.1:{port}")
            else:
                console.print(f"[red]✗[/red] tailscale serve failed:\n{(result.stderr or result.stdout).strip()}\n"
                              "If it mentions HTTPS certificates: in the Tailscale admin console open DNS, enable "
                              "MagicDNS and HTTPS Certificates, then run this again.\n"
                              "If it mentions permissions (Linux): run `sudo tailscale set --operator=$USER` once.")

    hostname = status["dns_name"].split(".")[0] if status and status["dns_name"] else platform.node()
    console.print(Panel.fit(
        "[bold]1. Start the coordinator[/bold] (keep it running):\n"
        "   uv run --env-file .env python -m coordinator.app\n\n"
        "[bold]2. Share this machine with each friend[/bold] (only this machine, nothing else on your tailnet):\n"
        f"   https://login.tailscale.com/admin/machines → {hostname} → ⋯ → Share… → invite their email\n\n"
        "[bold]3. Send each friend privately[/bold] (not in the repo, not in a public channel):\n"
        f"   Coordinator URL: {public_url or 'https://<this-machine>.<tailnet>.ts.net'}\n"
        f"   Join token:      {join}\n\n"
        "[bold]4. They run[/bold]: git clone <repo> && cd <repo> && uv run mesh setup worker\n\n"
        "[bold]5. Approve each machine[/bold] after they read you its pairing code:\n"
        "   uv run mesh dashboard   (select the machine, press a)\n\n"
        "[bold]6. When everyone has joined[/bold], close enrollment: delete MESH_JOIN_TOKEN from .env and restart.",
        title="Next steps"))


# ---------------------------------------------------------------- worker

def _ensure_runtime() -> Runtime:
    runtime, detail = detect_runtime()
    if runtime:
        console.print(f"[green]✓[/green] container runtime: {detail}")
        return runtime
    podman = shutil.which("podman")
    if podman and platform.system() in ("Darwin", "Windows"):
        machines = subprocess.run([podman, "machine", "list", "--format", "json"], capture_output=True, text=True,
                                  timeout=30, check=False)
        has_machine = machines.returncode == 0 and json.loads(machines.stdout or "[]")
        action = "start" if has_machine else "initialise and start"
        if typer.confirm(f"Podman is installed but its VM is not running. {action.capitalize()} it now?",
                         default=True):
            if not has_machine:
                subprocess.run([podman, "machine", "init"], check=False)
            subprocess.run([podman, "machine", "start"], check=False)
            runtime, detail = detect_runtime()
            if runtime:
                console.print(f"[green]✓[/green] container runtime: {detail}")
                return runtime
    console.print(f"[red]✗[/red] {detail}\n"
                  "Install one of: Docker Desktop (https://docs.docker.com/get-docker/), OrbStack on macOS, "
                  "or Podman Desktop (https://podman-desktop.io). Start it, then run this again.")
    raise typer.Exit(1)


def _build_image(runtime: Runtime, image: str, rebuild: bool, text: str | None = None, label: str = "runner") -> None:
    """Build the base runner image (CLI tools only), or a language image when `text` is given."""
    if runtime.image_exists(image) and not rebuild:
        console.print(f"[green]✓[/green] {label} image {image} already built")
        return
    console.print(f"building {label} image {image} with {runtime.name}…")
    command, context = build_command(runtime.cmd, image, text or base_dockerfile())
    with context:
        result = subprocess.run(command, check=False)
    if result.returncode != 0:
        console.print("[red]✗[/red] image build failed (see output above)")
        raise typer.Exit(1)
    console.print(f"[green]✓[/green] {label} image {image} built")


def check_coordinator(url: str) -> str | None:
    """Return a problem description, or None if the coordinator answers."""
    if reason := insecure_url_reason(url):
        return reason
    try:
        response = httpx.get(f"{url}/health", timeout=10)
        if response.status_code == 200 and response.json().get("status") == "ok":
            return None
        return f"{url} answered with HTTP {response.status_code}"
    except (httpx.HTTPError, ValueError) as exc:
        return f"cannot reach {url}: {exc}"


@app.command()
def worker(
    url: str = typer.Option(None, help="Coordinator URL (https://<machine>.<tailnet>.ts.net)"),
    join_token: str = typer.Option(None, help="Join token from the coordinator's admin"),
    yes: bool = typer.Option(False, "--yes", "-y", help="Accept defaults without asking"),
    rebuild: bool = typer.Option(False, help="Rebuild the runner image"),
    prebuild: str = typer.Option("", help="Language images to build now instead of on first use, e.g. python,node"),
):
    """Prepare this machine to lend idle compute: container runtime, runner image, coordinator, policy."""
    console.rule("MeshCompute worker setup")
    current = read_env_file(ENV_FILE)
    runtime = _ensure_runtime()
    image = current.get("MESH_RUNNER_IMAGE", DEFAULT_IMAGE)
    _build_image(runtime, image, rebuild)
    try:
        languages = normalize(prebuild)
    except LanguageError as exc:
        console.print(f"[red]✗[/red] --prebuild: {exc}")
        raise typer.Exit(1) from exc
    for name in languages:
        _build_image(runtime, image_for([name]), rebuild, dockerfile([name], base=image), describe([name]))
    if not languages:
        console.print("[dim]Language images (Python, Node.js, Go, Rust, Java, C/C++) are built the first time a "
                      "job needs one. Build some now with --prebuild python,node[/dim]")

    status = tailscale_status()
    if status is None or not status["running"]:
        console.print("[yellow]![/yellow] Tailscale is not connected. Install it (https://tailscale.com/download), "
                      "sign in, and accept the coordinator share invite from your friend.")
    else:
        console.print(f"[green]✓[/green] Tailscale connected as {status['dns_name']}")

    default_url = url or current.get("MESH_COORDINATOR_URL", "")
    while True:
        chosen = (default_url if yes and default_url else
                  typer.prompt("Coordinator URL", default=default_url or None)).strip().rstrip("/")
        problem = check_coordinator(chosen)
        if problem is None:
            console.print(f"[green]✓[/green] coordinator reachable at {chosen}")
            break
        console.print(f"[red]✗[/red] {problem}")
        if yes:
            raise typer.Exit(1)
        default_url = chosen

    updates = {"MESH_COORDINATOR_URL": chosen, "MESH_CONTAINER_RUNTIME": runtime.name}
    if credentials_path().exists():
        console.print(f"[green]✓[/green] already enrolled ({credentials_path()}); no join token needed")
    elif current.get("MESH_API_TOKEN") and current.get("MESH_JOIN_TOKEN"):
        # This machine is also the coordinator: its agent enrolls with the coordinator's own join token,
        # and we must not overwrite that token with another value.
        if join_token and join_token != current["MESH_JOIN_TOKEN"]:
            console.print("[yellow]![/yellow] this machine runs the coordinator; using its own join token instead")
        console.print("[green]✓[/green] will enroll with this coordinator's join token")
    else:
        token = join_token or current.get("MESH_JOIN_TOKEN") or ("" if yes else typer.prompt(
            "Join token (from the admin)", hide_input=True))
        if not token:
            console.print("[red]✗[/red] a join token is required for the first start")
            raise typer.Exit(1)
        updates["MESH_JOIN_TOKEN"] = token

    cores = psutil.cpu_count(logical=True) or 1
    ram_gb = psutil.virtual_memory().total / 1024**3
    has_battery = bool(getattr(psutil, "sensors_battery", lambda: None)())

    def ask(question: str, default):
        return default if yes else typer.prompt(question, default=default, type=type(default))

    def confirm(question: str, default: bool) -> bool:
        return default if yes else typer.confirm(question, default=default)

    console.print("\n[bold]Sharing policy[/bold] (you can change these later in .env)")
    updates["MESH_SHARE_CPU_CORES"] = str(max(1, min(cores, ask(f"CPU cores to share (of {cores})",
                                                                 max(1, cores // 2)))))
    updates["MESH_SHARE_MEMORY_GB"] = str(ask(f"Memory to share in GB (of {ram_gb:.0f})", max(1, int(ram_gb // 2))))
    idle_minutes = ask("Minutes without keyboard/mouse use before sharing (0 = always, for headless machines)", 5)
    updates["MESH_IDLE_SECONDS"] = str(int(idle_minutes) * 60)
    if has_battery:
        updates["MESH_REQUIRE_AC_POWER"] = "true" if confirm("Only share while plugged in?", True) else "false"
    updates["MESH_MAX_JOB_HOURS"] = str(ask("Longest job you will accept, in hours", 12))
    updates["MESH_ALLOW_SETUP"] = "true" if confirm(
        "Allow jobs to install packages (pip, npm, Go modules, Cargo crates) / download data in a setup step? "
        "(that step has internet access; the job itself never does)", False) else "false"
    write_env_file(ENV_FILE, updates, header="MeshCompute settings for this machine. Keep private.")
    console.print(f"[green]✓[/green] settings saved to {ENV_FILE}")
    console.print(Panel.fit(
        "Start sharing (keep it running; Ctrl+C to stop):\n"
        "   uv run --env-file .env mesh-agent run\n\n"
        "The first start prints a [bold]pairing code[/bold]. Read it to the admin so they can approve you.\n\n"
        "Pause any time:  uv run mesh-agent pause      Resume:  uv run mesh-agent resume\n"
        "Check:           uv run --env-file .env mesh-agent status",
        title="Next steps"))


# ---------------------------------------------------------------- doctor

def doctor():
    """Check this machine's MeshCompute setup."""
    table = Table("Check", "Result", show_header=False, box=None)

    def row(ok: bool | None, name: str, detail: str) -> None:
        mark = {True: "[green]✓[/green]", False: "[red]✗[/red]", None: "[yellow]![/yellow]"}[ok]
        table.add_row(f"{mark} {name}", detail)

    runtime, detail = detect_runtime()
    row(runtime is not None, "container runtime", detail)
    env = read_env_file(ENV_FILE)
    image = env.get("MESH_RUNNER_IMAGE", DEFAULT_IMAGE)
    if runtime:
        built = runtime.image_exists(image)
        row(built, "runner image", image if built else f"{image} not built: run `uv run mesh setup worker`")
    status = tailscale_status()
    if status is None:
        row(None, "tailscale", "not installed")
    else:
        row(status["running"], "tailscale", status["dns_name"] if status["running"] else "not connected")
    worker_url = os.getenv("MESH_COORDINATOR_URL") or env.get("MESH_COORDINATOR_URL")
    if worker_url:
        problem = check_coordinator(worker_url)
        row(problem is None, "coordinator (worker)", problem or worker_url)
    credentials = credentials_path()
    row(credentials.exists() or None, "worker enrollment", str(credentials) if credentials.exists() else "not enrolled")
    cli = read_env_file(config_path())
    if cli.get("MESH_API_TOKEN"):
        try:
            response = httpx.get(f"{cli['MESH_COORDINATOR_URL']}/api/v1/nodes", timeout=10,
                                 headers={"Authorization": f"Bearer {cli['MESH_API_TOKEN']}"})
            row(response.status_code == 200, "admin access",
                f"{len(response.json())} machines" if response.status_code == 200 else f"HTTP {response.status_code}")
        except (httpx.HTTPError, ValueError) as exc:
            row(False, "admin access", f"coordinator not running? ({exc})")
    console.print(table)
