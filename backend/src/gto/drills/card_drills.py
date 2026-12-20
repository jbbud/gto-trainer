"""Card drills: outs to equity, hand-vs-hand equity, combo counting with blockers."""

from __future__ import annotations

import json
from functools import cache
from importlib import resources
from itertools import combinations
from math import comb

from gto.cards import DECK, RANKS, Card, card_str, make_card, parse_cards, rank_of, suit_of
from gto.drills.base import Question, choice
from gto.evaluator import equity_vs_hand
from gto.rng import HashRng

# --- outs ----------------------------------------------------------------------------------

DRAWS: tuple[tuple[str, int], ...] = (
    ("a gutshot straight draw", 4),
    ("one pair, hoping for two pair or trips", 5),
    ("two overcards", 6),
    ("an overcard and a gutshot", 7),
    ("an open-ended straight draw", 8),
    ("a flush draw", 9),
    ("an open-ender plus one overcard", 11),
    ("a flush draw plus a gutshot", 12),
    ("a flush draw plus an open-ender", 15),
)


def outs_equity(rng: HashRng, d: int, seed: int) -> Question:
    target = (8_000, 10_000, 12_000, 15_000, 15_000)[d - 1]
    two_cards = bool(rng.randbelow(2))
    if d <= 2:
        outs = choice(rng, [4, 8, 9]) if d == 1 else 2 + rng.randbelow(14)
        desc = f"{outs} clean outs"
    else:
        name, outs = choice(rng, DRAWS)
        desc = f"{name} (assume clean outs)"
    if two_cards:
        val = 1 - comb(47 - outs, 2) / comb(47, 2)
        street = "on the flop and will see both the turn and river"
        rule, rule_v = "Rule of 4", 4 * outs
        expl_exact = f"1 - C({47 - outs},2)/C(47,2) = 1 - {comb(47 - outs, 2)}/{comb(47, 2)}"
    else:
        val = outs / 46
        street = "on the turn with one card to come"
        rule, rule_v = "Rule of 2", 2 * outs
        expl_exact = f"{outs}/46"
    prompt = f"You have {desc}. You are {street}. What is your exact chance to hit?"
    expl = (
        f"{'Outs: ' + str(outs) + '. ' if d >= 3 else ''}Exact: {expl_exact} = {val * 100:.1f}%. "
        f"{rule}: {rule_v}% (off by {rule_v - val * 100:+.1f} pts)."
    )
    facts = (("Draw", desc), ("Cards to come", "2" if two_cards else "1"))
    return Question(
        "outs_equity", d, seed, prompt, "pct", val * 100, 1, 0.5, 100, expl, target, facts
    )


# --- hand vs hand equity -------------------------------------------------------------------


@cache
def _preflop_table() -> tuple[tuple[tuple[Card, ...], tuple[Card, ...], str, float], ...]:
    raw = json.loads(
        resources.files("gto.drills.data").joinpath("preflop_matchups.json").read_text()
    )
    return tuple(
        (parse_cards(m["hero"]), parse_cards(m["villain"]), m["category"], m["equity"])
        for m in raw["matchups"]
    )


def _permute_suits(cards: tuple[Card, ...], perm: list[int]) -> tuple[Card, ...]:
    return tuple(make_card(rank_of(c), perm[suit_of(c)]) for c in cards)


def hand_equity(rng: HashRng, d: int, seed: int) -> Question:
    target = (15_000, 15_000, 20_000, 20_000, 25_000)[d - 1]
    if d <= 2:
        table = _preflop_table()
        hero, villain, category, eq = table[rng.randbelow(len(table))]
        perm = [0, 1, 2, 3]
        rng.shuffle(perm)
        hero, villain = _permute_suits(hero, perm), _permute_suits(villain, perm)
        if rng.randbelow(2):
            hero, villain, eq = villain, hero, 1 - eq
        board: tuple[Card, ...] = ()
        expl = f"Exact preflop all-in equity ({category}): {eq * 100:.1f}%."
    else:
        n_board = 3 if d <= 4 else 4
        lo, hi = (0.2, 0.8) if d == 3 else (0.3, 0.7)
        for _ in range(500):
            deck = list(DECK)
            rng.shuffle(deck)
            hero, villain = tuple(deck[0:2]), tuple(deck[2:4])
            board = tuple(deck[4 : 4 + n_board])
            eq = equity_vs_hand(hero, villain, board)
            if lo <= eq <= hi:
                break
        runouts = comb(52 - 4 - n_board, 5 - n_board)
        expl = f"Exact enumeration over all {runouts} runouts: {eq * 100:.1f}%."
    street = {0: "Preflop", 3: "Flop", 4: "Turn"}[len(board)]
    prompt = f"{street}, all-in. What is your equity?"
    cards = {
        "hero": [card_str(c) for c in hero],
        "villain": [card_str(c) for c in villain],
        "board": [card_str(c) for c in board],
    }
    return Question(
        "hand_equity",
        d,
        seed,
        prompt,
        "pct",
        eq * 100,
        1,
        2.0,
        100,
        expl,
        target,
        (("Street", street),),
        cards,
    )


# --- combos --------------------------------------------------------------------------------


def class_combos(cls: str, dead: set[Card]) -> int:
    """Live combos of a hand class like 'AA', 'AK', 'AKs', 'AKo'."""
    r1, r2 = RANKS.index(cls[0]), RANKS.index(cls[1])
    kind = cls[2] if len(cls) == 3 else ""
    c1 = [make_card(r1, s) for s in range(4)]
    c2 = [make_card(r2, s) for s in range(4)]
    if r1 == r2:
        pairs = list(combinations(c1, 2))
    else:
        pairs = [(a, b) for a in c1 for b in c2]
        if kind == "s":
            pairs = [(a, b) for a, b in pairs if suit_of(a) == suit_of(b)]
        elif kind == "o":
            pairs = [(a, b) for a, b in pairs if suit_of(a) != suit_of(b)]
    return sum(1 for a, b in pairs if a not in dead and b not in dead)


def _random_class(rng: HashRng, d: int, bias_ranks: list[int]) -> str:
    def rank() -> int:
        if bias_ranks and rng.randbelow(10) < 7:
            return choice(rng, bias_ranks)
        return rng.randbelow(13)

    if rng.randbelow(10) < 4:
        r = rank()
        return RANKS[r] * 2
    a = rank()
    b = rank()
    while b == a:
        b = rng.randbelow(13)
    hi, lo = max(a, b), min(a, b)
    suffix = choice(rng, ["", "", "s", "o"]) if d >= 4 else ""
    return RANKS[hi] + RANKS[lo] + suffix


def combos(rng: HashRng, d: int, seed: int) -> Question:
    target = (15_000, 20_000, 25_000, 30_000, 40_000)[d - 1]
    deck = list(DECK)
    rng.shuffle(deck)
    n_board = 0 if d == 1 else (3 if d <= 4 else 4)
    hero: tuple[Card, ...] = tuple(deck[0:2]) if d >= 3 else ()
    board = tuple(deck[2 : 2 + n_board])
    dead = set(hero) | set(board)
    bias = sorted({rank_of(c) for c in dead})
    n_classes = {
        1: 1,
        2: 1,
        3: 1 + rng.randbelow(2),
        4: 2 + rng.randbelow(2),
        5: 3 + rng.randbelow(2),
    }[d]
    classes: list[str] = []
    while len(classes) < n_classes:
        c = _random_class(rng, d, bias)
        base = c[:2]
        if all(x[:2] != base for x in classes):
            classes.append(c)
    counts = [(c, class_combos(c, dead)) for c in classes]
    total = sum(n for _, n in counts)
    where = []
    if board:
        where.append(f"the board is {' '.join(card_str(c) for c in board)}")
    if hero:
        where.append(f"you hold {' '.join(card_str(c) for c in hero)}")
    joined = " and ".join(where)
    ctx = (joined[0].upper() + joined[1:] + ". ") if where else ""
    prompt = f"{ctx}How many combos of {', '.join(classes)} can villain have?"
    expl = " + ".join(f"{c}: {n}" for c, n in counts) + f" = {total} combos."
    expl += " (Pairs: 6 minus blocked; unpaired: 16 = 4 suited + 12 offsuit, minus blocked.)"
    cards = {"hero": [card_str(c) for c in hero], "board": [card_str(c) for c in board]}
    facts = (("Classes", ", ".join(classes)),)
    return Question(
        "combos",
        d,
        seed,
        prompt,
        "combos",
        float(total),
        0,
        0.0,
        float(max(total, 1)),
        expl,
        target,
        facts,
        cards,
    )
