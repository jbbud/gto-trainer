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
    when_used: str
    """Shown before answering: which real decision this number feeds."""


DRILLS: dict[str, DrillSpec] = {
    s.type: s
    for s in (
        DrillSpec(
            "pot_odds",
            "Pot odds",
            "Equity needed to call a bet or raise.",
            math_drills.pot_odds,
            when_used=(
                "Every time you face a bet. Pot odds are the minimum equity a call needs; compare"
                " them with your equity against villain's betting range."
            ),
        ),
        DrillSpec(
            "mdf",
            "MDF / alpha",
            "Minimum defense frequency and bluff break-even.",
            math_drills.mdf,
            when_used=(
                "MDF when you are defending against a bet (how much of your range must continue);"
                " alpha when you are thinking of bluffing (how often it must work)."
            ),
        ),
        DrillSpec(
            "outs_equity",
            "Outs to equity",
            "Exact hit chance vs the rule of 2 and 4.",
            card_drills.outs_equity,
            when_used=(
                "When you hold a draw and face a bet: turn outs into a hit chance and compare it "
                "with pot odds, with one card or two to come."
            ),
        ),
        DrillSpec(
            "hand_equity",
            "Hand vs hand",
            "All-in equity of two exposed hands.",
            card_drills.hand_equity,
            when_used=(
                "All-in decisions, and calibrating your feel for who is ahead and by how much in "
                "common matchups."
            ),
        ),
        DrillSpec(
            "combos",
            "Combo counting",
            "Live combos of hand classes given blockers.",
            card_drills.combos,
            when_used=(
                "Reading ranges: weighing how many value hands vs bluffs villain can have, and "
                "how your cards (blockers) change that."
            ),
        ),
        DrillSpec(
            "ev",
            "EV of bet / call",
            "Expected value of calling or of a pure bluff.",
            math_drills.ev,
            when_used=(
                "Judging how big a decision is: how many bb a call or bluff wins or loses, which "
                "is how this trainer grades you."
            ),
        ),
        DrillSpec(
            "bluff_ratio",
            "Bluff : value",
            "Indifference bluff share for a bet size.",
            math_drills.bluff_ratio,
            when_used=(
                "Building river betting ranges (how many bluffs a size supports) and judging "
                "whether villain is bluffing enough to call."
            ),
        ),
        DrillSpec(
            "spr",
            "SPR",
            "Stack-to-pot ratio on the flop after a preflop line.",
            math_drills.spr,
            when_used=(
                "Planning a hand before the flop: the stack-to-pot ratio decides which hands can "
                "comfortably get all-in."
            ),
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
