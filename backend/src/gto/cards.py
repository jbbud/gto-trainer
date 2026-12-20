"""Card representation.

A card is an int in 0..51: ``rank * 4 + suit``, rank 0..12 = 2..A, suit 0..3 = c,d,h,s.
The external (JSON / UI) form is a two-character string such as ``"As"`` or ``"Td"``.
"""

from __future__ import annotations

from collections.abc import Iterable

RANKS = "23456789TJQKA"
SUITS = "cdhs"

Card = int

DECK: tuple[Card, ...] = tuple(range(52))


def make_card(rank: int, suit: int) -> Card:
    if not (0 <= rank < 13 and 0 <= suit < 4):
        raise ValueError(f"bad rank/suit {rank}/{suit}")
    return rank * 4 + suit


def rank_of(card: Card) -> int:
    return card // 4


def suit_of(card: Card) -> int:
    return card % 4


def card_str(card: Card) -> str:
    if not 0 <= card < 52:
        raise ValueError(f"bad card int {card}")
    return RANKS[card // 4] + SUITS[card % 4]


def parse_card(s: str) -> Card:
    if len(s) != 2 or s[0].upper() not in RANKS or s[1].lower() not in SUITS:
        raise ValueError(f"bad card string {s!r}")
    return make_card(RANKS.index(s[0].upper()), SUITS.index(s[1].lower()))


def cards_str(cards: Iterable[Card]) -> list[str]:
    return [card_str(c) for c in cards]


def parse_cards(strs: Iterable[str]) -> tuple[Card, ...]:
    return tuple(parse_card(s) for s in strs)
