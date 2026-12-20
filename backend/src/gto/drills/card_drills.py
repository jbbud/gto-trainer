"""Card drills: outs to equity, hand-vs-hand equity, combo counting with blockers."""

from __future__ import annotations

import json
from functools import cache
from importlib import resources
from itertools import combinations
from math import comb

from gto.cards import DECK, RANKS, Card, card_str, make_card, parse_cards, rank_of, suit_of
from gto.drills.base import Question, choice
from gto.drills.coach import preflop_anchor
from gto.evaluator import equity_vs_hand, evaluate, hand_type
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
    if two_cards:
        if outs > 8:
            rule_note = (
                f"The rule of 4 gives {4 * outs}% but runs high with this many outs; "
                f"'4 x outs - (outs - 8)' corrects it to {4 * outs - (outs - 8)}%."
            )
        else:
            rule_note = f"The rule of 4 gives {4 * outs}%, which is close for 8 or fewer outs."
        notice = (
            f"{outs} outs with two cards to come. {rule_note} If you only get to see the next "
            f"card, it is just {outs / 47 * 100:.1f}%."
        )
    else:
        notice = (
            f"{outs} outs with one card to come. The rule of 2 gives {2 * outs}%; the exact "
            f"{outs}/46 is a little higher, so round up by 1-3 points for big draws."
        )
    takeaway = (
        "Compare your hit chance with the pot odds when deciding whether a draw can call. The "
        "classic trap: the two-card number (rule of 4) only applies if you are all-in now or "
        "certain to see both cards. Facing a flop bet with more betting to come, compare the "
        "one-card number with this bet's pot odds, then add implied odds (what you win when "
        "you hit). Count only clean outs: discount cards that also improve villain, such as a "
        "flush card that pairs the board."
    )
    return Question(
        "outs_equity",
        d,
        seed,
        prompt,
        "pct",
        val * 100,
        1,
        0.5,
        100,
        expl,
        target,
        facts,
        notice=notice,
        takeaway=takeaway,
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
        notice = (
            f"{preflop_anchor(category)} Here you have {eq * 100:.0f}%, so you are "
            f"{'the favorite' if eq > 0.5 else 'the underdog' if eq < 0.5 else 'even'}."
        )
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
        notice = _postflop_notice(hero, villain, board)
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
        notice=notice,
        takeaway=(
            "Exact hand-vs-hand equity is for calibration; real decisions are your hand against "
            "villain's range. Learn the anchors (pair vs two overcards ~55/45, pair vs "
            "underpair ~80/20, dominated hand ~25-30%, made hand vs a flop flush draw ~65/35), "
            "then estimate equity against a range by weighing the matchups. You use equity "
            "whenever you compare with pot odds (calling), alpha (semi-bluffing), or decide "
            "whether to get all-in."
        ),
    )


def _postflop_notice(
    hero: tuple[Card, ...], villain: tuple[Card, ...], board: tuple[Card, ...]
) -> str:
    """Who leads now, and how many next cards flip it: the quick way to estimate equity."""
    h, v = evaluate((*hero, *board)), evaluate((*villain, *board))
    hn, vn = hand_type(h), hand_type(v)
    if h == v:
        return f"You are tied right now ({hn}); equity comes from which hand improves."
    leader, trailer = (hero, villain) if h > v else (villain, hero)
    who = "You are" if h > v else "Villain is"
    lead_t, trail_t = (hn, vn) if h > v else (vn, hn)
    made = (
        f"both have {_article(lead_t)}, {'yours' if h > v else "villain's"} is higher"
        if lead_t == trail_t
        else f"{_article(lead_t)} vs {_article(trail_t)}"
    )
    seen = set(hero) | set(villain) | set(board)
    outs = ties = 0
    for c in DECK:
        if c in seen:
            continue
        t, ld = evaluate((*trailer, *board, c)), evaluate((*leader, *board, c))
        outs += t > ld
        ties += t == ld
    trail = "you" if h < v else "villain"
    left = 52 - len(seen)
    if len(board) == 4:
        est = f"so the trailing hand wins about {outs}/{left} = {outs / left * 100:.0f}% of rivers"
    else:
        rough = min(4 * outs - max(0, outs - 8), 100)
        est = (
            f"so by the rule of 4 the trailing hand has roughly {rough}% (an overestimate when "
            "the leader can also improve; runner-runner adds a little back)"
        )
    chop = (
        f" Another {ties} next cards chop the pot, and a chop counts as half, pulling equity "
        "toward 50%."
        if ties
        else ""
    )
    return (
        f"{who} ahead now ({made}). Count how many next cards put {trail} ahead: "
        f"{outs}, {est}.{chop}"
    )


def _article(t: str) -> str:
    return "one pair" if t == "Pair" else t.lower()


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
    parts = []
    for c, n in counts:
        full = class_combos(c, set())
        blockers = [card_str(x) for x in sorted(dead) if RANKS[rank_of(x)] in c[:2]]
        if n < full:
            parts.append(f"{c}: {full} -> {n} (blocked by {' '.join(blockers)})")
        else:
            parts.append(f"{c}: {n}, nothing blocks it")
    notice = (
        "; ".join(parts) + ". Each visible card of a rank removes combos: a pair goes 6 -> 3 "
        "-> 1, an unpaired hand 16 -> 12 with one blocker (-> 9 or 8 with two)."
    )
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
        notice=notice,
        takeaway=(
            "Combo counts turn a range into odds. Typical use on the river: count villain's "
            "value combos and bluff combos; a bluff-catcher calls when bluffs / (bluffs + value) "
            "beats your pot odds. Blockers cut both ways: holding a card of villain's value "
            "hands makes a call better and is why that card makes a good bluff (e.g. an ace "
            "makes AA/AK less likely)."
        ),
    )
