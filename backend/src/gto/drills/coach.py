"""Shared coaching text: what to notice in a spot and how a number feeds a decision.

Generators combine these with spot-specific numbers into ``Question.notice`` and
``Question.takeaway``. Keep claims here to standard, well-established heuristics.
"""

from __future__ import annotations

from fractions import Fraction as F

_SIZES: tuple[tuple[F, str], ...] = (
    (F(1, 4), "a quarter-pot bet"),
    (F(1, 3), "a 1/3-pot bet"),
    (F(1, 2), "a half-pot bet"),
    (F(2, 3), "a 2/3-pot bet"),
    (F(3, 4), "a 3/4-pot bet"),
    (F(1), "a pot-sized bet"),
    (F(3, 2), "a 1.5x-pot overbet"),
    (F(2), "a 2x-pot overbet"),
)

POT_ODDS_TABLE = (
    "Anchor sizes: 1/4 pot → 16.7%, 1/3 → 20%, 1/2 → 25%, 2/3 → 28.6%, 3/4 → 30%, "
    "pot → 33.3%, 2x → 40%."
)
MDF_TABLE = "Anchor sizes: 1/3 pot → 75%, 1/2 → 66.7%, 2/3 → 60%, 3/4 → 57%, pot → 50%, 2x → 33%."
ALPHA_TABLE = "Anchor sizes: 1/3 pot → 25%, 1/2 → 33%, 2/3 → 40%, 3/4 → 43%, pot → 50%, 2x → 67%."


def size_name(bet: F, pot: F) -> str:
    f = bet / pot
    for frac, name in _SIZES:
        if abs(f - frac) <= F(3, 100):
            return name
    kind = "overbet" if f > 1 else "bet"
    return f"a {float(f):.0%}-pot {kind}"


def spr_bucket(spr: float) -> tuple[str, str]:
    """(label, what it means for commitment)."""
    if spr < 2:
        return "very low", (
            "you are effectively committed: top pair or a good draw should plan to get all-in."
        )
    if spr < 4:
        return "low", ("overpairs and top pair with a good kicker are usually happy to stack off.")
    if spr < 8:
        return "medium", (
            "one-pair hands get awkward; two pair or better and strong draws stack off, "
            "top pair often controls the pot."
        )
    if spr < 13:
        return "deep", (
            "stacking off needs strong hands (sets, straights, flushes); hands with implied "
            "odds gain value."
        )
    return "very deep", (
        "one pair rarely wants to play for stacks; hands that make the nuts (sets, suited "
        "connectors) win the big pots, and position matters more."
    )


# Preflop all-in matchup anchors, keyed by words in the matchup category.
PREFLOP_ANCHORS: tuple[tuple[str, str], ...] = (
    ("identical", "Same ranks chop; a suited hand gains only ~2-3% from flush outs."),
    ("same hand", "Same ranks chop; a suited hand gains only ~2-3% from flush outs."),
    (
        "domination",
        "A dominated hand (shares a card, worse kicker) has only ~25-30%: its "
        "outs are mostly the kicker's three cards.",
    ),
    (
        "pair vs two overcards",
        "Pair vs two overcards is close to a coin flip: ~55/45 for the "
        "pair (suited overcards close the gap by ~3%).",
    ),
    ("pair vs one overcard", "Pair vs one overcard + one undercard: ~70/30 for the pair."),
    ("overcard + undercard", "Pair vs one overcard + one undercard: ~70/30 for the pair."),
    ("underpair", "Bigger pair vs smaller pair: ~80/20 (the small pair needs a set)."),
    ("small pair", "Bigger pair vs smaller pair: ~80/20 (the small pair needs a set)."),
    ("smaller pair", "Bigger pair vs smaller pair: ~80/20 (the small pair needs a set)."),
    ("vs aces", "Aces are a huge favorite: junk has ~12% against them, suited connectors ~20%."),
    ("vs kings", "A hand with one card above kings (an ace) has ~30% vs KK."),
    ("vs jacks", "Two overcards vs a pair: close to a coin flip, ~45-48% for the overcards."),
    ("aces vs", "Aces vs any non-pair hand are ~77% or better (suited connectors do best)."),
    (
        "two overs",
        "Two overcards vs two lower connected cards: ~58-60% for the overcards (more vs "
        "unconnected junk).",
    ),
    ("vs AK", "Small suited connector vs AK: ~40%, closer than it looks."),
    ("suited ace", "Suited connector vs suited ace: slightly behind, ~45% for the connector."),
    (
        "suited connector",
        "Pair vs suited connector below it: ~77-80% for the pair; suited "
        "connectors are the best hands to run into a pair with.",
    ),
    (
        "undercards",
        "Pair vs two undercards: ~80% for the pair (less if the undercards are "
        "suited and connected).",
    ),
    ("ace-rag", "Ace-rag vs two broadways: ~55-60% for the ace."),
    ("high card", "Higher card vs two middle cards: ~60-63% for the higher card."),
    ("broadway", "Two unpaired broadway hands: the higher top card leads, ~60%."),
)


def preflop_anchor(category: str) -> str:
    for key, text in PREFLOP_ANCHORS:
        if key in category:
            return text
    return "Learn the anchors: pair vs overs ~55/45, pair vs underpair ~80/20, dominated ~25-30%."
