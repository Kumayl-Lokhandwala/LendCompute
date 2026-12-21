# Use cases

MeshCompute fits **CPU-heavy work that finishes in minutes to hours** and can be split into independent
pieces, or can checkpoint and resume. Each section below is a pattern you can copy. Commands are shown as
`mesh …`; inside the repo use `uv run mesh …`.

## Is it a good fit?

| Good fit | Poor fit |
|---|---|
| Hyperparameter sweeps, grid searches, cross-validation folds | Anything that needs a GPU (there is no GPU support) |
| Training small models on CPU (char-level GPTs, classic ML, small fine-tunes) | Training one large model across several laptops (syncing gradients over Wi-Fi costs more than it saves) |
| Monte Carlo, agent-based models, solvers, rendering frames | Jobs that need the internet while running |
| Processing a pile of files in parallel | Long-running services: web servers, bots, databases |
| Builds and test suites in Go, Rust, C/C++, Java or Node | Work on sensitive data you can't share with your friends' machines |
| Anything your friends' idle CPUs could finish while they're asleep | Jobs longer than the owners accept (`MESH_MAX_JOB_HOURS`, 12 hours by default) |

One job runs on one machine. Parallelism comes from many jobs at once (`mesh map`), and from each job
using all the cores it was given (`$MESH_CPUS`).

## 1. Hyperparameter sweeps

Try fifty configurations at once instead of one after another.

```sh
# grid.jsonl, one configuration per line:
# {"lr": 0.1, "depth": 4}
# {"lr": 0.01, "depth": 6}
mesh map train_eval.py --inputs grid.jsonl --cpus 2 --memory 1GiB --requirements requirements.txt
```

Each job reads its configuration from `$MESH_INPUT` and writes `$MESH_OUTPUT_DIR/result.json`. You get
`mesh-results/train_eval-<id>/results.jsonl` in input order, ready for pandas. From Python:

```python
from mesh_cli import Mesh

def evaluate(cfg):
    return {"cfg": cfg, "score": train_and_score(**cfg)}

if __name__ == "__main__":
    configs = [{"lr": lr, "depth": d} for lr in (0.1, 0.03, 0.01) for d in (4, 6, 8)]
    results = Mesh().map(evaluate, configs, cpus=2, memory="1GiB", requirements="requirements.txt")
    print(max(results, key=lambda r: r["score"]))
```

The sweep doesn't have to be Python: `mesh map ./tuner --inputs grid.jsonl -- cargo run --release`.

## 2. Training a small model on CPU

[`examples/tiny-llm`](../examples/tiny-llm) trains a small character-level GPT with PyTorch and shows the
pattern for long jobs:

```toml
# examples/tiny-llm/mesh.toml
name = "tiny-llm"
command = ["python", "train.py", "--steps", "2000"]
cpus = 6
memory = "2GiB"
timeout = "2h"
requirements = "requirements.txt"   # CPU-only PyTorch, installed once per machine, then cached
setup = ["python", "prepare.py"]    # downloads the training text into $MESH_CACHE_DIR
```

1. The setup step installs PyTorch and fetches the data, once per machine (owner must allow setup).
2. Training runs offline with `$MESH_CPUS` threads.
3. It checkpoints to `$MESH_CHECKPOINT_DIR` every N steps and on SIGTERM. When a friend opens their
   laptop, the run moves to another machine and continues from the last checkpoint.
4. The model, samples and metrics in `$MESH_OUTPUT_DIR` come back to you.

Realistic on CPU: nano-GPT-scale models, classic ML (scikit-learn, XGBoost), fine-tuning small models,
LoRA on small checkpoints. Load checkpoints with `torch.load(..., weights_only=True)`.

## 3. Simulations

CPU-bound and embarrassingly parallel: the sweet spot.

```sh
mesh run examples/ten-minute                 # Python: Monte Carlo estimate of pi on 6 cores for 10 minutes
mesh run ./nbody -- make run                 # C++: compiled on the worker, then run
mesh map ./abm --inputs seeds.txt -- go run . # Go: one agent-based model run per random seed
```

A real run of the ten-minute example drew 7,027,200,000 samples on 6 borrowed cores and estimated
pi as 3.14159436. Use fixed-time loops (run for N minutes) or fixed work (N iterations) with a
checkpoint, so an interrupted run resumes instead of restarting.

## 4. Batch processing files

Give every job one file or shard.

```sh
# files.txt: one file name per line (the files are in the project folder)
mesh map ./thumbnails --inputs files.txt --cpus 1 -- node resize.js
```

```js
// resize.js
const fs = require("fs");
const name = JSON.parse(fs.readFileSync(process.env.MESH_INPUT, "utf8"));
// … process `name`, then write the result:
fs.writeFileSync(`${process.env.MESH_OUTPUT_DIR}/${name}.out`, result);
```

The project is uploaded once (up to 512 MB, deduplicated) and shared by all jobs. For larger datasets,
download them in a `setup` command into `$MESH_CACHE_DIR`, once per machine.

## 5. Builds and test suites

Run long builds or test matrices on someone else's cores.

```sh
mesh run ./service -- go test ./...
mesh run ./engine --cpus 8 --timeout 2h -- cargo test --release
mesh run ./app -- sh -c "npm test"
mesh run ./lib -- sh -c 'make -j"$MESH_CPUS" && make check'   # single quotes: expand on the worker
```

Dependencies in `go.mod`, `Cargo.toml` and `package.json` are installed in the setup step and cached per
machine, so the second run starts straight away.

## 6. Anything else that runs on Linux

A job is any command. The base image has bash, git, curl, jq, sqlite3 and zip, and the language images
add Python, Node.js, Go, Rust, Java and C/C++. Single files run directly:

```sh
mesh run solve.c        # compiled with gcc -O2, then run
mesh run Main.java      # java Main.java
mesh run script.ts      # node runs TypeScript directly
```

For other toolchains, the machine's owner can allow a specific image with `MESH_ALLOWED_IMAGES`, and the
job selects it with `--image`.

## Patterns that make jobs work well

| Pattern | Why |
|---|---|
| Split work into many small jobs (`mesh map`) | Spreads across every machine, and an interruption only costs one piece |
| Checkpoint every few minutes and on SIGTERM | Friends take their laptops back; long jobs still finish |
| Ask for what you need (`--cpus`, `--memory`) | Jobs only go to machines that share that much, and several fit on one machine |
| Keep heavy installs in `requirements`, dependency files or `setup` | Installed once per machine and cached, not on every run |
| Write only results to `$MESH_OUTPUT_DIR` | Outputs are capped (2 GB per job) and downloaded to you |
| Set realistic `--timeout`s | Machines refuse jobs longer than their owner accepts |
