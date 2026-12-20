from __future__ import annotations

import math
from itertools import combinations

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from gto.cards import DECK, RANKS, parse_cards, rank_of, suit_of
from gto.drills import DRILLS, generate
from gto.drills.base import Question
from gto.drills.card_drills import class_combos
from gto.drills.grading import AttemptSummary, allowed_error, grade, next_difficulty
from gto.evaluator import equity_vs_hand
from gto.rng import SEED_MAX

TYPES = sorted(DRILLS)
seeds = st.integers(0, SEED_MAX)
diffs = st.integers(1, 5)


def _bb(facts: dict[str, str], key: str) -> float:
    return float(facts[key].removesuffix(" bb"))


@settings(max_examples=150, deadline=None)
@given(st.sampled_from(TYPES), diffs, seeds)
def test_generation_is_deterministic_and_well_formed(t: str, d: int, seed: int) -> None:
    q = generate(t, d, seed)
    assert q == generate(t, d, seed)
    assert (q.type, q.difficulty, q.seed) == (t, d, seed)
    assert q.prompt and q.explanation and q.target_ms > 0
    assert q.notice and q.takeaway, "every question must coach: what to notice, how to use it"
    assert math.isfinite(q.answer) and q.exact_tol >= 0
    if q.unit == "pct":
        assert 0 <= q.answer <= 100 and q.est_basis == 100


@settings(max_examples=200, deadline=None)
@given(st.sampled_from(["pot_odds", "mdf", "bluff_ratio", "ev"]), diffs, seeds)
def test_formula_answers_match_displayed_numbers(t: str, d: int, seed: int) -> None:
    q = generate(t, d, seed)
    f = dict(q.facts)
    pot = _bb(f, "Pot")
    if t == "pot_odds":
        if "Raise to" in f:
            r, h = _bb(f, "Raise to"), _bb(f, "Your bet")
            expect = (r - h) / (pot + 2 * r)
        else:
            b = _bb(f, "Villain bets")
            expect = b / (pot + 2 * b)
        assert q.answer == pytest.approx(100 * expect)
    elif t == "mdf":
        if "Your bet" in f:
            b = _bb(f, "Your bet")
            assert q.answer == pytest.approx(100 * b / (pot + b))
        else:
            b = _bb(f, "Villain bets")
            assert q.answer == pytest.approx(100 * pot / (pot + b))
    elif t == "bluff_ratio":
        b = _bb(f, "River bet")
        if q.unit == "pct":
            assert q.answer == pytest.approx(100 * b / (pot + 2 * b))
        else:
            assert q.answer == pytest.approx(int(f["Value combos"]) * b / (pot + b))
    elif t == "ev":
        if "Fold %" in f:
            b, fold = _bb(f, "Your bet"), float(f["Fold %"].rstrip("%")) / 100
            assert q.answer == pytest.approx(fold * pot - (1 - fold) * b)
        else:
            b, eq = _bb(f, "Villain bets"), float(f["Equity"].rstrip("%")) / 100
            # brute force: win eq of (pot + bet + our call), minus what we put in
            assert q.answer == pytest.approx(eq * (pot + 2 * b) - b)


def test_spr_known_line() -> None:
    q = generate("spr", 1, 123)
    assert "BTN opens to 2.5 bb, BB calls" in q.prompt
    assert q.answer == pytest.approx(97.5 / 5.5)


@settings(max_examples=100, deadline=None)
@given(diffs, seeds)
def test_spr_consistent(d: int, seed: int) -> None:
    q = generate("spr", d, seed)
    assert q.answer > 0


def _brute_outs(outs: int, cards_to_come: int) -> float:
    unseen = list(range(47 if cards_to_come == 2 else 46))
    hits = [c < outs for c in unseen]
    runs = list(combinations(range(len(unseen)), cards_to_come))
    return sum(any(hits[i] for i in r) for r in runs) / len(runs)


@settings(max_examples=60, deadline=None)
@given(diffs, seeds)
def test_outs_answer_matches_brute_force(d: int, seed: int) -> None:
    q = generate("outs_equity", d, seed)
    f = dict(q.facts)
    outs = (
        int(q.explanation.split("Outs: ")[1].split(".")[0]) if d >= 3 else int(f["Draw"].split()[0])
    )
    assert q.answer == pytest.approx(100 * _brute_outs(outs, int(f["Cards to come"])))


def _brute_class_combos(cls: str, dead: set[int]) -> int:
    r1, r2 = RANKS.index(cls[0]), RANKS.index(cls[1])
    kind = cls[2:]
    n = 0
    for a, b in combinations(DECK, 2):
        if a in dead or b in dead:
            continue
        if sorted((rank_of(a), rank_of(b))) != sorted((r1, r2)):
            continue
        if kind == "s" and suit_of(a) != suit_of(b):
            continue
        if kind == "o" and suit_of(a) == suit_of(b):
            continue
        n += 1
    return n


@settings(max_examples=100, deadline=None)
@given(diffs, seeds)
def test_combos_answer_matches_brute_force(d: int, seed: int) -> None:
    q = generate("combos", d, seed)
    dead = set(parse_cards(q.cards["hero"] + q.cards["board"]))
    classes = dict(q.facts)["Classes"].split(", ")
    assert q.answer == sum(_brute_class_combos(c, dead) for c in classes)


@pytest.mark.parametrize("cls,expected", [("AA", 6), ("AK", 16), ("AKs", 4), ("AKo", 12)])
def test_class_combos_no_blockers(cls: str, expected: int) -> None:
    assert class_combos(cls, set()) == expected


@settings(max_examples=25, deadline=None)
@given(st.integers(3, 5), seeds)
def test_postflop_hand_equity_matches_enumeration(d: int, seed: int) -> None:
    q = generate("hand_equity", d, seed)
    c = q.cards
    e = equity_vs_hand(parse_cards(c["hero"]), parse_cards(c["villain"]), parse_cards(c["board"]))
    assert q.answer == pytest.approx(100 * e)


def test_preflop_hand_equity_matches_enumeration() -> None:
    q = generate("hand_equity", 1, 2024)
    c = q.cards
    e = equity_vs_hand(parse_cards(c["hero"]), parse_cards(c["villain"]), (), allow_slow=True)
    assert q.answer == pytest.approx(100 * e, abs=1e-4)


# --- grading -------------------------------------------------------------------------------


def _q(
    unit: str = "pct", answer: float = 30.0, exact_tol: float = 0.5, basis: float = 100
) -> Question:
    return Question("t", 1, 0, "p", unit, answer, 1, exact_tol, basis, "e", 10_000)  # type: ignore[arg-type]


def test_grade_modes() -> None:
    q = _q()
    assert grade(q, "untimed", 30.4, 99_999).correct
    assert not grade(q, "untimed", 31.0, 1).correct
    assert grade(q, "estimation", 34.9, 1, tolerance_pct=5).correct  # +-5 points
    assert not grade(q, "estimation", 35.2, 1, tolerance_pct=5).correct
    g = grade(q, "timed", 30.0, 10_001)
    assert g.timed_out and not g.correct
    assert grade(q, "timed", 30.0, 9_999).correct
    assert not grade(q, "timed", None, 500).correct


def test_estimation_bases() -> None:
    assert allowed_error(_q("combos", 20, 0, 20), "estimation", 10) == pytest.approx(2)
    assert allowed_error(_q("bb", 1, 0.1, 50), "estimation", 5) == pytest.approx(2.5)
    # never stricter than the exact tolerance
    assert allowed_error(_q("ratio", 3, 0.1, 0.5), "estimation", 1) == pytest.approx(0.1)


def _att(d: int, ok: bool, t: int = 1_000) -> AttemptSummary:
    return AttemptSummary(d, ok, t, 10_000)


def test_next_difficulty() -> None:
    assert next_difficulty([]) == 1
    assert next_difficulty([_att(1, True)] * 4) == 1  # not enough yet
    assert next_difficulty([_att(1, True)] * 5) == 2
    assert next_difficulty([_att(1, True, 20_000)] * 5) == 1  # accurate but slow
    assert next_difficulty([_att(3, False)] * 4) == 2
    assert next_difficulty([_att(1, False)] * 8) == 1  # floor
    assert next_difficulty([_att(5, True)] * 8) == 5  # ceiling
    # a level change starts a fresh window
    assert next_difficulty([_att(1, True)] * 5 + [_att(2, False)] * 3) == 2
