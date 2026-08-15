from __future__ import annotations

import json
import random
from pathlib import Path

EVALS_DIR = Path(__file__).resolve().parent
CACHE_DIR = EVALS_DIR / "cache"
FIXTURES_DIR = EVALS_DIR / "fixtures"
GOLD_PATCHES_PATH = FIXTURES_DIR / "gold_patches.jsonl"

SEED = 42
N_TASKS = 20


def load_gold_patches(refresh: bool = False) -> list[dict]:
    """Return the 20 fixed SWE-bench Lite tasks used for evaluation.

    Reads from the committed fixtures/gold_patches.jsonl by default, so the
    eval is reproducible offline. Pass refresh=True to re-select from
    HuggingFace and overwrite the fixture (requires the `eval` extra and
    network access).
    """
    if not refresh and GOLD_PATCHES_PATH.exists():
        tasks = []
        with GOLD_PATCHES_PATH.open() as f:
            for line in f:
                line = line.strip()
                if line:
                    tasks.append(json.loads(line))
        return tasks

    return _fetch_and_persist()


def _fetch_and_persist() -> list[dict]:
    import datasets

    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    FIXTURES_DIR.mkdir(parents=True, exist_ok=True)

    ds = datasets.load_dataset(
        "princeton-nlp/SWE-bench_Lite", split="test", cache_dir=str(CACHE_DIR)
    )

    rng = random.Random(SEED)
    indices = rng.sample(range(len(ds)), N_TASKS)

    tasks = []
    for i in indices:
        row = ds[i]
        tasks.append(
            {
                "instance_id": row["instance_id"],
                "repo": row["repo"],
                "base_commit": row["base_commit"],
                "gold_patch": row["patch"],
            }
        )

    with GOLD_PATCHES_PATH.open("w") as f:
        for task in tasks:
            f.write(json.dumps(task) + "\n")

    return tasks


if __name__ == "__main__":
    tasks = load_gold_patches(refresh=True)
    print(f"Wrote {len(tasks)} tasks to {GOLD_PATCHES_PATH}")
