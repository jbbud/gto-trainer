"""Determinism, replay, hand codes, and node-keyed bot draws."""

from __future__ import annotations

import copy
import json

import pytest

from gto.engine import (
    GameState,
    apply_action,
    legal_actions,
    new_hand,
    node_key,
    replay,
    state_from_json,
    state_to_json,
)
from gto.engine.serialize import StateFormatError
from gto.handcode import encode_for, resolve_code
from gto.rng import node_draw, rng_for
from gto.settings import POSITIONS
from tests.helpers import BB, BTN, act, settings


def _scripted_play(seed: int) -> list[GameState]:
    """Play a hand where choices come from a test-only seeded chooser (not engine RNG)."""
    s = new_hand(settings(), seed)
    states = [s]
    chooser = rng_for(seed, "test-chooser")
    while not s.is_terminal:
        acts = legal_actions(s)
        s = apply_action(s, acts[chooser.randbelow(len(acts))])
        states.append(s)
    return states


@pytest.mark.parametrize("seed", [0, 1, 42, 2**63 + 12345, 2**64 - 1])
def test_replay_from_seed_is_identical(seed: int) -> None:
    run1 = _scripted_play(seed)
    run2 = _scripted_play(seed)
    assert run1 == run2
    assert [state_to_json(x) for x in run1] == [state_to_json(x) for x in run2]
    final = run1[-1]
    rebuilt = replay(final.settings, seed, [r.action for r in final.history])
    assert rebuilt == final


def test_golden_hand() -> None:
    s = new_hand(settings(), 12345)
    assert POSITIONS[s.hero] == "BTN"
    assert state_to_json(s)["players"][0]["hole"] == ["9d", "7s"]


def test_hand_code_reproduces_deal() -> None:
    cfg = settings(table={"stack": 20_000})
    seed = 987654321987654321
    code = encode_for(seed, cfg)
    original = new_hand(cfg, seed)

    resolved = resolve_code(code, {cfg.hash_bytes(): cfg}.get)
    again = new_hand(resolved.settings, resolved.seed)
    assert again == original

    # Settings row lost: the same cards and hero seat still come back under defaults.
    fallback = resolve_code(code, lambda h: None)
    assert not fallback.settings_found
    f = new_hand(fallback.settings, fallback.seed)
    assert (f.hole, f.hero) == (original.hole, original.hero)
    assert replay(cfg, seed, [], stacks=None).board == original.board


def test_node_draw_survives_different_earlier_hero_action() -> None:
    """Hero (BTN) opens to 2.5bb in one line and 3bb in the other; BB calls in both.

    BB's first flop decision is the same node key in both lines, so the bot draw must be
    identical, even though the pot (the situation) differs.
    """
    cfg = settings(hero={"position": "BTN"}, bet_menu={"preflop": {"open": ["2.5bb", "3bb"]}})
    seed = 2024

    def line(open_size: str) -> GameState:
        s = new_hand(cfg, seed)
        assert s.hero == BTN
        for _ in range(3):
            s = act(s, "fold")
        s = act(s, "raise", open_size)
        s = act(s, "fold")  # SB
        return act(s, "call")  # BB

    a, b = line("2.5bb"), line("3bb")
    assert a.to_act == b.to_act == BB and a.street == b.street == "flop"
    assert a.pot != b.pot
    assert node_key(a) == node_key(b) == ("flop", "BB", 0)
    assert node_draw(seed, node_key(a)) == node_draw(seed, node_key(b))
    # And bot nodes before hero's choice are trivially shared too:
    pre = new_hand(cfg, seed)
    assert node_key(pre) == ("preflop", "UTG", 0)


def test_node_draw_differs_across_nodes_and_salts() -> None:
    draws = {
        node_draw(5, (st, pos, i))
        for st in ("preflop", "flop")
        for pos in POSITIONS
        for i in range(3)
    }
    assert len(draws) == 2 * 6 * 3
    assert node_draw(5, ("flop", "BB", 0), salt=1) != node_draw(5, ("flop", "BB", 0))


def test_tampered_snapshot_rejected() -> None:
    states = _scripted_play(77)
    mid = states[len(states) // 2]
    wire = state_to_json(mid)
    bad = copy.deepcopy(wire)
    bad["players"][0]["stack"] += 1
    with pytest.raises(StateFormatError):
        state_from_json(bad)
    bad = copy.deepcopy(wire)
    bad["settings"]["table"]["stack"] = 5000
    with pytest.raises(StateFormatError):
        state_from_json(bad)  # hash mismatch
    bad = copy.deepcopy(wire)
    bad["format_version"] = 99
    with pytest.raises(StateFormatError):
        state_from_json(bad)


def test_seed_serialized_as_string() -> None:
    s = new_hand(settings(), 2**64 - 1)
    wire = state_to_json(s)
    assert wire["seed"] == str(2**64 - 1)
    assert state_from_json(json.loads(json.dumps(wire))) == s


def test_snapshot_from_older_settings_schema_loads() -> None:
    """Snapshots stored before newer settings fields existed still load and verify."""
    from gto.settings import ScenarioSettings, settings_hash_of

    s = new_hand(ScenarioSettings(), 4242)
    wire = state_to_json(s)
    old = copy.deepcopy(wire)
    for key in ("postflop", "add_allin_threshold_pct", "merging_threshold_pct"):
        old["settings"]["bet_menu"].pop(key)  # fields added in Stage 3
    old["settings_hash"] = settings_hash_of(old["settings"]).hex()
    assert state_from_json(old) == s  # parsed with today's defaults for the missing fields
