"""Bots (chart sampling), the Stage 2 hand loop, and preflop grading."""

from __future__ import annotations

import math

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from gto.bots import bot_action, sample_index
from gto.cards import parse_cards
from gto.charts import DEFAULT_CHART, hand_class, load_chart_set
from gto.engine import GameState, apply_action, legal_actions, new_hand
from gto.engine.state import Action
from gto.game import hero_act, is_over, rebuild, start
from gto.game.preflop_grade import grade_preflop
from gto.rng import SEED_MAX, node_draw
from gto.settings import ScenarioSettings

S = ScenarioSettings()


def test_sample_index() -> None:
    assert sample_index([0, 1], 0.0) == 1
    assert sample_index([0.25, 0.75], 0.2499) == 0
    assert sample_index([0.25, 0.75], 0.25) == 1
    assert sample_index([0.5, 0, 0.5], 0.999999) == 2
    assert sample_index([1 / 3, 1 / 3, 1 / 3], 0.9999999999) == 2
    with pytest.raises(ValueError):
        sample_index([1.0], 1.0)


def test_bot_frequencies_converge_to_chart() -> None:
    """DESIGN.md 13: at dial 0, bot choices match chart frequencies over many draws."""
    node = load_chart_set(DEFAULT_CHART).node((0, 0, 0))  # BTN first in
    assert node is not None and node.actor == "BTN"
    freqs = node.strategy["87s"]
    assert 0 < freqs[0] < 1  # a genuinely mixed hand
    n = 6000
    hits = sum(
        sample_index(freqs, node_draw(seed, ("preflop", "BTN", 0))) == 0 for seed in range(n)
    )
    sigma = math.sqrt(freqs[0] * (1 - freqs[0]) / n)
    assert abs(hits / n - freqs[0]) < 4 * sigma


@settings(max_examples=60, deadline=None)
@given(st.integers(0, SEED_MAX), st.data())
def test_hands_stop_at_flop_and_rebuild(seed: int, data: st.DataObject) -> None:
    s = start(S, seed)
    assert s == start(S, seed)  # bots are deterministic
    chosen: list[Action] = []
    while not is_over(s):
        assert s.to_act == s.hero
        acts = legal_actions(s)
        a = acts[data.draw(st.integers(0, len(acts) - 1))]
        g = grade_preflop(s, a)
        assert g.verdict in ("best", "in_mix", "mistake", "forced", "off_chart")
        assert g.notice and g.takeaway
        chosen.append(a)
        s = hero_act(s, a)
    if not s.is_terminal and not s.folded[s.hero]:
        assert s.street == "flop" and 2 <= sum(not f for f in s.folded) <= 4
    assert rebuild(S, seed, chosen) == s


def _state_with_hero(cards: list[str], position: str = "UTG") -> GameState:
    """A fresh hand where the player to act (UTG) holds ``cards``; find a matching seed."""
    want = hand_class(*parse_cards(cards))
    for seed in range(200_000):
        s = new_hand(S, seed)
        if hand_class(*s.hole[0]) == want:
            return s
    raise AssertionError("no seed found")


def test_grade_clear_open_and_clear_fold() -> None:
    s = _state_with_hero(["As", "Ad"])
    raise_ = next(a for a in legal_actions(s) if a.type == "raise")
    g = grade_preflop(s, raise_)
    assert g.verdict == "best" and g.freqs == [0.0, 1.0]
    assert "18%" in g.notice and "UTG" in g.situation
    s = _state_with_hero(["7c", "2d"])
    g = grade_preflop(s, raise_)
    assert g.verdict == "mistake" and "never" in g.verdict_text
    assert grade_preflop(s, legal_actions(s)[0]).verdict == "best"


def test_grade_forced_fold() -> None:
    from gto.preflop_solver.hu import base_settings  # the plain chart still has forced folds

    s = new_hand(base_settings(), 3)
    for label in ["raise 2bb", "fold", "fold", "call"]:
        s = apply_action(s, next(a for a in legal_actions(s) if a.label == label))
    g = grade_preflop(s, legal_actions(s)[0])
    assert g.verdict == "forced" and g.freqs is None


def test_bot_action_is_legal_everywhere_in_a_hand() -> None:
    for seed in range(200):
        s = new_hand(S, seed)
        while s.street == "preflop" and not s.is_terminal:
            a = bot_action(s)
            assert a in legal_actions(s)
            s = apply_action(s, a)


def test_multiway_pot_stops_at_the_flop() -> None:
    from dataclasses import replace

    s = new_hand(S, 3)
    for label in ["raise 2bb", "fold", "fold", "call", "fold", "call"]:  # BB overcalls
        s = apply_action(s, next(a for a in legal_actions(s) if a.label == label))
    assert s.street == "flop" and sum(not f for f in s.folded) == 3
    assert is_over(replace(s, hero=5))  # no multiway postflop solver yet
