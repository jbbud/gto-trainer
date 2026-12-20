"""Math drills (DESIGN.md section 9): seeded generators, grading, adaptive difficulty.

A question is a pure function of ``(type, difficulty, seed)`` and ``GENERATOR_VERSION``;
the API sends only that identity to the client and regenerates the question to grade it.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from gto.drills import card_drills, math_drills
from gto.drills.base import MAX_DIFFICULTY, MIN_DIFFICULTY, Question
from gto.rng import HashRng, check_seed, rng_for

GENERATOR_VERSION = 1

Generator = Callable[[HashRng, int, int], Question]


@dataclass(frozen=True)
class DrillSpec:
    type: str
    name: str
    description: str
    generate: Generator


DRILLS: dict[str, DrillSpec] = {
    s.type: s
    for s in (
        DrillSpec(
            "pot_odds", "Pot odds", "Equity needed to call a bet or raise.", math_drills.pot_odds
        ),
        DrillSpec(
            "mdf", "MDF / alpha", "Minimum defense frequency and bluff break-even.", math_drills.mdf
        ),
        DrillSpec(
            "outs_equity",
            "Outs to equity",
            "Exact hit chance vs the rule of 2 and 4.",
            card_drills.outs_equity,
        ),
        DrillSpec(
            "hand_equity",
            "Hand vs hand",
            "All-in equity of two exposed hands.",
            card_drills.hand_equity,
        ),
        DrillSpec(
            "combos",
            "Combo counting",
            "Live combos of hand classes given blockers.",
            card_drills.combos,
        ),
        DrillSpec(
            "ev",
            "EV of bet / call",
            "Expected value of calling or of a pure bluff.",
            math_drills.ev,
        ),
        DrillSpec(
            "bluff_ratio",
            "Bluff : value",
            "Indifference bluff share for a bet size.",
            math_drills.bluff_ratio,
        ),
        DrillSpec(
            "spr", "SPR", "Stack-to-pot ratio on the flop after a preflop line.", math_drills.spr
        ),
    )
}


def generate(drill_type: str, difficulty: int, seed: int) -> Question:
    if drill_type not in DRILLS:
        raise ValueError(f"unknown drill type {drill_type!r}")
    if not MIN_DIFFICULTY <= difficulty <= MAX_DIFFICULTY:
        raise ValueError(f"difficulty must be {MIN_DIFFICULTY}..{MAX_DIFFICULTY}")
    check_seed(seed)
    rng = rng_for(seed, "drill", GENERATOR_VERSION, drill_type, difficulty)
    return DRILLS[drill_type].generate(rng, difficulty, seed)
