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
