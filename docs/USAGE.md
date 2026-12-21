# Using MeshCompute

This guide is for the admin, the person who sends jobs. It assumes the setup in [SETUP.md](SETUP.md) is
done and at least one friend's machine is approved.

Run `mesh` as `uv run mesh …` inside the repository. To use it from any folder, add an alias to your
shell profile (`~/.zshrc` or `~/.bashrc`):

```sh
alias mesh='uv run --project /path/to/MeshCompute mesh'
```

The examples below write plain `mesh`.

- [Run a script or project: `mesh run`](#run-a-script-or-project-mesh-run)
- [Languages](#languages)
- [Dependencies](#dependencies)
- [Fan out over many inputs: `mesh map`](#fan-out-over-many-inputs-mesh-map)
- [From Python: the SDK](#from-python-the-sdk)
- [Watch everything: `mesh dashboard`](#watch-everything-mesh-dashboard)
- [Writing a good job](#writing-a-good-job)
- [Command reference](#command-reference)

## Run a script or project: `mesh run`

```sh
mesh run hello.py                               # one file
mesh run bench.js                               # also .ts .go .java .c .cpp .rs .sh
mesh run . -- python train.py --epochs 3        # a folder, with a command after --
mesh run ./engine -- cargo run --release        # any language
mesh run examples/tiny-llm                      # a folder whose mesh.toml says what to run
mesh run train.py --cpus 4 --memory 6GiB --timeout 8h --requirements requirements.txt
```

What happens:

1. The folder (or file) is bundled and uploaded. Uploads are content-addressed, so an unchanged project
   isn't sent twice. `.git`, virtualenvs, `__pycache__`, `node_modules` and **secrets such as `.env`,
   `*.pem` and `*.key`** are always left out. Add your own patterns to `.meshignore` or to `exclude` in
   `mesh.toml`.
2. The CLI prints the languages and dependencies it detected, then submits the job.
3. A free machine takes it, the log streams to your terminal, and when the job ends everything it wrote
   to `$MESH_OUTPUT_DIR` is downloaded to `mesh-results/<name>-<id>/`.

If no machine can take the job yet, the CLI says why, for each machine:

```
waiting: maya-mbp: shares 4 cores, job needs 6; sam-thinkpad: owner active 40s ago
```

Ctrl+C stops *watching*; the job keeps running. Watch again with `mesh logs -f <id>`, and stop the job
with `mesh cancel <id>`. Use `--detach` (`-d`) to submit and return immediately.

| Option | Default | Meaning |
|---|---|---|
| `--cpus` | 1 | Cores the job needs |
| `--memory` | `1GiB` | RAM the job needs, e.g. `512MiB`, `6GiB` |
| `--timeout` | `1h` | Time limit, e.g. `90m`, `8h`, `2d` |
| `--requirements` | none | A `requirements.txt` to pip-install in the cached setup step |
| `--setup` | none | A command for the setup step (network on), e.g. `'python download.py'` |
| `--lang`, `-l` | detected | Languages, e.g. `node` or `python,c`, or `none` |
| `--no-install` | | Don't install `package.json` / `go.mod` / `Cargo.toml` dependencies |
| `--image` | | A custom image the worker's owner allowed (instead of `--lang`) |
| `--env`, `-e` | | `KEY=VALUE` for the job (repeatable) |
| `--name` | folder or file name | Job name |
| `--detach`, `-d` | | Don't wait |
| `--results` | `mesh-results` | Where outputs are downloaded |

All of these can live in `mesh.toml` instead; see [CONFIGURATION.md](CONFIGURATION.md#per-job-meshtoml).

## Languages

Workers start with a small base image (CLI tools only) and build a language image the first time a job
needs it.

| Language | Name | Toolchain |
|---|---|---|
| Python | `python` | Python 3.12, pip, venv |
| JavaScript / TypeScript | `node` | Node.js LTS, npm, npx (runs `.ts` directly) |
| Go | `go` | latest Go |
| Rust | `rust` | stable Rust and Cargo (plus the C toolchain to link) |
| Java | `java` | OpenJDK 21 |
| C / C++ | `c` | gcc, g++, make, pkg-config |

Every image also has bash, git, curl, wget, jq, sqlite3, zip and unzip. The CLI works out the languages:

- from the command: `node app.js` → node, `cargo run` → rust, `javac` / `java` → java,
  `gcc`, `g++` or `make` → c;
- for `sh -c "…"`, `bash script.sh` and `make`, from the tools the command line, script or Makefile calls;
- for a program in your project (`./simulate`), from the source files;
- from dependency files, and from `requirements` (python).

It prints what it chose, e.g. `languages: Go (detected; change with --lang or languages in mesh.toml)`.
Detection is a best guess: a script that merely mentions `python3` will include Python. Choose yourself
with `--lang` or `languages = [...]`; `--lang none` gives the bare base image.

The first job needing a language on a machine builds its image there, which takes from under a minute
to a few minutes, and the build output appears in that job's log. Each machine's owner chooses what
their machine builds (`MESH_LANGUAGES`), and jobs only go to machines that offer their languages.

## Dependencies

Jobs have no network while they run. Packages are installed in the **setup step**: once per machine,
with network access, then cached until a manifest or lockfile changes.

| Your project has | Installed with | The job then finds it |
|---|---|---|
| `requirements = "requirements.txt"` | `pip install -r` into a venv | `python` and `pip` from the venv |
| `package.json` with dependencies | `npm ci` (`npm install` without a lockfile) | `node_modules` and `.bin` |
| `go.mod` with `require`s (not vendored) | `go mod download` | Go's module cache, with downloads off |
| `Cargo.toml` with dependencies | `cargo vendor` | Cargo uses the vendored crates offline |

Requirements files are named explicitly (`--requirements` or `requirements = ...`). The other three are
detected, and the CLI prints `dependencies: npm packages (detected; skip with --no-install)`.

- **Commit your lockfile** (`package-lock.json`, `go.sum`, `Cargo.lock`) for repeatable installs. Go
  needs a complete `go.sum`.
- Only the project's root `package.json` is installed, with npm (workspaces work through it; yarn and
  pnpm lockfiles are not used).
- Packages that compile native code (node-gyp modules, crates using `cc`) need the C toolchain: add `c`
  to `languages` (and `python` for node-gyp).
- Anything else, such as downloading a dataset or a model, goes in a `setup` command. It can write to
  `$MESH_CACHE_DIR`, which the job reads later.
- **Workers run the setup step only if their owner allows it** (`MESH_ALLOW_SETUP=true`). Otherwise the
  job waits with `doesn't allow setup steps`.

## Fan out over many inputs: `mesh map`

```sh
mesh map sweep.py --inputs params.jsonl --cpus 1 --memory 512MiB
mesh map ./tuner --inputs grid.jsonl --cpus 2 -- cargo run --release
```

- One job per input: a `.jsonl` file (one JSON value per line), a `.json` list, or a text file (one
  string per line).
- Jobs are packed onto every free machine, as many at once as each owner's shared cores allow.
- Each job reads its input from the JSON file at `$MESH_INPUT`, and may write
  `$MESH_OUTPUT_DIR/result.json`.
- Results land in `mesh-results/<name>-<id>/results.jsonl`, in input order, with each job's status.

```python
# sweep.py
import json, os
params = json.load(open(os.environ["MESH_INPUT"]))
score = train_and_score(**params)
with open(os.path.join(os.environ["MESH_OUTPUT_DIR"], "result.json"), "w") as f:
    json.dump({"params": params, "score": score}, f)
```

## From Python: the SDK

```python
from mesh_cli import Mesh

def evaluate(params):                   # a top-level function; arguments and results are JSON
    return {"lr": params["lr"], "score": train_and_score(params)}

if __name__ == "__main__":              # required: workers import this file
    mesh = Mesh()
    results = mesh.map(evaluate, [{"lr": 0.1}, {"lr": 0.01}], cpus=2, memory="2GiB",
                       requirements="requirements.txt")

    job = mesh.run("train.py", project=".", cpus=4, memory="6GiB", timeout="8h")
    job.wait(stream_logs=True)
    job.download("results/")
```

`map` ships the function's file and its folder, calls the function once per item on the workers, and
returns the results in order. Pass `return_exceptions=True` to get failures as values instead of an
exception. Results travel as JSON, never as pickles, so a misbehaving worker can't run code on your
machine. To use the SDK from another project: `uv add --editable /path/to/MeshCompute/cli`.

## Watch everything: `mesh dashboard`

```sh
uv run mesh dashboard
```

| Key | Action |
|---|---|
| `1` / `2` / `3` | Machines / Jobs / Security log tab |
| ↑ ↓ | Select a row (on the Jobs tab, the selected job's log streams beside the list) |
| `a` | Approve the selected pending machine (type the pairing code its owner reads to you) |
| `x` | Revoke the selected machine |
| `c` | Cancel the selected job |
| `d` | Download the selected job's outputs |
| `r` | Refresh now (it refreshes every 3 seconds anyway) |
| `q` | Quit |

Queued jobs show why they're waiting, in yellow.

## Writing a good job

A job is a command that starts, computes, and exits. Exit code 0 means success.

- **Write results to `$MESH_OUTPUT_DIR`.** Only that folder comes back. Your project folder is a
  writable copy that is thrown away.
- **Use the cores you were given.** `$MESH_CPUS` holds the count, and `OMP_NUM_THREADS` and
  `MKL_NUM_THREADS` are set to match. For Python multiprocessing, use `int(os.environ["MESH_CPUS"])`
  workers.
- **Checkpoint anything longer than a few minutes.** When the owner comes back, the job receives
  SIGTERM and has 30 seconds to save state into `$MESH_CHECKPOINT_DIR`. On the next machine, the folder
  is restored before the job starts: check for a checkpoint and continue from it. The agent also uploads
  changed checkpoints every 10 minutes. Write checkpoints atomically (write a temp file, then rename).
- **Don't expect the network.** Downloads belong in the setup step (`requirements`, dependency files or
  `setup`), and their results in `$MESH_CACHE_DIR`.
- **Treat checkpoints and inputs as untrusted** if you didn't write them. In PyTorch, load with
  `torch.load(path, weights_only=True)`.
- **Write temporary files to `$HOME` or `$TMPDIR`**, not `/tmp`: `/tmp` is small and can't run programs.
- **Keep the log reasonable.** Each job's log is capped (50 MB on the coordinator).

A minimal checkpointing loop:

```python
import json, os, signal, sys

ckpt = os.path.join(os.environ["MESH_CHECKPOINT_DIR"], "state.json")
state = json.load(open(ckpt)) if os.path.exists(ckpt) else {"step": 0}

def save(*_):
    tmp = ckpt + ".tmp"
    json.dump(state, open(tmp, "w"))
    os.replace(tmp, ckpt)

signal.signal(signal.SIGTERM, lambda *a: (save(), sys.exit(0)))
while state["step"] < 10_000:
    do_one_step(state)
    state["step"] += 1
    if state["step"] % 100 == 0:
        save()
```

[`examples/ten-minute`](../examples/ten-minute) and [`examples/tiny-llm`](../examples/tiny-llm) are
complete examples.

## Command reference

| Command | What it does |
|---|---|
| `mesh run <file or folder> [-- command]` | Run a job, stream its log, download its outputs |
| `mesh map <file or folder> --inputs <file> [-- command]` | One job per input; collect `results.jsonl` |
| `mesh jobs` | Recent jobs, with waiting reasons for queued ones |
| `mesh job <id>` | One job in detail (an 8-character prefix is enough) |
| `mesh logs [-f] <id>` | Print or follow a job's log |
| `mesh download <id> [--checkpoint]` | Download a job's outputs, or its latest checkpoint |
| `mesh cancel <id>` | Cancel a queued or running job |
| `mesh status` | Machines: approval, availability, capacity |
| `mesh approve <machine> --pairing-code <code>` | Approve a pending machine |
| `mesh revoke <machine>` | Reject a pending machine, or cut off an approved one immediately |
| `mesh remove <machine>` | Forget a machine entirely |
| `mesh audit` | Security log: enrollments, approvals, submissions, failed logins |
| `mesh dashboard` | The live terminal dashboard |
| `mesh doctor` | Check this machine's setup |
| `mesh setup coordinator` / `mesh setup worker` | The setup wizards (the `setup-*` scripts run these) |

On a worker:

| Command | What it does |
|---|---|
| `mesh-agent run` | Enroll (first time) and lend compute (`start-worker` runs this) |
| `mesh-agent stop [--force]` | Shut the worker down cleanly (`stop-worker` runs this) |
| `mesh-agent pause` / `resume` | Stop or resume sharing without stopping the worker |
| `mesh-agent status` | What the agent sees: runtime, images, languages, idle time, policy |
| `mesh-agent dockerfile [languages…]` | Print the Dockerfile this worker would build |
