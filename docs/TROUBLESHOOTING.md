# Troubleshooting: common problems and fixes

Start with **`uv run lc doctor`** on the machine with the problem. It checks the container runtime,
images, Tailscale, the coordinator and credentials, and says what to fix. On a worker,
`uv run --env-file .env lc-agent status` shows what the agent sees right now.

- [Setup and connecting](#setup-and-connecting)
- [Approving machines](#approving-machines)
- [A job stays queued](#a-job-stays-queued)
- [A job fails](#a-job-fails)
- [Slow or stuck jobs](#slow-or-stuck-jobs)
- [Languages and dependencies](#languages-and-dependencies)
- [Stopping and restarting](#stopping-and-restarting)
- [Dashboard and CLI](#dashboard-and-cli)
- [Disk space](#disk-space)

## Setup and connecting

**`tailscale serve` fails with a certificate or HTTPS error**
Turn on **MagicDNS** and **HTTPS Certificates** in the Tailscale admin console (DNS page), then run
`./scripts/setup-coordinator.sh` again.

**`tailscale serve`: access denied (Linux)**
Run `sudo tailscale set --operator=$USER` once, then run the setup again.

**Worker: "refusing to use plain HTTP to …"**
The URL is `http://` to a public address, so tokens would cross the internet unencrypted. Use the
`https://<machine>.<tailnet>.ts.net` address that `setup-coordinator` printed.

**Worker: "cannot reach the coordinator"**
In order of likelihood:
1. The friend hasn't accepted the Tailscale share invite, or is signed in to a different Tailscale
   account.
2. Tailscale is disconnected on either machine (`tailscale status`).
3. The coordinator isn't running (`./scripts/start-coordinator.sh`).
4. Your access rules don't allow shared users on port 443 (see [SETUP.md](SETUP.md#part-1-the-admin-once)).

From the friend's machine, `curl https://<machine>.<tailnet>.ts.net/health` should print `{"status":"ok",...}`.

**"no Docker/Podman running" / the setup can't find a runtime**
Start Docker Desktop, OrbStack or Podman Desktop. For Podman on macOS or Windows, the VM must be
running: `podman machine start` (the setup offers to do this). If both are installed, choose one with
`LEND_CONTAINER_RUNTIME=docker` or `podman`.

**Machine shows "runner image not built"**
Run `./scripts/setup-worker.sh` again (`--rebuild` forces a rebuild). It also happens after switching
between Docker and Podman, because each keeps its own images, and after updating from MeshCompute,
whose images had other names (see [SETUP.md → Upgrading from MeshCompute](SETUP.md#upgrading-from-meshcompute)).

**`command not found: mesh` / `mesh-agent`**
The commands were renamed to `lc` and `lc-agent`. Old settings and folders keep working; see
[SETUP.md → Upgrading from MeshCompute](SETUP.md#upgrading-from-meshcompute).

**Machine shows "cannot measure user idle time"**
Linux without X11 can't read keyboard and mouse idle time (`xprintidle`). On always-on machines set
`LEND_IDLE_SECONDS=0`.

**"No admin token" when running `lc`**
Run `./scripts/setup-coordinator.sh` on the admin's machine (it writes `~/.lendcompute/cli.env`), or run
`lc` from the repository folder after setup.

## Approving machines

**The pairing code is wrong or missing in the dashboard**
That's intentional. The dashboard never shows the code: the friend reads it to you from *their* screen,
and you type it in. That's what proves the pending machine is really theirs.

**"Wrong pairing code"**
Ask the friend to read it again from the worker's window (it looks like `4F5F-C331`; dashes and case don't
matter). Check that you selected the right pending machine. After 5 wrong codes the machine is revoked:
`lc remove` it, and the friend deletes `~/.lendcompute/node.json` and starts the worker again to get a new
code.

**The friend lost their pairing code**
`uv run --env-file .env lc-agent status` on their machine shows it again.

**A pending machine disappeared**
Machines not approved within 24 hours are removed. The friend restarts the worker to enroll again.

**"Enrollment is closed (LEND_JOIN_TOKEN is not set)"**
You removed `LEND_JOIN_TOKEN`. Run `uv run lc setup coordinator --rotate-join-token`, restart the
coordinator, and send the new token privately.

## A job stays queued

`lc jobs`, the dashboard, and `lc run` itself show why, for each machine:

| Waiting reason | Fix |
|---|---|
| `no approved machines yet` | Approve a machine (dashboard, `a`) |
| `offline` | The worker isn't running, or the laptop is asleep or offline |
| `not sharing right now: owner active 40s ago` | Normal: the owner is using it. It starts after `LEND_IDLE_SECONDS` of idle time |
| `not sharing right now: on battery power` | Plug in, or the owner sets `LEND_REQUIRE_AC_POWER=false` |
| `not sharing right now: outside sharing hours` | `LEND_SHARE_HOURS` on that machine |
| `not sharing right now: CPU busy (45%)` | The owner's own programs are using the CPU (`LEND_MAX_CPU_PERCENT`) |
| `not sharing right now: paused by owner` | The owner runs `lc-agent resume` |
| `shares 4 cores, job needs 6` | Lower `--cpus`, or the owner raises `LEND_SHARE_CPU_CORES` |
| `shares 2.0 GiB RAM, job needs 4.0 GiB` | Lower `--memory`, or the owner raises `LEND_SHARE_MEMORY_GB` |
| `only 1.2 GiB RAM free right now` | The machine is low on memory; it starts when memory frees up |
| `accepts jobs up to 3h, job asks for 6h` | Lower `--timeout`, or the owner raises `LEND_MAX_JOB_HOURS` |
| `doesn't allow setup steps (LEND_ALLOW_SETUP=false)` | The job installs packages. The owner sets `LEND_ALLOW_SETUP=true`, or drop `requirements` / `setup` / use `--no-install` |
| `doesn't offer go (set LEND_LANGUAGES there, or update its LendCompute)` | The owner adds the language to `LEND_LANGUAGES`, or updates (`git pull`) if their worker predates language images |
| `doesn't allow image …` | The owner adds it to `LEND_ALLOWED_IMAGES` |
| `busy with other jobs` | Its shared cores are in use. It starts when one finishes |
| `no Docker/Podman running` | The owner starts Docker or Podman |

## A job fails

**Exit code 127, "command not found"**
The program isn't in the job's image. Usually a language wasn't detected, for example a shell script
calling a tool by a name the CLI doesn't recognize. Pass `--lang node` (or `python,c`, …) or set
`languages = [...]` in `lc.toml`.

**`ModuleNotFoundError` / `Cannot find module` / unresolved imports**
Dependencies weren't installed. Python needs `--requirements requirements.txt` (or `requirements = ...`);
Node, Go and Rust dependencies are detected from `package.json`, `go.mod` and `Cargo.toml`. Check that
`lc run` printed `dependencies: ...`, and that you didn't pass `--no-install`.

**Network errors inside the job (`Could not resolve host`, `ENOTFOUND`, `dial tcp`)**
Jobs never have network access, by design. Download what you need in the setup step: `requirements`,
dependency files, or a `setup = [...]` command that saves files to `$LEND_CACHE_DIR`.

**"setup step failed …; see the job log"**
Read the log (`lc logs <id>`). Common causes: a typo in a package name, a version that doesn't exist for
Linux, a native build missing a compiler (add `c` to `languages`), or the timeout (below).

**Go: "missing go.sum entry"**
Run `go mod tidy` locally and include `go.sum`. Modules are downloaded in the setup step, and the job
runs with downloads turned off.

**Node native modules (bcrypt, sqlite3, sharp…) fail to build**
node-gyp needs a compiler and Python: set `languages = ["node", "c", "python"]`.

**Rust: a crate's build script fails with "linker not found" or `cc` errors**
The Rust image includes the C toolchain. If you chose languages yourself, include `rust` (not just `c`).
Crates needing system libraries (OpenSSL, for example) need those libraries in the image: prefer
pure-Rust features (`rustls`), or use a custom image the owner allows.

**"timed out after 60 minutes"**
The default timeout is 1 hour. Set `--timeout 6h` or `timeout = "6h"`.

**"used 21.3 GiB of disk, over this machine's limit"**
The job wrote more than `LEND_MAX_JOB_DISK_GB` (default 20). Write less, or clean up temporary files.

**"produced more than 200 MiB of log output"**
Print less: log progress every N steps instead of every step.

**"Lost contact with the worker 3 times"**
The job's machine went away three times (sleep, Wi-Fi, crash) before the job finished. Add checkpoints
so progress carries over, and check the workers' power settings (macOS: prevent sleep while plugged in;
Windows: set sleep to "never" on AC power).

**"Permission denied" / "Read-only file system" writing a file**
Only `$LEND_OUTPUT_DIR`, `$LEND_CHECKPOINT_DIR`, the project folder, `$HOME` and `$TMPDIR` are
writable. `/tmp` is small (256 MB) and can't run programs: build into `$HOME` instead.

**The output folder is empty**
Only files written to `$LEND_OUTPUT_DIR` come back. Writing to the project folder works, but that copy is
thrown away.

**Error: `myproject does not exist`**
Commands in docs and examples use placeholder names. Run `lc run` on a real file or folder, e.g.
`lc run examples/hello/hello.py`.

## Slow or stuck jobs

**The log is quiet for a long time at "installing" / "building image"**
The first job of a kind on a machine does the slow parts once: building a language image (under a minute
to a few minutes; Rust is the largest) and installing dependencies (PyTorch is about 1 GB). Later jobs reuse
both. Watch progress with `docker stats` / `podman stats` on the worker. Network traffic means it's still
downloading.

**PyTorch (or another big install) takes forever, or times out, on Windows**
Docker Desktop's file sharing between Windows and its VM is very slow for installs with thousands of small
files. CPU sits at a few percent and block I/O barely moves. Fixes, best first:
1. Run the worker inside WSL: clone the repo in the Linux filesystem (`~/LendCompute`) and use the `.sh`
   scripts.
2. Raise `LEND_SETUP_TIMEOUT_MINUTES` (e.g. `90`) so the first install can finish. Later jobs use the cache.
3. Use the CPU-only PyTorch index in `requirements.txt` (as `examples/tiny-llm` does), which is much smaller.

**A job finished but still shows as running or queued**
Machines report results immediately, and the coordinator requeues lost jobs within 30 seconds. If a job
still looks stuck, check `lc job <id>`: the worker may still be uploading large outputs. Restarting a worker
makes it report what it's actually running; anything it lost is requeued at once.

**The job restarted from the beginning after being interrupted**
It didn't save a checkpoint. See [USAGE.md → Writing a good job](USAGE.md#writing-a-good-job).

**The job uses only one core**
Use `$LEND_CPUS`: pass it to your thread pool, `make -j`, `cargo build -j`, `torch.set_num_threads`, and so on.
`OMP_NUM_THREADS` and `MKL_NUM_THREADS` are already set.

**Jobs keep moving between machines**
Owners are using their laptops, which pre-empts jobs within seconds. That's the deal with borrowed machines:
checkpoint often, or ask a friend to lend an always-on machine with `LEND_IDLE_SECONDS=0`.

## Languages and dependencies

**The wrong languages were detected**
Detection reads the command, shell scripts and Makefiles for tool names, so a script that merely mentions
`python3` adds Python. Set them yourself: `--lang go` or `languages = ["go"]`. `--lang none` uses the
base image (shell tools only).

**Dependencies are installed again after changing nothing**
The cache key includes every manifest and lockfile. Changing `package.json` or `package-lock.json`
re-installs. So does a new machine, because caches are per machine, and an evicted cache (beyond
`LEND_MAX_ENV_CACHE_GB`).

**yarn or pnpm projects**
Dependencies are installed with npm from `package.json`. Commit a `package-lock.json`, or use a `setup`
command that runs your tool (it isn't in the image, so install it with npm first).

**"building image … failed; see the job log"**
Usually a network problem pulling the official toolchain image. The next job retries. Check the worker can
reach Docker Hub (`docker pull debian:trixie-slim`).

## Stopping and restarting

**"The worker is already running (pid …)"**
Only one worker runs per machine. Stop it with `./scripts/stop-worker.sh`. If that process is gone, for
example after a crash, start again: stale pid files are ignored.

**`stop-worker` waits a long time**
It lets running jobs save checkpoints and hands them back, which takes up to 2 minutes. To quit
immediately: `./scripts/stop-worker.sh --force` (Windows: `-Force`). The jobs move when their leases
expire, without a fresh checkpoint.

**"The coordinator is already running (pid …)"**
Stop it first with `./scripts/stop-coordinator.sh`. If something else is using port 8000, set `LEND_PORT`
and re-run `setup-coordinator` so `tailscale serve` points at the new port.

**Leftover job containers after a crash**
The worker removes its own leftover containers when it starts. To remove them manually:
`docker ps -a --filter label=io.lendcompute.job` (or `podman …`), then `docker rm -f <ids>`.

**Moved the coordinator to another machine**
Copy `.env`, `lendcompute.db` and `lc-data/` to the new machine, run `setup-coordinator` there, and
share the new machine with your friends. Workers need the new URL: run `./scripts/setup-worker.sh` again.

## Dashboard and CLI

**The dashboard flickers or jumps when switching tabs**
Update to the latest version (`git pull`). Older versions overflowed by one row on some terminal sizes.
Use a terminal at least 80×24.

**Keys don't do anything in the dashboard**
Select a row first (↑/↓). `a` works only on pending machines, `c` on queued or running jobs, and `d` on jobs
with outputs.

**Ctrl+C in `lc run` stopped my job?**
No. Ctrl+C stops watching, and the job keeps running. `lc logs -f <id>` watches again; `lc cancel <id>`
stops it.

## Disk space

On workers:

```sh
docker images 'lendcompute/*'            # or: podman images
docker rmi lendcompute/runner-rust:0.3    # remove language images you don't need; they rebuild on demand
```

Images from before the rename to LendCompute (`meshcompute/runner…`, `meshcompute/python-runner:0.1`)
are no longer used and can be removed: `docker rmi $(docker images 'meshcompute/*' -q)`. Setup environments in `~/.lendcompute/envs` are capped
at `LEND_MAX_ENV_CACHE_GB` and evicted automatically.

On the admin's machine, `lc-data/` holds bundles, outputs, checkpoints and logs. Logs and
outputs of old jobs can be deleted when you no longer need them. Stop the coordinator first, and don't
delete files that queued or running jobs still use (their bundles and checkpoints).
