"""Python SDK example: estimate pi with Monte Carlo samples spread over friends' machines.

    uv run python examples/sdk_pi.py
"""
import random

from lc_cli import LendCompute


def sample(seed: int) -> int:
    """Runs on a worker. Must be a top-level function; arguments and results travel as JSON."""
    rng = random.Random(seed)
    return sum(rng.random() ** 2 + rng.random() ** 2 <= 1 for _ in range(2_000_000))


if __name__ == "__main__":  # required: workers import this file to find `sample`
    seeds = list(range(8))
    hits = LendCompute().map(sample, seeds, cpus=1, memory="256MiB",
                      progress=lambda done, total: print(f"\r{done}/{total} done", end="", flush=True))
    print(f"\npi ≈ {4 * sum(hits) / (len(seeds) * 2_000_000):.5f}")
