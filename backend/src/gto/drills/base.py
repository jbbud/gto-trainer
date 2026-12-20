"""Drill question model and number helpers shared by generators."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from fractions import Fraction
from typing import Literal

from gto.rng import HashRng

Unit = Literal["pct", "bb", "combos", "ratio"]

MIN_DIFFICULTY, MAX_DIFFICULTY = 1, 5


@dataclass(frozen=True)
class Question:
    type: str
    difficulty: int
    seed: int
    prompt: str
    unit: Unit
    answer: float
    """Exact answer (percent answers are 0..100, not 0..1)."""
    decimals: int
    """How many decimals to show the answer with."""
    exact_tol: float
    """Allowed |error| in timed/untimed modes (absolute, in the answer's unit)."""
    est_basis: float
    """Estimation mode allows tolerance_pct% of this (100 for percents -> points)."""
    explanation: str
    target_ms: int
    """Speed target; enforced as a hard limit in timed mode."""
    facts: tuple[tuple[str, str], ...] = ()
    cards: dict[str, list[str]] = field(default_factory=dict)
    notice: str = ""
    """What in this specific spot should have jumped out (shown after answering)."""
    takeaway: str = ""
    """Which decision this number informs and how to use it (shown after answering)."""


def choice[T](rng: HashRng, seq: Sequence[T]) -> T:
    return seq[rng.randbelow(len(seq))]


def steps(rng: HashRng, lo: Fraction, hi: Fraction, step: Fraction) -> Fraction:
    """Uniform on the grid lo, lo+step, ..., <= hi."""
    n = int((hi - lo) / step)
    return lo + step * rng.randbelow(n + 1)


def fmt_num(x: Fraction | float, max_decimals: int = 2) -> str:
    s = f"{float(x):.{max_decimals}f}".rstrip("0").rstrip(".")
    return "0" if s == "-0" else s


def fmt_bb(x: Fraction | float) -> str:
    return f"{fmt_num(x)} bb"


def pct(x: Fraction | float) -> float:
    return float(x) * 100
