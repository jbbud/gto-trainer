from collections import Counter

import pytest
from hypothesis import given
from hypothesis import strategies as st

from gto.cards import DECK, card_str, cards_str, parse_card
from gto.rng import (
    SEED_MAX,
    HashRng,
    derive,
    node_draw,
    node_rng,
    rng_for,
)

seeds = st.integers(min_value=0, max_value=SEED_MAX)


# --- cards ---------------------------------------------------------------------------------


def test_card_roundtrip_all() -> None:
    strs = [card_str(c) for c in DECK]
    assert len(set(strs)) == 52
    assert all(parse_card(s) == c for s, c in zip(strs, DECK, strict=True))
    assert card_str(51) == "As" and card_str(0) == "2c"


@pytest.mark.parametrize("bad", ["", "A", "1s", "Ax", "Asd", "10s"])
def test_parse_card_rejects(bad: str) -> None:
    with pytest.raises(ValueError):
        parse_card(bad)


# --- golden values: these pin the derivation algorithm. If one fails, old hand codes would
# stop reproducing. Do not update them without bumping DERIVATION_VERSION. -----------------


def test_golden_derive() -> None:
    assert (
        derive(0, "deck", 0).hex()
        == "d34788d1b6d73528a53d80bbe5ea29ce516141a6ca4244e29a2e32159817d86f"
    )


def test_golden_shuffle() -> None:
    deck = list(DECK)
    rng_for(12345, "deck", 0).shuffle(deck)
    assert cards_str(deck[:10]) == ["9d", "7s", "6h", "Ts", "3d", "9s", "5c", "Jh", "Js", "Th"]


def test_golden_node_draw() -> None:
    assert node_draw(12345, ("flop", "BTN", 0)) == 0.24830096384284317


# --- properties ----------------------------------------------------------------------------


def test_path_encoding_is_unambiguous() -> None:
    assert derive(1, "x", "ab", "c") != derive(1, "x", "a", "bc")
    assert derive(1, "x", 1) != derive(1, "x", "1")
    assert derive(1, "x", 1) != derive(1, "x", 1, 0)
    assert derive(1, "deck") != derive(1, "bot")


@pytest.mark.parametrize("seed", [-1, SEED_MAX + 1, True])
def test_seed_range_enforced(seed: int) -> None:
    with pytest.raises(ValueError):
        derive(seed, "deck")


@given(seeds)
def test_shuffle_is_permutation_and_reproducible(seed: int) -> None:
    a, b = list(DECK), list(DECK)
    rng_for(seed, "deck", 0).shuffle(a)
    rng_for(seed, "deck", 0).shuffle(b)
    assert a == b
    assert sorted(a) == list(DECK)


@given(seeds, st.integers(1, 10**6))
def test_randbelow_range(seed: int, n: int) -> None:
    r = rng_for(seed, "t")
    for _ in range(20):
        assert 0 <= r.randbelow(n) < n


@given(seeds)
def test_random_range(seed: int) -> None:
    r = rng_for(seed, "t")
    for _ in range(20):
        assert 0.0 <= r.random() < 1.0


def test_node_draw_independent_of_call_order() -> None:
    k1, k2 = ("preflop", "UTG", 0), ("flop", "BB", 1)
    a = (node_draw(7, k1), node_draw(7, k2))
    b2 = node_draw(7, k2)
    b1 = node_draw(7, k1)
    assert a == (b1, b2)
    assert node_draw(7, k1, salt=1) != node_draw(7, k1, salt=0)
    assert node_draw(7, k1) != node_draw(7, k2)


def test_node_rng_first_value_is_node_draw() -> None:
    k = ("turn", "CO", 2)
    assert node_rng(99, k).random() == node_draw(99, k)


def test_shuffle_roughly_uniform() -> None:
    # Loose chi-square-style sanity check on the first dealt card over many seeds.
    n = 52 * 200
    counts = Counter()
    for seed in range(n):
        deck = list(DECK)
        rng_for(seed, "deck", 0).shuffle(deck)
        counts[deck[0]] += 1
    expected = n / 52
    chi2 = sum((counts[c] - expected) ** 2 / expected for c in DECK)
    # 51 dof: mean 51, sd ~10. 120 is a >6 sigma bound; this only catches gross bias.
    assert chi2 < 120


def test_hashrng_rejects_short_key() -> None:
    with pytest.raises(ValueError):
        HashRng(b"short")
