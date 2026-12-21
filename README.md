# MeshCompute

Borrow your friends' idle laptops for real work: scripts, parameter sweeps, simulations and CPU training
runs, in Python, Node.js, Go, Rust, Java or C/C++ (any command that runs on Linux).
They lend compute only while they're away from the keyboard, and get their machine back the moment
they return. Interrupted jobs checkpoint and resume on the next free machine.

- **Private:** everything runs over Tailscale. The coordinator is never on the public internet.
- **Consent first:** you approve each machine by its pairing code. Each owner sets how many cores and
  how much RAM they share, when they share, and what jobs may do.
- **Contained:** jobs run in Docker *or* Podman (whichever the friend has) with no network,
  a read-only root, no capabilities, a non-root user, and resource and time limits.

**Setup:** follow **[docs/SETUP.md](docs/SETUP.md)**. In short:

```sh
# you (admin)                                   # each friend
./scripts/setup-coordinator.sh                  ./scripts/setup-worker.sh
./scripts/start-coordinator.sh                  ./scripts/start-worker.sh   # prints a pairing code
uv run mesh dashboard   # approve them here
./scripts/stop-coordinator.sh                   ./scripts/stop-worker.sh    # when you're done
```

On Windows use the `.ps1` scripts (`powershell -ExecutionPolicy Bypass -File scripts\stop-worker.ps1`).
Stopping a worker hands its running jobs back: each gets 30 seconds to save a checkpoint and resumes on
another machine (`--force` ends it at once). Ctrl+C in the worker's window does the same. Stopping the
coordinator is safe too: workers keep retrying, and finish and report their jobs when it is back.

## Documentation

| | |
|---|---|
| [Setup](docs/SETUP.md) | Admin and friend setup with Tailscale, start/stop, updating, platform notes |
| [Usage](docs/USAGE.md) | `mesh run`, `mesh map`, the SDK, the dashboard, writing good jobs, command reference |
| [Use cases](docs/USE_CASES.md) | Sweeps, CPU training, simulations, batch files, builds, with patterns |
| [Architecture](docs/ARCHITECTURE.md) · [Flows](docs/FLOWS.md) | How it works, with diagrams |
| [Security](docs/SECURITY.md) | Trust model, protections, limits, hardening checklist |
| [Configuration](docs/CONFIGURATION.md) | Every setting, `mesh.toml`, job environment |
| [Troubleshooting](docs/TROUBLESHOOTING.md) | Common problems and their fixes |

## Sending work

Use `uv run mesh …` inside the repo, or add `alias mesh='uv run --project /path/to/MeshCompute mesh'`
to your shell profile so `mesh` works in any folder. The full guide is [docs/USAGE.md](docs/USAGE.md).

### Run a script or a project: `mesh run`

```sh
mesh run hello.py                                  # one file (also .js .ts .go .java .c .cpp .rs .sh)
mesh run . -- python train.py --epochs 3           # a folder, with an explicit command
mesh run ./engine -- cargo run --release           # any language: see "Languages" below
mesh run examples/tiny-llm                         # a folder with a mesh.toml
mesh run train.py --cpus 4 --memory 6GiB --timeout 8h --requirements requirements.txt
```

The project is uploaded as a bundle. `.git`, virtualenvs, `node_modules` and **secrets such as `.env`,
`*.pem` and `*.key`** are always skipped; add your own patterns to `.meshignore`. The log streams live,
and when the job finishes everything it wrote to `$MESH_OUTPUT_DIR` is downloaded to `mesh-results/`.
Press Ctrl+C to stop watching; the job keeps running. Use `mesh logs -f <id>` to watch again and
`mesh cancel <id>` to stop it.

`mesh.toml` in a project folder:

```toml
name = "tiny-llm"
command = ["python", "train.py", "--steps", "3000"]
cpus = 4
memory = "4GiB"
timeout = "6h"
requirements = "requirements.txt"   # pip-installed in a cached setup step
setup = ["python", "prepare.py"]    # also in the setup step, e.g. download a dataset
# languages = ["python", "c"]       # default: detected from the command
# install = ["node"]                # npm / Go / Cargo dependencies; default: detected
exclude = ["data/raw"]
[env]
WANDB_MODE = "offline"
```

### Fan out over many inputs: `mesh map`

```sh
mesh map sweep.py --inputs params.jsonl --cpus 1 --memory 512MiB
```

There's one job per line (JSON per line, a `.json` list, or plain text lines). The jobs are packed onto
every free machine, as many at once as each owner's shared cores allow. Each job reads its input from
the file at `$MESH_INPUT` and can write `$MESH_OUTPUT_DIR/result.json`. Results land in
`mesh-results/<name>-<id>/results.jsonl`, in input order.

### From Python: the SDK

```python
from mesh_cli import Mesh

def evaluate(params):                 # top-level function; arguments and results are JSON
    return {"lr": params["lr"], "score": train_and_score(params)}

if __name__ == "__main__":            # required: workers import this file
    mesh = Mesh()
    results = mesh.map(evaluate, [{"lr": 0.1}, {"lr": 0.01}], cpus=2, memory="2GiB",
                       requirements="requirements.txt")

    job = mesh.run("train.py", project=".", cpus=4, memory="6GiB", timeout="8h")
    job.wait(stream_logs=True)
    job.download("results/")
```

Results come back as JSON, never as pickles, so a misbehaving worker can't run code on your machine.
To use the SDK in your own project: `uv add --editable /path/to/MeshCompute/cli`.

### Watching: `mesh dashboard`

A live terminal dashboard with tabs for **Machines** (approval, availability, runtime, capacity),
**Jobs** (with the selected job's log streaming beside the list) and **Security log**. Keys: `a` approve,
`x` revoke, `c` cancel, `d` download outputs, `1`/`2`/`3` switch tabs, `q` quit.

Other commands: `mesh status`, `mesh jobs`, `mesh job <id>`, `mesh logs [-f] <id>`,
`mesh download <id> [--checkpoint]`, `mesh cancel <id>`, `mesh approve`, `mesh revoke`, `mesh remove`,
`mesh audit`, `mesh doctor`. Job and machine IDs can be shortened to their first 8 characters.

## Training models on borrowed CPUs

`examples/tiny-llm` trains a small character-level GPT (PyTorch) and shows the pattern for long jobs:

1. **Setup step, cached per machine:** `requirements.txt` (CPU-only PyTorch) and `prepare.py` (downloads
   the training text into `$MESH_CACHE_DIR`). This is the only step with internet access, and it runs only
   on machines whose owner set `MESH_ALLOW_SETUP=true`.
2. **Training runs offline** using `$MESH_CPUS` threads.
3. **Checkpoints:** the script saves to `$MESH_CHECKPOINT_DIR` atomically, every N steps and when it
   receives SIGTERM. The agent uploads the checkpoint when the owner comes back (and every 10 minutes),
   and the job resumes from it on the next free machine. Load checkpoints with
   `torch.load(..., weights_only=True)`: they may come from someone else's machine.
4. Outputs (`model.pt`, `sample.txt`, `result.json`) are written to `$MESH_OUTPUT_DIR` and downloaded to you.

Tested end to end on this repo's Podman setup: paused mid-training at step 259, resumed at 259 on the next
run with the cached environment, finished, and outputs downloaded.

**What to expect:** CPU training suits small models: char-level and nano-GPT scale, fine-tuning small
models, LoRA on small checkpoints, and hyperparameter sweeps (`mesh map`, one config per machine).
**One training run uses one machine.** Splitting a single run across laptops over Wi-Fi would spend
more time syncing gradients than computing. There is no GPU support: containers on macOS can't use
the Apple GPU.

## Environment inside a job

| Variable | Meaning |
|---|---|
| `MESH_INPUT` | JSON input file (`mesh map` item, SDK argument) |
| `MESH_OUTPUT_DIR` | Everything written here is returned to you |
| `MESH_CHECKPOINT_DIR` | Saved on preemption and periodically; restored when resuming elsewhere |
| `MESH_CACHE_DIR` | Data downloaded by the setup step (read-only while the job runs) |
| `MESH_CPUS` | Cores granted (`OMP_NUM_THREADS` and `MKL_NUM_THREADS` match) |
| `MESH_JOB_ID`, `MESH_ATTEMPT` | Identifiers |

The working directory is a writable copy of your project. `HOME` and `TMPDIR` are scratch space that is
discarded.

### Languages

Workers start with a small **base image** (Debian plus git, curl, wget, jq, sqlite3, zip; about 230 MB,
no programming languages). Each job says which languages it needs, and a worker builds an image with
exactly those toolchains **the first time a job asks for them**, then reuses it:

| Language | Name | Toolchain |
|---|---|---|
| Python | `python` | Python 3.12, pip, venv |
| JavaScript | `node` | Node.js LTS, npm, npx |
| Go | `go` | latest Go |
| Rust | `rust` | stable Rust and Cargo |
| Java | `java` | OpenJDK 21 |
| C / C++ | `c` | gcc, g++, make, pkg-config |

You rarely name them yourself: `mesh run` reads the command (`node bench.js` → node, `cargo run` → rust,
`sh -c "javac Main.java && java Main"` → java, `make` or `bash run.sh` → what the Makefile or script
calls, a `requirements` file → python) and prints what it picked. To choose, pass
`--lang python,c` (or `--lang none` for just the CLI tools), or set `languages = ["python", "c"]` in
`mesh.toml`. Images are layered on the base, so the base is stored once. On top of it, Python adds about
40 MB, Node.js 170 MB, C/C++ and Go 250 MB each, Java 310 MB and Rust 790 MB (it needs the C linker
too); a first build takes from under a minute to a few minutes, depending on the connection. Workers can build images in advance with `./scripts/setup-worker.sh --prebuild python,node`,
and `uv run mesh-agent dockerfile python node` prints exactly what a worker would build.

Owners choose what their machine builds with `MESH_LANGUAGES` (default `all`; e.g. `python,node`, or
`none`). The coordinator only sends a job to machines that offer its languages; otherwise `mesh jobs`
shows why it waits. Owners can also allow other images with `MESH_ALLOWED_IMAGES`, and jobs pick one
with `image = "..."` instead of `languages`.

### Dependencies

Jobs have no network while they run, so packages are installed in the **setup step**: it runs once per
machine with network access, and the result is cached and reused until the manifest or lockfile changes.
`mesh run` detects what to install from the project and says so:

| Project file | Installed with | The job then finds it |
|---|---|---|
| `requirements = "requirements.txt"` (mesh.toml or `--requirements`) | `pip install -r` into a venv | on `PATH` |
| `package.json` with dependencies | `npm ci` (`npm install` without a lockfile) | `node_modules` and `.bin` |
| `go.mod` with `require`s (skipped if you vendor) | `go mod download` | `GOMODCACHE`, with `GOPROXY=off` |
| `Cargo.toml` with dependencies | `cargo vendor` | Cargo uses the vendored crates offline |

Set `install = ["node"]` (or `[]`) in `mesh.toml` to choose, or pass `--no-install`. Commit your lockfile
(`package-lock.json`, `go.sum`, `Cargo.lock`) for reproducible installs; Go needs a complete `go.sum`.
Only the project's root `package.json` is installed (npm workspaces work through it; yarn and pnpm
lockfiles are not used). Packages that compile native code (node-gyp, `cc` crates) need the C toolchain:
add `c` (and `python` for node-gyp) to `languages`. Any other tool can still run in a `setup` command.
Because the setup step has network access, **workers only run it if their owner sets
`MESH_ALLOW_SETUP=true`**; otherwise the job waits and says why.

## Reliability

- A machine runs as many jobs at once as fit in the cores and RAM its owner shares. When a job
  finishes, the next one starts immediately.
- Running jobs hold a 30-second lease that heartbeats renew. If a laptop sleeps, drops off the network or
  crashes, its jobs go back to the queue, with the latest checkpoint, and fail after 3 lost attempts.
  Preemption by the owner doesn't count as an attempt.
- A restarted agent reports which jobs it runs, so lost ones are requeued at once. It also kills
  leftover job containers.
- Each job has a time limit, a disk limit (`MESH_MAX_JOB_DISK_GB`) and a log limit.

## Repository layout

```
coordinator/app/   FastAPI coordinator: approval, scheduling, bundles, outputs, checkpoints, logs, audit
agent/mesh_agent/  worker agent: policy (idle/AC/hours), runtime (Docker/Podman), executor (setup/run)
cli/mesh_cli/      mesh CLI, terminal dashboard (Textual), Python SDK, setup wizard
agent/mesh_agent/languages.py   base and language images (generated Dockerfiles)
examples/          hello, sweep (mesh map), sdk_pi.py (SDK), tiny-llm (training with checkpoints)
scripts/           one-command setup/start for macOS, Linux, Windows
docs/              setup, usage, architecture, flows, security, configuration, troubleshooting
```

## Development

```sh
uv sync --extra dev
uv run pytest            # 100+ tests; the executor is tested end to end with a fake container engine
uv run ruff check .
```

## Security model and limits

Only the admin token can submit jobs. Friends lend compute but can't run code on each other's machines.
The join token can only request enrollment. Every machine has its own revocable secret, stored hashed.
Workers can only fetch the files of jobs currently assigned to them. Jobs never have network access; only
the optional, owner-approved setup step does. Containers reduce risk but are not a perfect boundary, so
run code you trust. See [docs/SECURITY.md](docs/SECURITY.md) for the security model, and
[docs/REMOTE_ACCESS_PLAN.md](docs/REMOTE_ACCESS_PLAN.md) for the threat analysis and next steps: friend-submitted jobs with approval, signed jobs, and gVisor.

## License

[MIT](LICENSE). MeshCompute is an early pilot and changes quickly; it comes with no warranty.
