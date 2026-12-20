"""Estimate pi by Monte Carlo on every granted core for a fixed amount of time.

Shows how a MeshCompute job uses $MESH_CPUS, reports progress, checkpoints so it can resume on another
machine if the owner comes back, and returns a result. Uses only the Python standard library.
"""

import argparse
import json
import math
import multiprocessing as mp
import os
import random
import signal
import time
from pathlib import Path

CHUNK = 200_000  # samples per task; about 0.1 s of work


def sample(seed: int) -> int:
    rng = random.Random(seed)
    return sum(1 for _ in range(CHUNK) if rng.random() ** 2 + rng.random() ** 2 <= 1.0)


def ignore_sigterm() -> None:
    # Workers ignore SIGTERM so only the main process decides when to stop and save.
    signal.signal(signal.SIGTERM, signal.SIG_IGN)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--minutes", type=float, default=10)
    args = parser.parse_args()

    cpus = int(os.environ.get("MESH_CPUS", os.cpu_count() or 1))
    output = Path(os.environ.get("MESH_OUTPUT_DIR", "output"))
    checkpoint = Path(os.environ.get("MESH_CHECKPOINT_DIR", "checkpoint")) / "state.json"
    output.mkdir(parents=True, exist_ok=True)
    checkpoint.parent.mkdir(parents=True, exist_ok=True)

    state = {"elapsed": 0.0, "inside": 0, "total": 0, "next_seed": 0, "machines": []}
    if checkpoint.exists():
        state = json.loads(checkpoint.read_text())
        print(f"resumed from checkpoint: {state['elapsed'] / 60:.1f} min already done", flush=True)
    state["machines"].append(os.uname().nodename)

    stop = {"requested": False}
    signal.signal(signal.SIGTERM, lambda *_: stop.update(requested=True))

    def save() -> None:
        tmp = checkpoint.with_suffix(".tmp")
        tmp.write_text(json.dumps(state))
        tmp.replace(checkpoint)  # atomic: a half-written checkpoint never replaces a good one

    budget = args.minutes * 60
    print(f"estimating pi on {cpus} cores for {args.minutes:g} minutes", flush=True)
    started, last_report, last_save = time.monotonic(), 0.0, 0.0
    base, base_total = state["elapsed"], state["total"]
    with mp.Pool(cpus, initializer=ignore_sigterm) as pool:
        while not stop["requested"]:
            seeds = range(state["next_seed"], state["next_seed"] + cpus * 4)
            state["inside"] += sum(pool.map(sample, seeds))
            state["total"] += len(seeds) * CHUNK
            state["next_seed"] = seeds.stop
            state["elapsed"] = base + time.monotonic() - started
            if state["elapsed"] - last_report >= 30 or state["elapsed"] >= budget:
                last_report = state["elapsed"]
                estimate = 4 * state["inside"] / state["total"]
                rate = (state["total"] - base_total) / max(time.monotonic() - started, 1e-9) / 1e6
                print(f"{state['elapsed'] / 60:5.1f}/{args.minutes:g} min  pi ≈ {estimate:.7f}  "
                      f"error {abs(estimate - math.pi):.1e}  ({rate:.1f}M samples/s)", flush=True)
            if state["elapsed"] - last_save >= 60:
                last_save = state["elapsed"]
                save()
            if state["elapsed"] >= budget:
                break

    save()
    if stop["requested"]:
        print(f"stopping at {state['elapsed'] / 60:.1f} min: checkpoint saved, will resume elsewhere", flush=True)
        return
    estimate = 4 * state["inside"] / state["total"]
    result = {"pi": estimate, "error": abs(estimate - math.pi), "samples": state["total"], "cores": cpus,
              "minutes": round(state["elapsed"] / 60, 2), "machines": state["machines"]}
    (output / "result.json").write_text(json.dumps(result, indent=2))
    print(f"done: pi ≈ {estimate:.8f} from {state['total']:,} samples", flush=True)


if __name__ == "__main__":
    main()
