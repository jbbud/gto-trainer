"""Preflop class-vs-class equity and combo compatibility (169 x 169).

``W[i, j]``: number of combo pairs (one combo of class i, one of class j) that share no card.
``E[i, j]``: all-in equity of class i against class j (win + tie/2), averaged over those
compatible combo pairs, estimated by seeded Monte Carlo (so the table is reproducible).
Built once by ``scripts/build_preflop_equity.py`` into ``data/preflop_equity.npz``.
"""

from __future__ import annotations

from functools import cache
from importlib import resources
from io import BytesIO

import eval7
import numpy as np
from numpy.typing import NDArray

from gto.cards import RANKS, Card, card_str, make_card
from gto.charts import ALL_CLASSES
from gto.rng import rng_for

CLASSES: tuple[str, ...] = ALL_CLASSES
INDEX = {c: i for i, c in enumerate(CLASSES)}
N = len(CLASSES)
_E7 = tuple(eval7.Card(card_str(c)) for c in range(52))


def class_combos(cls: str) -> list[tuple[Card, Card]]:
    r1, r2 = RANKS.index(cls[0]), RANKS.index(cls[1])
    out = []
    for s1 in range(4):
        for s2 in range(4):
            a, b = make_card(r1, s1), make_card(r2, s2)
            if r1 == r2:
                if s1 < s2:
                    out.append((a, b))
            elif len(cls) == 3 and (cls[2] == "s") == (s1 == s2):
                out.append((a, b))
    return out


COMBOS: tuple[tuple[tuple[Card, Card], ...], ...] = tuple(tuple(class_combos(c)) for c in CLASSES)
COMBO_COUNT = np.array([len(c) for c in COMBOS], dtype=np.float64)


def compatibility() -> NDArray[np.float64]:
    w = np.zeros((N, N))
    for i in range(N):
        for j in range(N):
            w[i, j] = sum(
                1 for a in COMBOS[i] for b in COMBOS[j] if not ({a[0], a[1]} & {b[0], b[1]})
            )
    return w


def _pair_equity(i: int, j: int, samples: int, seed: int) -> float:
    pairs = [(a, b) for a in COMBOS[i] for b in COMBOS[j] if not ({a[0], a[1]} & {b[0], b[1]})]
    if not pairs:
        return 0.5
    rng = rng_for(seed, "preflop-equity", i, j)
    ev = eval7.evaluate
    score = 0
    for _ in range(samples):
        a, b = pairs[rng.randbelow(len(pairs))]
        dead = {a[0], a[1], b[0], b[1]}
        rest = [c for c in range(52) if c not in dead]
        for k in range(5):
            m = k + rng.randbelow(len(rest) - k)
            rest[k], rest[m] = rest[m], rest[k]
        board = [_E7[c] for c in rest[:5]]
        x = ev([_E7[a[0]], _E7[a[1]], *board])
        y = ev([_E7[b[0]], _E7[b[1]], *board])
        score += 2 if x > y else (1 if x == y else 0)
    return score / (2 * samples)


def equity_row(args: tuple[int, int, int]) -> list[float]:
    """Equities of class i against classes j >= i (for a process pool)."""
    i, samples, seed = args
    return [_pair_equity(i, j, samples, seed) for j in range(i, N)]


@cache
def load() -> tuple[NDArray[np.float64], NDArray[np.float64]]:
    """(E, W) from the shipped data file."""
    raw = resources.files("gto.preflop_solver.data").joinpath("preflop_equity.npz").read_bytes()
    d = np.load(BytesIO(raw))
    if tuple(str(c) for c in d["classes"]) != CLASSES:
        raise ValueError("equity table class order does not match")
    return d["E"], d["W"]
