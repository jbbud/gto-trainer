"""Property tests: random hands driven by Hypothesis choosing among legal actions."""

from __future__ import annotations

import json

from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from gto.engine import GameState, apply_action, legal_actions, new_hand
from gto.engine.serialize import state_from_json, state_to_json
from gto.engine.state import N_PLAYERS
from gto.rng import SEED_MAX
from gto.settings import ScenarioSettings

MAX_STEPS = 200


@st.composite
def scenario_settings(draw: st.DrawFn) -> ScenarioSettings:
    return ScenarioSettings.model_validate(
        {
            "table": {"ante": draw(st.sampled_from([0, 0, 10]))},
            "bet_menu": {
                "preflop": {"limp": draw(st.booleans()), "chart": None},
                "postflop": "menu",
                "raise_cap": draw(st.sampled_from([None, 0, 1, 2])),
                "allin_threshold_pct": draw(st.sampled_from([None, 20, 67])),
            },
        }
    )


stacks_st = st.one_of(
    st.none(),
    # Wide, unequal stacks so side pots and incomplete all-ins show up often.
    st.lists(st.integers(min_value=1, max_value=30_000), min_size=6, max_size=6),
    st.lists(st.sampled_from([120, 400, 1_000, 2_500, 10_000]), min_size=6, max_size=6),
)


def check_invariants(s: GameState) -> None:
    total = sum(s.starting_stacks)
    assert all(x >= 0 for x in s.stacks)
    assert sum(s.stacks) + sum(s.committed) == total
    assert all(sc <= c for sc, c in zip(s.street_committed, s.committed, strict=True))
    assert s.current_bet == max(s.street_committed)
    assert len(s.board) == {"preflop": 0, "flop": 3, "turn": 4, "river": 5}[s.street]
    dealt = [c for h in s.hole for c in h] + list(s.board)
    assert len(set(dealt)) == len(dealt)

    if s.result is not None:
        assert s.to_act is None
        r = s.result
        assert sum(r.payouts) == sum(s.committed)
        assert sum(s.final_stacks) == total
        live = [i for i in range(N_PLAYERS) if not s.folded[i]]
        for i in range(N_PLAYERS):
            cap = sum(min(c, s.committed[i]) for c in s.committed)
            if s.folded[i]:
                assert r.payouts[i] == 0
            assert r.payouts[i] <= cap
        for pot in r.pots:
            assert set(pot.winners) <= set(pot.eligible) <= set(live)
            assert sum(pot.shares) == pot.amount
            assert max(pot.shares) - min(pot.shares) <= 1
        if not r.showdown:
            assert len(live) == 1 and r.payouts[live[0]] == sum(s.committed)
        else:
            strengths = {i: r.strengths[i] for i in live}
            best = max(v for v in strengths.values() if v is not None)
            winners = [i for i, v in strengths.items() if v == best]
            if len(winners) == 1:  # a unique best hand wins everything it can be paid
                w = winners[0]
                assert r.payouts[w] == sum(min(c, s.committed[w]) for c in s.committed)
        return

    p = s.to_act
    assert p is not None and not s.folded[p] and s.stacks[p] > 0
    if (
        s.settings.bet_menu.postflop == "solver"
        and s.street != "preflop"
        and sum(not f for f in s.folded) > 2
    ):
        return  # multiway flop: no solver tree to take actions from (the game stops here)
    acts = legal_actions(s)
    assert acts, "a player to act must have a legal action"
    kinds = [a.type for a in acts]
    order = {"fold": 0, "check": 1, "call": 2, "bet": 3, "raise": 3}
    assert kinds == sorted(kinds, key=order.__getitem__)
    assert not ("fold" in kinds and "check" in kinds)
    sc, max_to = s.street_committed[p], s.street_committed[p] + s.stacks[p]
    aggressive = [a for a in acts if a.type in ("bet", "raise")]
    tos = [a.to for a in aggressive]
    assert tos == sorted(set(tos)), "raise amounts must be unique and ascending"
    for a in aggressive:
        assert a.to is not None and a.label is not None
        assert s.current_bet < a.to <= max_to
        is_allin_label = a.label in ("a", "allin") or a.label.startswith("allin ")
        if a.to < max_to:
            assert a.to >= s.current_bet + s.min_raise
            assert not is_allin_label
        else:
            assert is_allin_label
        assert (a.type == "bet") == (s.current_bet == 0)
    for a in acts:
        if a.type == "call":
            assert a.to == min(s.current_bet, max_to) and a.to > sc


@settings(
    max_examples=300,
    deadline=None,
    suppress_health_check=[HealthCheck.too_slow],
)
@given(
    seed=st.integers(0, SEED_MAX),
    cfg=scenario_settings(),
    stacks=stacks_st,
    data=st.data(),
)
def test_random_hands_keep_invariants(
    seed: int, cfg: ScenarioSettings, stacks: list[int] | None, data: st.DataObject
) -> None:
    if stacks is not None and any(x <= 0 for x in stacks):
        return
    s = new_hand(cfg, seed, stacks=stacks)
    check_invariants(s)
    for _ in range(MAX_STEPS):
        if s.is_terminal:
            break
        acts = legal_actions(s)
        a = acts[data.draw(st.integers(0, len(acts) - 1), label="action index")]
        s = apply_action(s, a)
        check_invariants(s)
    assert s.is_terminal, "hand did not terminate"


@settings(max_examples=60, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(seed=st.integers(0, SEED_MAX), stacks=stacks_st, data=st.data())
def test_json_roundtrip_at_every_decision_point(
    seed: int, stacks: list[int] | None, data: st.DataObject
) -> None:
    generic = ScenarioSettings.model_validate(
        {"bet_menu": {"preflop": {"chart": None}, "postflop": "menu"}}
    )
    s = new_hand(generic, seed, stacks=stacks)
    while True:
        wire = json.loads(json.dumps(state_to_json(s)))
        assert state_from_json(wire) == s
        if s.is_terminal:
            break
        acts = legal_actions(s)
        s = apply_action(s, acts[data.draw(st.integers(0, len(acts) - 1))])


@settings(max_examples=200, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(seed=st.integers(0, SEED_MAX), data=st.data())
def test_chart_mode_random_hands_keep_invariants(seed: int, data: st.DataObject) -> None:
    """Default settings (chart preflop, solver tree postflop), played to the end, or to the flop
    of a multiway pot (no multiway postflop solver yet, so the game stops there)."""
    s = new_hand(ScenarioSettings(), seed)
    check_invariants(s)
    for _ in range(MAX_STEPS):
        if s.is_terminal:
            break
        if s.street != "preflop" and sum(not f for f in s.folded) > 2:
            assert s.street == "flop" and sum(not f for f in s.folded) <= 4
            break
        acts = legal_actions(s)
        s = apply_action(s, acts[data.draw(st.integers(0, len(acts) - 1))])
        check_invariants(s)
    assert s.is_terminal or (s.street == "flop" and sum(not f for f in s.folded) > 2)
    wire = json.loads(json.dumps(state_to_json(s)))
    assert state_from_json(wire) == s
