import json
import random

import pytest
import treys
from hypothesis import given
from hypothesis import strategies as st
from pydantic import ValidationError

from gto.cards import DECK, card_str
from gto.evaluator import evaluate, hand_type
from gto.handcode import HandCodeError, decode, encode, encode_for, resolve_code
from gto.rng import SEED_MAX
from gto.settings import ScenarioSettings, UserPrefs

# --- settings ------------------------------------------------------------------------------


def test_default_settings_roundtrip_and_hash_stable() -> None:
    s = ScenarioSettings()
    obj = json.loads(s.canonical_json())
    assert obj["bet_menu"]["flop"]["raise"] == ["3x"]  # alias used on the wire
    s2 = ScenarioSettings.from_json_obj(obj)
    assert s2 == s and s2.hash_bytes() == s.hash_bytes()


def test_golden_default_settings_hash() -> None:
    # Pins the canonical form of default settings. Changing defaults changes this on purpose;
    # old hands keep their own stored settings so they still resolve.
    assert (
        ScenarioSettings().hash_hex() == "81211123b4e357bf"
    )  # multiway on (heads_up_postflop false)


def test_hash_changes_with_hashed_fields_only() -> None:
    base = ScenarioSettings()
    deeper = ScenarioSettings.model_validate(
        {"table": {"stack": 20_000}, "bet_menu": {"preflop": {"chart": None}}}
    )
    assert base.hash_bytes() != deeper.hash_bytes()
    # UserPrefs are a separate object and never feed the hash.
    assert UserPrefs(feedback_mode="review") != UserPrefs()


@pytest.mark.parametrize(
    "patch",
    [
        {"bots": {"deviation": 30}},
        {"bots": {"noise_mode": "persistent"}},
        {"scenario": {"action_line": "BTN open"}},
        {"scenario": {"stack_depth_bb": 50}},
        {"scenario": {"rake": {"pct_bp": 500}}},
        {"scenario": {"board_filter": {"monotone": True}}},
        {"bet_menu": {"flop": {"bet": ["33"]}}},
        {"bet_menu": {"flop": {"bet": ["1x"]}}},
        {"table": {"players": 9}},
        {"table": {"sb": 200}},
        {"unknown": 1},
    ],
)
def test_invalid_or_unimplemented_settings_rejected(patch: dict) -> None:
    with pytest.raises(ValidationError):
        ScenarioSettings.model_validate(patch)


# --- hand codes ----------------------------------------------------------------------------


@given(st.integers(0, SEED_MAX), st.binary(min_size=8, max_size=8))
def test_code_roundtrip(seed: int, h: bytes) -> None:
    code = encode(seed, h)
    assert len(code.replace("-", "")) == 31
    hc = decode(code)
    assert (hc.seed, hc.settings_hash) == (seed, h)
    assert decode(code.lower()).seed == seed


def test_code_tolerates_lookalikes_and_rejects_typos() -> None:
    code = encode(123456789, b"\x00" * 8)
    assert decode(code.replace("1", "l").replace("0", "o")).seed == 123456789
    chars = list(code)
    i = len(chars) - 1
    chars[i] = "Z" if chars[i] != "Z" else "Y"
    with pytest.raises(HandCodeError):
        decode("".join(chars))
    with pytest.raises(HandCodeError):
        decode(code[:-1])
    with pytest.raises(HandCodeError):
        decode(code[:-1] + "U")


def test_resolve_code_lookup_and_fallback() -> None:
    s = ScenarioSettings.model_validate(
        {"table": {"stack": 15_000}, "bet_menu": {"preflop": {"chart": None}}}
    )
    code = encode_for(42, s)
    store = {s.hash_bytes(): s}
    r = resolve_code(code, store.get)
    assert r.settings_found and r.settings == s and r.seed == 42
    r2 = resolve_code(code, lambda h: None)
    assert not r2.settings_found and r2.seed == 42 and r2.settings == ScenarioSettings()


# --- evaluator -----------------------------------------------------------------------------


def _t(c: int) -> int:
    return treys.Card.new(card_str(c))


def test_evaluator_matches_treys_ordering() -> None:
    rng = random.Random(0)  # test-local RNG, only to pick sample hands
    ev = treys.Evaluator()
    for _ in range(3000):
        cards = rng.sample(DECK, 9)
        board, a, b = cards[:5], cards[5:7], cards[7:9]
        ours = (evaluate(board + a) > evaluate(board + b)) - (
            evaluate(board + a) < evaluate(board + b)
        )
        # treys: lower is better
        ta = ev.evaluate([_t(c) for c in a], [_t(c) for c in board])
        tb = ev.evaluate([_t(c) for c in b], [_t(c) for c in board])
        theirs = (ta < tb) - (ta > tb)
        assert ours == theirs, (board, a, b)


def test_hand_types() -> None:
    from gto.cards import parse_cards

    assert hand_type(evaluate(parse_cards(["As", "Ks", "Qs", "Js", "Ts"]))) == "Straight Flush"
    assert hand_type(evaluate(parse_cards(["As", "2d", "3c", "4h", "5s"]))) == "Straight"
    with pytest.raises(ValueError):
        evaluate(parse_cards(["As", "As", "3c", "4h", "5s"]))
