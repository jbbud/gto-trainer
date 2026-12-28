"""Whole-range views of a solved postflop node (DESIGN.md 10: range grid, range thinking).

- ``class_view``: per hand class, the reach-weighted action mix and how much of the class is in
  range here (0..1), for a 13x13 grid.
- ``bucket_view``: the range split into hand-strength groups (strong, top pair or overpair,
  weaker pairs, draws, air) with each group's share of the range and action mix.

All cards are in the node's canonical suits; classes and groups do not depend on the suit
relabelling, so callers pass the canonical board (real board mapped through the spot's perm).
"""

from __future__ import annotations

from collections.abc import Sequence
from itertools import combinations

from gto.cards import RANKS, Card, rank_of, suit_of
from gto.charts import hand_class
from gto.evaluator import evaluate, hand_type
from gto.solver.library import NodeView

BUCKETS = (
    "Strong (two pair or better)",
    "Overpair / top pair",
    "Weaker pairs",
    "Draws",
    "Air (no pair, no draw)",
)


def _live_combos(cls: str, board: set[Card]) -> int:
    r1, r2 = RANKS.index(cls[0]), RANKS.index(cls[1])
    n = 0
    for a, b in combinations(range(52), 2):
        if a in board or b in board:
            continue
        if sorted((rank_of(a), rank_of(b))) != sorted((r1, r2)):
            continue
        if len(cls) == 3 and (cls[2] == "s") != (suit_of(a) == suit_of(b)):
            continue
        n += 1
    return n


def class_view(
    node: NodeView, board: Sequence[Card]
) -> tuple[dict[str, list[float]], dict[str, float]]:
    """(class -> action mix, class -> share of the class's live combos that are in range)."""
    n, k = len(node.hands), len(node.actions)
    acc: dict[str, list[float]] = {}
    wsum: dict[str, float] = {}
    for h, (a, b) in enumerate(node.hands):
        w = node.weights[h]
        if w <= 0:
            continue
        cls = hand_class(a, b)
        mix = acc.setdefault(cls, [0.0] * k)
        for i in range(k):
            mix[i] += w * node.strategy[i * n + h]
        wsum[cls] = wsum.get(cls, 0.0) + w
    bset = set(board)
    chart = {c: [x / wsum[c] for x in mix] for c, mix in acc.items()}
    reach = {c: min(1.0, wsum[c] / max(1, _live_combos(c, bset))) for c in acc}
    return chart, reach


def _straight_outs(cards: Sequence[Card], hole: Sequence[Card]) -> int:
    """Ranks that would complete a straight (5 in a row) using at least one hole card."""
    have = {rank_of(c) for c in cards}
    hole_r = {rank_of(c) for c in hole}
    windows = [set(range(lo, lo + 5)) for lo in range(9)] + [{12, 0, 1, 2, 3}]  # incl. wheel
    outs = 0
    for r in range(13):
        if r in have:
            continue
        ranks = have | {r}
        if any(w <= ranks and w & hole_r for w in windows):
            outs += 1
    return outs


STRONG_TYPES = {"Straight", "Flush", "Full House", "Quads", "Straight Flush"}


def bucket_of(hole: tuple[Card, Card], board: Sequence[Card]) -> str:
    """Hand-strength group of a combo on this board."""
    strength = evaluate((*hole, *board))
    made = hand_type(strength)
    board_ranks = [rank_of(c) for c in board]
    hole_ranks = [rank_of(c) for c in hole]
    pocket = hole_ranks[0] == hole_ranks[1]
    hits = {r for r in hole_ranks if r in board_ranks}

    if made in STRONG_TYPES:
        board_plays = len(board) == 5 and evaluate(tuple(board)) == strength
        if not board_plays:
            return BUCKETS[0]
    if pocket and hole_ranks[0] in board_ranks:
        return BUCKETS[0]  # set
    if len(hits) == 2:
        return BUCKETS[0]  # two pair with both hole cards
    if len(hits) == 1 and board_ranks.count(next(iter(hits))) >= 2:
        return BUCKETS[0]  # trips
    if pocket and hole_ranks[0] > max(board_ranks):
        return BUCKETS[1]  # overpair
    if hits and max(hits) == max(board_ranks):
        return BUCKETS[1]  # top pair
    if pocket or hits:
        return BUCKETS[2]
    if len(board) < 5:
        cards = (*hole, *board)
        for st in range(4):
            if sum(suit_of(c) == st for c in cards) >= 4 and any(suit_of(c) == st for c in hole):
                return BUCKETS[3]
        if _straight_outs(cards, hole) >= 1:
            return BUCKETS[3]
    return BUCKETS[4]


def bucket_view(node: NodeView, board: Sequence[Card]) -> list[dict[str, object]]:
    n, k = len(node.hands), len(node.actions)
    weight = dict.fromkeys(BUCKETS, 0.0)
    mix = {b: [0.0] * k for b in BUCKETS}
    total = 0.0
    for h, (a, b) in enumerate(node.hands):
        w = node.weights[h]
        if w <= 0:
            continue
        g = bucket_of((a, b), board)
        weight[g] += w
        total += w
        for i in range(k):
            mix[g][i] += w * node.strategy[i * n + h]
    out: list[dict[str, object]] = []
    for g in BUCKETS:
        if weight[g] <= 0:
            continue
        out.append({"name": g, "share": weight[g] / total, "mix": [x / weight[g] for x in mix[g]]})
    return out


def range_density(
    hands: Sequence[tuple[Card, Card]], weights: Sequence[float], board: Sequence[Card]
) -> dict[str, float]:
    """Hand class -> share of its live combos in the range (0..1), for a density grid."""
    wsum: dict[str, float] = {}
    for (a, b), w in zip(hands, weights, strict=True):
        if w > 0:
            cls = hand_class(a, b)
            wsum[cls] = wsum.get(cls, 0.0) + w
    bset = set(board)
    return {c: min(1.0, w / max(1, _live_combos(c, bset))) for c, w in wsum.items()}


def composition(
    hands: Sequence[tuple[Card, Card]], weights: Sequence[float], board: Sequence[Card]
) -> list[dict[str, object]]:
    """Share of the range in each hand-strength group (every group listed, in order)."""
    weight = dict.fromkeys(BUCKETS, 0.0)
    for (a, b), w in zip(hands, weights, strict=True):
        if w > 0:
            weight[bucket_of((a, b), board)] += w
    total = sum(weight.values()) or 1.0
    return [{"name": g, "share": weight[g] / total} for g in BUCKETS]


def compare_ranges(mine: list[dict[str, object]], theirs: list[dict[str, object]]) -> str:
    """One sentence on who has more strong hands (nut advantage) and more air."""
    m = {str(b["name"]): float(b["share"]) for b in mine}  # type: ignore[arg-type]
    t = {str(b["name"]): float(b["share"]) for b in theirs}  # type: ignore[arg-type]
    strong_m, strong_t = m.get(BUCKETS[0], 0.0), t.get(BUCKETS[0], 0.0)
    good_m = strong_m + m.get(BUCKETS[1], 0.0)
    good_t = strong_t + t.get(BUCKETS[1], 0.0)
    who = (
        "you have more strong hands"
        if strong_m > strong_t * 1.25 + 0.01
        else "the opponent has more strong hands"
        if strong_t > strong_m * 1.25 + 0.01
        else "strong hands are about even"
    )
    return (
        f"Range check: two pair or better is {strong_m * 100:.0f}% of your range vs "
        f"{strong_t * 100:.0f}% of the opponent's; top pair or better {good_m * 100:.0f}% vs "
        f"{good_t * 100:.0f}%. So {who}, which is what pushes the solver toward betting more "
        "(with the advantage) or checking and defending carefully (without it)."
    )
