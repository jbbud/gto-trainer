"""Hand evaluation. The only module that imports eval7.

eval7 (MIT, Cython) was chosen over treys (MIT, pure Python) for speed (~an order of
magnitude or more) and because it ships range parsing and hand-vs-range equity, which the
Stage 1 math drills need for exact answers. Keeping it behind this module makes a swap a
one-file change. treys is used only in tests as an independent cross-check.
"""

from __future__ import annotations

from collections.abc import Sequence

import eval7

from gto.cards import Card, card_str
from gto.rng import HashRng

_E7 = tuple(eval7.Card(card_str(c)) for c in range(52))


def evaluate(cards: Sequence[Card]) -> int:
    """Strength of the best 5-card hand within 5..7 cards. Higher is better."""
    if not 5 <= len(cards) <= 7:
        raise ValueError("evaluate needs 5 to 7 cards")
    if len(set(cards)) != len(cards):
        raise ValueError("duplicate cards")
    return int(eval7.evaluate([_E7[c] for c in cards]))


def hand_type(strength: int) -> str:
    """Category name such as 'Two Pair' or 'Straight Flush'."""
    return str(eval7.handtype(strength))


def equity_vs_hand(
    hero: Sequence[Card],
    villain: Sequence[Card],
    board: Sequence[Card],
    *,
    allow_slow: bool = False,
) -> float:
    """Exact all-in equity of ``hero`` vs ``villain`` (win + tie/2) by full enumeration.

    Flop/turn/river boards are fast (<= 990 runouts). Preflop (1.7M runouts, ~3 s) needs
    ``allow_slow=True``; drills use a precomputed table instead.
    """
    from itertools import combinations

    dead = (*hero, *villain, *board)
    if len(set(dead)) != len(dead) or len(hero) != 2 or len(villain) != 2:
        raise ValueError("need two distinct 2-card hands and a board without duplicates")
    if len(board) not in (0, 3, 4, 5):
        raise ValueError("board must have 0, 3, 4 or 5 cards")
    if len(board) == 0 and not allow_slow:
        raise ValueError("preflop enumeration is slow; pass allow_slow=True")
    h = [_E7[c] for c in hero]
    v = [_E7[c] for c in villain]
    b = [_E7[c] for c in board]
    rest = [_E7[c] for c in range(52) if c not in dead]
    ev = eval7.evaluate
    score = 0
    n = 0
    for run in combinations(rest, 5 - len(board)):
        full = b + list(run)
        x, y = ev(h + full), ev(v + full)
        score += 2 if x > y else (1 if x == y else 0)
        n += 1
    return score / (2 * n)


def equity_vs_hand_sampled(
    hero: Sequence[Card], villain: Sequence[Card], board: Sequence[Card], n: int, rng: HashRng
) -> float:
    """Monte Carlo equity with an explicit seeded generator (for preflop, where exact
    enumeration takes seconds). Deterministic for a given generator state."""
    dead = {*hero, *villain, *board}
    rest = [c for c in range(52) if c not in dead]
    need = 5 - len(board)
    h = [_E7[c] for c in hero]
    v = [_E7[c] for c in villain]
    b = [_E7[c] for c in board]
    ev = eval7.evaluate
    score = 0
    for _ in range(n):
        # partial Fisher-Yates: draw ``need`` distinct cards
        for i in range(need):
            j = i + rng.randbelow(len(rest) - i)
            rest[i], rest[j] = rest[j], rest[i]
        full = b + [_E7[c] for c in rest[:need]]
        x, y = ev(h + full), ev(v + full)
        score += 2 if x > y else (1 if x == y else 0)
    return score / (2 * n)


def equity_multiway(hands: Sequence[Sequence[Card]], board: Sequence[Card]) -> list[float]:
    """Exact all-in equity of each hand (ties split) by enumerating the remaining board."""
    from itertools import combinations

    dead = [c for h in hands for c in h] + list(board)
    if len(set(dead)) != len(dead) or len(board) not in (3, 4, 5):
        raise ValueError("need distinct cards and a flop, turn or river")
    hs = [[_E7[c] for c in h] for h in hands]
    b = [_E7[c] for c in board]
    rest = [_E7[c] for c in range(52) if c not in set(dead)]
    score = [0.0] * len(hands)
    n = 0
    for run in combinations(rest, 5 - len(board)):
        full = b + list(run)
        vals = [eval7.evaluate(h + full) for h in hs]
        best = max(vals)
        winners = [i for i, v in enumerate(vals) if v == best]
        for i in winners:
            score[i] += 1 / len(winners)
        n += 1
    return [x / n for x in score]
