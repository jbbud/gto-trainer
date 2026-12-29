"""Build the 169x169 preflop equity table (seeded Monte Carlo) for the preflop subgame solver.

Run from backend/:  uv run python scripts/build_preflop_equity.py [samples]
Writes src/gto/preflop_solver/data/preflop_equity.npz. Default 4000 samples per class pair
(standard error about 0.8 points); takes a few minutes on 8 cores.
"""

from __future__ import annotations

import sys
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np

from gto.preflop_solver.equity import CLASSES, N, compatibility, equity_row

SEED = 20261229


def main() -> None:
    samples = int(sys.argv[1]) if len(sys.argv) > 1 else 4000
    t = time.time()
    e = np.zeros((N, N))
    with ProcessPoolExecutor() as pool:
        for i, row in enumerate(pool.map(equity_row, [(i, samples, SEED) for i in range(N)])):
            for k, val in enumerate(row):
                j = i + k
                e[i, j] = val
                e[j, i] = 1 - val if i != j else 0.5
    w = compatibility()
    out = Path(__file__).resolve().parents[1] / "src/gto/preflop_solver/data/preflop_equity.npz"
    np.savez_compressed(out, E=e, W=w, classes=np.array(CLASSES), samples=samples, seed=SEED)
    print(f"wrote {out} in {time.time() - t:.0f}s")


if __name__ == "__main__":
    main()
