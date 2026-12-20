# MeshCompute

Borrow your friends' idle laptops for real work: scripts, parameter sweeps, and CPU training runs.
They lend compute only while they're away from the keyboard, and get their machine back the moment
they return. Interrupted jobs checkpoint and resume on the next free machine.

- **Private:** everything runs over Tailscale. The coordinator is never on the public internet.
- **Consent first:** you approve each machine by its pairing code. Each owner sets how many cores and
  how much RAM they share, when they share, and what jobs may do.
- **Contained:** jobs run in Docker *or* Podman (whichever the friend has) with no network,
  a read-only root, no capabilities, a non-root user, and resource and time limits.

**Setup:** follow **[docs/TAILSCALE_SETUP.md](docs/TAILSCALE_SETUP.md)**. In short:

```sh
# you (admin)                                   # each friend
./scripts/setup-coordinator.sh                  ./scripts/setup-worker.sh
./scripts/start-coordinator.sh                  ./scripts/start-worker.sh   # prints a pairing code
uv run mesh dashboard   # approve them here
```

## Sending work

Install the CLI once so `mesh` works in any folder: `uv tool install --editable ./cli`. Or use
`uv run mesh …` inside the repo.

### Run a script or a project: `mesh run`

```sh
mesh run hello.py                                  # one file
mesh run . -- python train.py --epochs 3           # a folder, with an explicit command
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
shows why it waits. Jobs have no network at run time, so dependencies must be vendored in the project,
or installed by the setup step (Python `requirements`, or a `setup` command). Owners can also allow other
images with `MESH_ALLOWED_IMAGES`, and jobs pick one with `image = "..."` instead of `languages`.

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
docs/              TAILSCALE_SETUP.md (setup), REMOTE_ACCESS_PLAN.md (security plan)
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
run code you trust. See [docs/REMOTE_ACCESS_PLAN.md](docs/REMOTE_ACCESS_PLAN.md) for the threat model
and next steps: friend-submitted jobs with approval, signed jobs, and gVisor.
