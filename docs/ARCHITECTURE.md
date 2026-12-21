# Architecture

MeshCompute turns a few trusted friends' idle laptops into a private compute pool. One person, the
**admin**, runs a **coordinator** and sends jobs. Friends run a **worker agent** that lends their machine
only while they're away. Everything travels over a private Tailscale network.

For step-by-step flows (enrollment, a job's life, preemption), see [FLOWS.md](FLOWS.md).

## Components

```mermaid
flowchart TB
    subgraph admin["Your machine (admin)"]
        direction LR
        cli["mesh CLI / SDK / dashboard<br/><i>cli/mesh_cli</i>"]
        serve["tailscale serve<br/>HTTPS :443"]
        coord["Coordinator<br/>FastAPI + SQLite<br/><i>coordinator/app</i>"]
        cli -- "HTTPS, admin token" --> serve
        serve -- "127.0.0.1:8000" --> coord
    end
    subgraph friendA["Friend's laptop"]
        direction LR
        agentA["mesh-agent<br/><i>agent/mesh_agent</i>"]
        engineA["Docker or Podman"]
        jobA["Job container<br/>no network"]
        agentA --> engineA --> jobA
    end
    subgraph friendB["Another friend's laptop"]
        direction LR
        agentB["mesh-agent"]
        engineB["Docker or Podman"]
        agentB --> engineB
    end
    agentA -- "outbound HTTPS over WireGuard<br/>node secret" --> serve
    agentB -- "outbound HTTPS over WireGuard" --> serve
```

| Component | Code | Role |
|---|---|---|
| Coordinator | `coordinator/app/main.py` | The single source of truth: machines and their approval, the job queue, scheduling, leases, uploaded bundles, logs, outputs, checkpoints and the audit log. Binds to `127.0.0.1`; `tailscale serve` is the only way in. |
| Worker agent | `agent/mesh_agent/` | Runs on each friend's machine. Decides from the owner's policy whether the machine may be used right now, sends heartbeats, pulls jobs, runs them in containers, streams logs and uploads results. |
| CLI, SDK, dashboard | `cli/mesh_cli/` | What the admin uses: `mesh run`, `mesh map`, `mesh dashboard` (Textual), the Python `Mesh` SDK, and the `mesh setup` wizards. |
| Container runtime | Docker or Podman | Isolates each job. The agent finds whichever is running (`agent/mesh_agent/runtime.py`). |
| Runner images | `agent/mesh_agent/languages.py` | A small base image plus language images built on demand (see below). |
| Tailscale | external | Private WireGuard network with MagicDNS and HTTPS certificates. Friends reach only the shared coordinator machine. |
| Website | `website/` | Static Next.js landing page. Not part of the runtime. |

### Why a pull model

Workers **only make outbound connections**: they ask the coordinator for work, and nothing ever connects
to a laptop. So nobody opens a router port, laptops can sit behind any NAT, and only one machine (the
coordinator) has to be reachable, and only inside the tailnet.

## Coordinator internals

### Data

A single SQLite database (`meshcompute.db` at the repo root, or `MESH_DB_PATH`) holds three tables:

- **nodes**: hardware (cores, RAM, CPU load), owner policy reported on every heartbeat (shared cores and
  memory, max job length, setup allowed, allowed images, languages), approval state, a hash of the node's
  secret, and the jobs it reports running.
- **jobs**: the request (command, cores, memory, time limit, bundle hash, languages, installs, setup,
  environment, input), state, assigned node, attempts, lease expiry, result, error, output and
  checkpoint hashes.
- **audit**: enrollments, approvals, revocations, submissions, cancellations and failed logins.

Files live under `mesh-data/` (or `MESH_DATA_DIR`):

```
mesh-data/
  artifacts/<sha[:2]>/<sha256>   bundles, outputs and checkpoints, content-addressed (deduplicated)
  logs/<job-id>.log              job logs, appended by workers, capped at MESH_MAX_LOG_MB
  coordinator.pid                written while the coordinator runs (used by stop-coordinator)
```

### Scheduling

Every request runs a short maintenance pass first (`maintain()`):

1. **Refresh node status.** A node with no heartbeat for 15 seconds is `offline`.
2. **Expire pending machines** that were never approved, after 24 hours.
3. **Recover jobs.** A `running` job whose lease expired goes back to the queue. After 3 lost attempts it
   fails. A `scheduled` job whose node went away or stopped accepting work is requeued at once.
4. **Assign queued jobs**, oldest first. A machine is eligible if it is online, approved and accepting
   jobs, and it:
   - has a container runtime;
   - shares enough cores and RAM, after subtracting the jobs already reserved on it;
   - has that much RAM free right now;
   - accepts jobs as long as this one's time limit;
   - allows setup steps, if the job needs one (requirements, a setup command or dependency installs);
   - offers every language the job needs, or allows the custom image it names.

   Among eligible machines it picks the one with the most free capacity, then the lowest CPU load.

A machine runs **as many jobs at once as fit** in what its owner shares. Jobs that can't be placed stay
`queued` with a plain-language `waiting_reason` for each machine, for example
`maya-mbp: accepts jobs up to 3h, job asks for 6h`.

### Leases

When a worker claims a job, the job becomes `running` with a 30-second lease. Each heartbeat (every 5
seconds) lists the jobs the agent is running, which renews their leases. If an agent reports that it is
no longer running a job, the coordinator requeues it at once. If a job is cancelled, the next heartbeat
response tells the agent to stop it.

### Job states

```mermaid
stateDiagram-v2
    [*] --> queued: mesh run / mesh map
    queued --> scheduled: a machine has room
    scheduled --> queued: machine went offline or stopped sharing
    scheduled --> running: worker claims it (attempt + 1)
    running --> completed: exit code 0
    running --> failed: non-zero exit, timeout, limits, setup failure
    running --> queued: owner came back (attempt refunded) or lease expired
    running --> failed: lease lost 3 times
    queued --> cancelled: mesh cancel
    scheduled --> cancelled: mesh cancel
    running --> cancelled: mesh cancel
    completed --> [*]
    failed --> [*]
    cancelled --> [*]
```

### Machine states

```mermaid
stateDiagram-v2
    [*] --> pending: worker enrolls with the join token
    pending --> approved: admin types the matching pairing code
    pending --> revoked: admin rejects, or 5 wrong codes
    pending --> [*]: not approved within 24 h (removed)
    approved --> revoked: mesh revoke
    revoked --> [*]: mesh remove
```

Separately, every machine is `online` or `offline` (heartbeats), and `accepting_jobs` or not (the
owner's policy: idle time, AC power, sharing hours, pause switch, CPU load).

### API

All endpoints are under `/api/v1` except `/health`. Admin endpoints need `Authorization: Bearer
<MESH_API_TOKEN>`. Enrollment needs the join token. Worker endpoints need the node's own secret, and a
worker can only touch jobs currently assigned to it.

| Endpoint | Who | Purpose |
|---|---|---|
| `GET /health` | anyone | Liveness check |
| `POST /nodes/enroll` | join token | Register a machine (starts `pending`) and get its secret and pairing code |
| `POST /nodes/{id}/heartbeat` | node | Report hardware, policy and running jobs; receive approval state and jobs to abort |
| `GET /nodes/{id}/jobs/next` | node | Claim the next job assigned to this machine |
| `GET /jobs/{id}/bundle` | node | Download the job's project bundle |
| `POST /jobs/{id}/logs` | node | Append log output |
| `POST /jobs/{id}/output`, `POST /jobs/{id}/checkpoint` | node | Upload outputs or a checkpoint |
| `GET /jobs/{id}/checkpoint` | node, admin | Download the latest checkpoint (to resume, or to inspect) |
| `POST /jobs/{id}/result` | node | Report completed, failed or preempted |
| `GET /nodes`, `GET /nodes/{id}` | admin | List or inspect machines |
| `POST /nodes/{id}/approve` | admin | Approve with the pairing code (checked on the server, never returned) |
| `POST /nodes/{id}/revoke`, `DELETE /nodes/{id}` | admin | Cut off or forget a machine |
| `PUT /bundles/{sha256}` | admin | Upload a project bundle (skipped if already stored) |
| `POST /jobs`, `GET /jobs`, `GET /jobs/{id}` | admin | Submit, list and inspect jobs |
| `GET /jobs/{id}/logs`, `GET /jobs/{id}/output` | admin | Read logs, download outputs |
| `POST /jobs/{id}/cancel` | admin | Cancel a job |
| `GET /audit` | admin | Security log |

## Worker internals

### The agent loop (`agent/mesh_agent/main.py`)

Every 5 seconds, or sooner when a job finishes, the agent:

1. checks the container runtime and the base image;
2. evaluates the owner's policy (`policy.py`): paused, sharing hours, battery and AC, keyboard and mouse
   idle time, CPU load;
3. stops all running jobs if the owner is back or the machine should no longer be shared;
4. sends a heartbeat with hardware, policy, capabilities and the jobs it is running;
5. stops any job the coordinator asks it to abort (cancelled, or reassigned);
6. while there is room, claims and starts jobs, each on its own thread.

On Ctrl+C, SIGTERM or `mesh-agent stop` it stops taking work, gives running jobs their checkpoint
window, keeps heartbeating until each has been handed back, and exits.

### Running a job (`agent/mesh_agent/executor.py`)

```mermaid
flowchart TD
    A[Claimed job] --> B{Image ready?}
    B -- "language image missing" --> B2["Build it on the host<br/>(first job that needs it)"]
    B -- yes --> C
    B2 --> C[Download bundle, verify SHA-256, extract safely]
    C --> D[Restore checkpoint if a previous attempt saved one]
    D --> E{Needs setup?<br/>requirements, setup command,<br/>npm / Go / Cargo installs}
    E -- no --> G
    E -- yes --> F{Cached environment<br/>for this key?}
    F -- yes --> G
    F -- no --> F2["Setup container: network ON,<br/>project read-only, writes /job/env"]
    F2 --> G["Job container: network OFF,<br/>read-only root, non-root, limits"]
    G --> H[Stream logs, sync checkpoints every 10 min,<br/>watch time, disk and log limits]
    H --> I[Upload outputs, report result]
```

Inside the job container:

| Path | Contents | Mode |
|---|---|---|
| `/job/src` | A copy of the project (the working directory) | writable |
| `/job/input/input.json` | The job's input (`mesh map` item or SDK argument), also `$MESH_INPUT` | read-only |
| `/job/output` | Everything written here is returned (`$MESH_OUTPUT_DIR`) | writable |
| `/job/checkpoint` | Saved on preemption and every 10 minutes, restored on resume (`$MESH_CHECKPOINT_DIR`) | writable |
| `/job/env` | The cached environment from the setup step: venv, `node_modules`, Go module cache, vendored crates, `cache/` (`$MESH_CACHE_DIR`) | read-only |
| `/job/scratch` | `HOME` and `TMPDIR`, discarded afterwards | writable |
| `/tmp` | Small tmpfs, mounted `noexec` | writable |

Container flags for every job: `--network=none`, `--read-only`, `--cap-drop=ALL`,
`--security-opt=no-new-privileges`, `--user=10001:10001`, `--pids-limit=1024`, `--cpus`, `--memory`,
and `--pull=never`. The setup step uses the same flags but with network access, and only on machines
whose owner set `MESH_ALLOW_SETUP=true`.

On the worker, everything lives in `~/.meshcompute/` (or `MESH_AGENT_HOME`):

```
~/.meshcompute/
  node.json          this machine's id, secret and pairing code (owner-only)
  jobs/              per-job working directories, deleted after each job
  envs/<key>/        cached setup environments, evicted beyond MESH_MAX_ENV_CACHE_GB
  pip-cache/         pip and npm download caches
  agent.pid          written while the agent runs (used by stop-worker)
  paused             present while sharing is paused (mesh-agent pause)
```

### Images and languages

Each worker builds a small **base image** (`meshcompute/runner:0.3`, Debian with git, curl, wget, jq,
sqlite3 and zip: about 230 MB) during setup. A job's languages (`python`, `node`, `go`, `rust`, `java`,
`c`) map to an image such as `meshcompute/runner-python-c:0.3`, which the worker builds **the first time a
job needs it**, layered on the base. The Dockerfiles are generated in `languages.py` from per-language
fragments: toolchains are copied from the official `python`, `node`, `golang` and `rust` images, and
Java and the C toolchain come from Debian packages. `mesh-agent dockerfile python node` prints exactly what
a worker would build.

The CLI detects the languages from the command (`node bench.js` means `node`; a shell script or Makefile
is scanned for the tools it calls) and from dependency files.

### Dependencies

Because jobs have no network, dependencies are installed in the setup step, once per machine, and cached
under a key made from the image, the requirements file, the setup command and every manifest and
lockfile:

| Ecosystem | Detected from | Installed with | Used at run time via |
|---|---|---|---|
| Python | `requirements = ...` | `pip install -r` into a venv | `PATH`, `VIRTUAL_ENV` |
| Node.js | `package.json` with dependencies | `npm ci` (or `npm install`) | `node_modules` linked into the project, `.bin` on `PATH` |
| Go | `go.mod` with `require` (not vendored) | `go mod download` | `GOMODCACHE`, `GOPROXY=off` |
| Rust | `Cargo.toml` with dependencies | `cargo vendor` | Cargo source replacement, `CARGO_NET_OFFLINE=true` |

## CLI, SDK and dashboard

- `mesh run` bundles a project (skipping `.git`, virtualenvs, `node_modules` and secrets such as `.env`,
  `*.pem`, `*.key`, plus `.meshignore` patterns), uploads it once by content hash, submits the job,
  streams the log, and downloads outputs.
- `mesh map` submits one job per input line as a group and collects results in input order.
- The SDK (`mesh_cli.sdk.Mesh`) does the same from Python. Results travel as JSON, never pickles.
- `mesh dashboard` is a Textual app polling the coordinator every 3 seconds, with tabs for machines,
  jobs (with the selected job's live log) and the security log.

## Design decisions

| Decision | Why |
|---|---|
| Pull model, outbound-only workers | No open ports, works behind any NAT, one reachable machine |
| Tailscale with node sharing | Free, encrypted, real HTTPS certificates; friends see one machine, not your network |
| Jobs never have network access | The main protection against a job being used to attack anyone |
| Setup step with network, opt-in per machine | Packages must come from somewhere; each owner decides |
| Pairing codes checked on the server | The admin proves which physical machine they are approving; the API never reveals the code |
| SQLite and content-addressed files | A friends' network needs no database server; uploads deduplicate |
| Generated images per language set | Small machines stay small; each toolchain is built only where used |
| Leases with heartbeats | Laptops sleep and drop off Wi-Fi; jobs must come back without the admin noticing |
| Checkpoint handoff on preemption | Owners get their machine back within seconds, and long jobs still finish |
