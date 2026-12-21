# Setup

This guide connects you, the **admin** (who runs the coordinator and sends jobs), with your friends, the
**workers** (who lend idle compute). Plan on about 15 minutes for you and 10 for each friend.

- [What you need](#what-you-need)
- [Part 1: the admin (once)](#part-1-the-admin-once)
- [Part 2: each friend](#part-2-each-friend)
- [Part 3: approve each machine](#part-3-approve-each-machine)
- [Check that it works](#check-that-it-works)
- [Day to day: start, stop, pause](#day-to-day-start-stop-pause)
- [Updating](#updating)
- [Uninstalling](#uninstalling)
- [Platform notes](#platform-notes)

## What you need

| | Admin (coordinator) | Friend (worker) |
|---|---|---|
| OS | macOS, Linux or Windows | macOS, Linux or Windows (with WSL 2) |
| [Tailscale](https://tailscale.com/download) | yes, signed in | yes, signed in, with your share invite accepted |
| [uv](https://docs.astral.sh/uv/getting-started/installation/) | yes (it installs Python 3.12+ for you) | yes |
| Docker or Podman | not needed | [Docker Desktop](https://www.docker.com/products/docker-desktop/), OrbStack (macOS) or [Podman Desktop](https://podman-desktop.io/), running |
| Disk | a few hundred MB, plus uploaded bundles and outputs | about 230 MB for the base image, plus language images as jobs need them (40 MB for Python to 790 MB for Rust) |
| Stays on | while jobs run (workers report back to it) | only when lending |

Cost: Tailscale's free Personal plan covers this ([pricing](https://tailscale.com/pricing); it's for
non-commercial use). Everything else is free.

```
 friend's laptop                         your machine
┌────────────────────┐   WireGuard    ┌──────────────────────────────────────────┐
│ lc-agent         │───(Tailscale)─▶│ tailscale serve  https://you.tail.ts.net │
│  └ Docker/Podman   │  outbound only │      │ (HTTPS, real certificate)         │
│     └ job (no net) │                │      ▼                                   │
└────────────────────┘                │ coordinator on 127.0.0.1:8000            │
                                      │ lc CLI / lc dashboard (admin)        │
                                      └──────────────────────────────────────────┘
```

- Friends reach **only your coordinator machine**. Tailscale sharing exposes one machine, not your whole
  tailnet. They can't see your other devices or each other, and you can't reach their machines.
- Workers only make outbound connections, so nobody opens a port or changes their router.
- The coordinator listens on `127.0.0.1` only. `tailscale serve` is the single way in, over HTTPS.

## Part 1: the admin (once)

1. **Install Tailscale** on the machine that will run the coordinator, and sign in.
2. In the [Tailscale admin console](https://login.tailscale.com/admin/dns), open **DNS** and turn on
   **MagicDNS** and **HTTPS Certificates**. `tailscale serve` needs both to give you an `https://…ts.net`
   address.
3. **Install uv**, then clone and set up:

   ```sh
   git clone https://github.com/Kumayl-Lokhandwala/LendCompute.git
   cd LendCompute
   ./scripts/setup-coordinator.sh
   ```

   On Windows: `powershell -ExecutionPolicy Bypass -File scripts\setup-coordinator.ps1`

   The wizard:
   - generates a strong admin token and join token, and saves them to `.env` and
     `~/.lendcompute/cli.env` (both readable only by you, and never committed: `.env` is git-ignored);
   - binds the coordinator to `127.0.0.1`;
   - runs `tailscale serve --bg http://127.0.0.1:8000` (it asks first);
   - prints your coordinator URL and join token.

   On Linux, if `tailscale serve` says you lack permission, run `sudo tailscale set --operator=$USER`
   once and run the setup again.

4. **Start the coordinator** and leave it running:

   ```sh
   ./scripts/start-coordinator.sh          # Ctrl+C, or ./scripts/stop-coordinator.sh, to stop it
   ```

5. **Share the coordinator machine** with each friend: open the
   [Machines page](https://login.tailscale.com/admin/machines), click your machine's **⋯** menu, choose
   **Share…**, and invite their email. They accept the invite with their own free Tailscale account.

6. **Recommended: limit shared users to HTTPS.** In **Access controls**, keep your own rules and add a
   grant so friends can reach port 443 of the shared machine and nothing else:

   ```json
   "grants": [
     {"src": ["autogroup:member"], "dst": ["*"], "ip": ["*"]},
     {"src": ["autogroup:shared"], "dst": ["*"], "ip": ["443"]}
   ]
   ```

   If your policy still has the default `"acls": [{"action": "accept", "src": ["*"], "dst": ["*:*"]}]`,
   replace it with the grants above, because `"*"` includes shared users.

7. **Send each friend, privately** (a direct message or a call, never the repo or a group chat):
   - the coordinator URL, `https://<machine>.<tailnet>.ts.net`;
   - the join token.

## Part 2: each friend

1. Install **Tailscale**, sign in, and **accept the share invite**.
2. Install **Docker** or **Podman**, and start it. Either works: LendCompute uses whichever is running.
3. Install **uv**, then clone and set up:

   ```sh
   git clone https://github.com/Kumayl-Lokhandwala/LendCompute.git
   cd LendCompute
   ./scripts/setup-worker.sh
   ```

   On Windows: `powershell -ExecutionPolicy Bypass -File scripts\setup-worker.ps1`

   The wizard finds Docker or Podman (and offers to start the Podman VM), builds the base runner image,
   checks Tailscale, verifies it can reach the coordinator over HTTPS, asks for the join token, and asks
   what to share:

   | Question | Setting | Wizard suggests |
   |---|---|---|
   | How many cores to share | `LEND_SHARE_CPU_CORES` | half |
   | How much RAM to share | `LEND_SHARE_MEMORY_GB` | half |
   | Idle minutes before sharing starts | `LEND_IDLE_SECONDS` | 5 minutes |
   | Share only when plugged in (laptops) | `LEND_REQUIRE_AC_POWER` | yes |
   | Longest job to accept | `LEND_MAX_JOB_HOURS` | 12 hours |
   | Allow setup steps (installing packages, with network) | `LEND_ALLOW_SETUP` | **no** |

   Language images (Python, Node.js, Go, Rust, Java, C/C++) are built the first time a job needs one. To
   build some now, run `./scripts/setup-worker.sh --prebuild python,node`.

   Every setting can be changed later in `.env`. See [CONFIGURATION.md](CONFIGURATION.md) for the full list.

4. **Start sharing:**

   ```sh
   ./scripts/start-worker.sh
   ```

   The first start prints a **pairing code** such as `4F5F-C331`. Read it to the admin.

## Part 3: approve each machine

```sh
uv run lc dashboard
```

On the **Machines** tab, select the pending machine, press `a`, and type the pairing code your friend
reads to you. Or from the command line: `uv run lc approve <node-id-prefix> --pairing-code 4F5F-C331`.

Approve only if the code matches what your friend reads to you. That proves the machine in your list is
theirs and not someone who got hold of the join token. The code is checked on the coordinator and is never
shown in the dashboard. After 5 wrong codes the machine is revoked.

When everyone has joined, **close enrollment**: delete `LEND_JOIN_TOKEN` from `.env` and restart the
coordinator. Run `uv run lc setup coordinator --rotate-join-token` when you want to invite more people.

## Check that it works

```sh
uv run lc doctor                            # on any machine: runtime, image, Tailscale, coordinator, credentials
uv run lc status                            # admin: machines, approval, availability, capacity
uv run lc run examples/hello/hello.py       # admin: a 5-second job
uv run lc run examples/ten-minute           # admin: a 10-minute, 6-core job with checkpoints
```

On a worker, `uv run --env-file .env lc-agent status` shows what the agent sees: runtime, image, the
languages it offers, idle time, and whether it would accept a job right now.

## Day to day: start, stop, pause

| | macOS / Linux | Windows |
|---|---|---|
| Start the coordinator | `./scripts/start-coordinator.sh` | `scripts\start-coordinator.ps1` |
| Stop the coordinator | `./scripts/stop-coordinator.sh` | `scripts\stop-coordinator.ps1` |
| Start lending | `./scripts/start-worker.sh` | `scripts\start-worker.ps1` |
| Stop lending (jobs hand back first) | `./scripts/stop-worker.sh` | `scripts\stop-worker.ps1` |
| Stop lending right now | `./scripts/stop-worker.sh --force` | `scripts\stop-worker.ps1 -Force` |
| Pause, without stopping the worker | `uv run lc-agent pause` | same |
| Resume | `uv run lc-agent resume` | same |

On Windows, run the `.ps1` scripts as `powershell -ExecutionPolicy Bypass -File scripts\<name>.ps1`.

- **Stopping a worker** hands its running jobs back: each gets 30 seconds to save a checkpoint and then
  resumes on another machine. Ctrl+C in the worker's window does the same; press it twice to quit at once.
- **Stopping the coordinator** is safe. Workers keep retrying, keep running their jobs, and report back
  when it returns. `tailscale serve` stays configured. Run `tailscale serve off` to unpublish.
- **Just using the laptop** also works: the worker notices within seconds and hands its jobs back.

## Updating

```sh
git pull
./scripts/setup-worker.sh        # friends: rebuilds the base image if the version changed
./scripts/start-worker.sh
```

The admin restarts the coordinator after pulling. The database is migrated automatically. Workers on an
older version keep working, but may offer fewer features. For example, a worker older than the
language images offers no languages, so the coordinator only sends it jobs that need none, and the job's
waiting reason says to update.

### Upgrading from MeshCompute

The project was renamed from MeshCompute to LendCompute: the commands are now `lc` and `lc-agent`, settings
start with `LEND_`, and job files are `lc.toml` and `.lcignore`. **Existing setups keep working without
changes:**

| Before the rename | Now | Still works? |
|---|---|---|
| `mesh …`, `mesh-agent …` | `lc …`, `lc-agent …` | Use the new commands (the scripts already do) |
| `MESH_…` settings in `.env` | `LEND_…` | Yes. Re-running a setup wizard rewrites them as `LEND_…` |
| `~/.meshcompute/` | `~/.lendcompute/` | Yes, used until `~/.lendcompute` exists |
| `meshcompute.db`, `mesh-data/` | `lendcompute.db`, `lc-data/` | Yes, used until the new ones exist |
| `mesh.toml`, `.meshignore`, `mesh-results/` | `lc.toml`, `.lcignore`, `lc-results/` | Yes (`lc.toml` wins if both exist) |
| `$MESH_OUTPUT_DIR` and other job variables | `$LEND_OUTPUT_DIR`, … | Yes, jobs see both names |
| `from mesh_cli import Mesh` | `from lc_cli import LendCompute` | No: update the import |
| `meshcompute/runner…` images | `lendcompute/runner…` | No: run `./scripts/setup-worker.sh` once to build the new base image |

Friends: run `./scripts/stop-worker.sh` *before* `git pull`, then `./scripts/setup-worker.sh` and
`./scripts/start-worker.sh`. To move to the new folder names, stop the worker or coordinator first, then
rename `~/.meshcompute` to `~/.lendcompute` (and, for the admin, `meshcompute.db` to `lendcompute.db` and
`mesh-data` to `lc-data`).

## Uninstalling

On a worker:

```sh
./scripts/stop-worker.sh
rm -rf ~/.lendcompute                          # credentials, caches, environments
docker rmi $(docker images 'lendcompute/*' -q)   # or: podman rmi ...
```

Then ask the admin to run `uv run lc remove <machine>`.

On the admin's machine: stop the coordinator, run `tailscale serve off`, and delete the repository
folder (it holds `.env`, `lendcompute.db` and `lc-data/`) and `~/.lendcompute/cli.env`.

## Platform notes

**macOS.** Docker Desktop, OrbStack and Podman all run containers inside a small Linux VM, which is an
extra wall between jobs and the Mac. Idle time comes from the system (`ioreg`). If the Podman VM isn't
running, the setup offers to start it (`podman machine start`).

**Windows.** Docker Desktop and Podman both need WSL 2. Projects with heavy installs, such as PyTorch
with thousands of files, are slow through Docker Desktop's Windows file sharing. For those machines, run
the worker inside WSL (clone the repo in the Linux filesystem, e.g. `~/LendCompute`, and run the `.sh`
scripts there), or raise `LEND_SETUP_TIMEOUT_MINUTES`.

**Linux.** Rootless Podman or Docker both work. Idle detection needs X11 and `xprintidle`. On servers or
Wayland, set `LEND_IDLE_SECONDS=0` (share whenever the other rules allow). For `tailscale serve` without
sudo, run `sudo tailscale set --operator=$USER` once.

**Architectures.** Workers build their images locally, so x86_64 and arm64 (Apple Silicon, Raspberry Pi
4/5) both work. Compiled programs must be built for the worker's CPU, which happens automatically when
the job compiles them (`make`, `cargo build`, `go build`).
