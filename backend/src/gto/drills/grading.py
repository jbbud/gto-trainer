"""Grading and adaptive difficulty. Pure functions; persistence lives in the API layer.

Modes (DESIGN.md section 9):
* ``timed``      -- near-exact answer (``Question.exact_tol``) within ``target_ms``.
* ``untimed``    -- near-exact answer, no clock (time is still logged).
* ``estimation`` -- within a tolerance: ``tolerance_pct`` percentage points for percent
  answers, ``tolerance_pct``% of the answer for counts/ratios, ``tolerance_pct``% of the pot
  for bb answers. Never stricter than the exact tolerance.

Adaptive difficulty, per (drill type, mode): look at the unbroken run of most recent
attempts at the current difficulty (up to 8). Promote after >= 5 of them with >= 80%
correct and a median time at or under the speed target; demote after >= 4 with < 50%
correct.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from statistics import median
from typing import Literal

from gto.drills.base import MAX_DIFFICULTY, MIN_DIFFICULTY, Question

Mode = Literal["timed", "estimation", "untimed"]
MODES: tuple[Mode, ...] = ("timed", "estimation", "untimed")
DEFAULT_TOLERANCE_PCT = 5.0

WINDOW = 8
PROMOTE_MIN, PROMOTE_ACC = 5, 0.8
DEMOTE_MIN, DEMOTE_ACC = 4, 0.5


@dataclass(frozen=True)
class Grade:
    correct: bool
    error: float | None
    allowed_error: float
    timed_out: bool


def allowed_error(q: Question, mode: Mode, tolerance_pct: float = DEFAULT_TOLERANCE_PCT) -> float:
    if mode == "estimation":
        return max(q.exact_tol, tolerance_pct / 100 * abs(q.est_basis))
    return q.exact_tol


def grade(
    q: Question,
    mode: Mode,
    answer: float | None,
    time_ms: int,
    tolerance_pct: float = DEFAULT_TOLERANCE_PCT,
) -> Grade:
    allowed = allowed_error(q, mode, tolerance_pct)
    timed_out = mode == "timed" and time_ms > q.target_ms
    if answer is None:
        return Grade(False, None, allowed, timed_out)
    err = answer - q.answer
    ok = abs(err) <= allowed + 1e-9 and not timed_out
    return Grade(ok, err, allowed, timed_out)


@dataclass(frozen=True)
class AttemptSummary:
    difficulty: int
    correct: bool
    time_ms: int
    target_ms: int


def next_difficulty(recent: Sequence[AttemptSummary]) -> int:
    """Difficulty for the next question given attempts, oldest first."""
    if not recent:
        return MIN_DIFFICULTY
    d = recent[-1].difficulty
    # Only the unbroken run of most recent attempts at the current level counts, so a
    # level change always starts a fresh window.
    run: list[AttemptSummary] = []
    for a in reversed(recent):
        if a.difficulty != d:
            break
        run.append(a)
    window = run[:WINDOW]
    n = len(window)
    acc = sum(a.correct for a in window) / n
    if n >= PROMOTE_MIN and acc >= PROMOTE_ACC:
        fast = median(a.time_ms for a in window) <= median(a.target_ms for a in window)
        if fast:
            return min(MAX_DIFFICULTY, d + 1)
    if n >= DEMOTE_MIN and acc < DEMOTE_ACC:
        return max(MIN_DIFFICULTY, d - 1)
    return d
