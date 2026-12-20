"""Hand-written rule scenarios. Property tests live in test_engine_properties.py."""

import pytest

from gto.cards import cards_str
from gto.engine import Action, IllegalActionError, apply_action, legal_actions, new_hand
from gto.engine.pots import Pot, award, build_pots
from gto.engine.rules import deal_deck
from tests.helpers import BB, BTN, CO, HJ, SB, UTG, act, settings, summary

S = settings()  # generic menu; chart mode is tested in test_charts.py


def test_blinds_and_first_action() -> None:
    s = new_hand(S, 1)
    assert s.stacks[SB] == 9950 and s.stacks[BB] == 9900
    assert s.current_bet == 100 and s.to_act == UTG and s.pot == 150
    # Limps are off by default: fold, open, all-in.
    assert summary(s) == [("fold", None, None), ("raise", 250, "2.5bb"), ("raise", 10000, "a")]


def test_deal_by_position_from_deck() -> None:
    s = new_hand(S, 12345)
    deck = deal_deck(12345)
    assert s.hole[UTG] == deck[0:2] and s.hole[BB] == deck[10:12]
    assert cards_str(s.hole[UTG]) == ["9d", "7s"]  # pinned by the RNG golden test


def test_walk_to_bb() -> None:
    s = new_hand(S, 1)
    for _ in range(5):
        s = act(s, "fold")
    assert s.is_terminal and s.result is not None and not s.result.showdown
    assert s.final_stacks[BB] == 10050 and s.final_stacks[SB] == 9950


def test_sb_open_and_bb_3bet_in_position() -> None:
    s = new_hand(S, 1)
    for _ in range(4):
        s = act(s, "fold")
    s = act(s, "raise", "3bb")
    assert s.current_bet == 300
    # BB acts after SB postflop -> in position -> 3x
    assert ("raise", 900, "3x") in summary(s)


def test_btn_open_sb_3bet_out_of_position_then_4bet() -> None:
    s = new_hand(S, 1)
    for _ in range(3):
        s = act(s, "fold")
    s = act(s, "raise", "2.5bb")
    s = act(s, "raise", "4x")
    assert s.current_bet == 1000
    s = act(s, "fold")  # BB
    assert ("raise", 2200, "2.2x") in summary(s)  # BTN 4-bet


def test_no_fold_when_check_available() -> None:
    s = new_hand(S, 1)
    for _ in range(3):
        s = act(s, "fold")
    s = act(s, "raise", "2.5bb")
    s = act(s, "fold")
    s = act(s, "call")  # BB
    assert s.street == "flop" and s.to_act == BB
    kinds = [a.type for a in legal_actions(s)]
    assert "fold" not in kinds and kinds[0] == "check"
    # pot 550: 33% -> 181.5 rounds half-up to 182
    assert ("bet", 182, "33%") in summary(s)


def test_incomplete_allin_raise_does_not_reopen() -> None:
    s = new_hand(S, 1, stacks=[10000, 10000, 300, 10000, 10000, 10000])
    s = act(s, "raise", "2.5bb")  # UTG to 250 (full raise of 150)
    s = act(s, "fold")  # HJ
    s = act(s, "raise", "a")  # CO all-in to 300: +50 < 150, incomplete
    assert s.current_bet == 300 and s.min_raise == 150
    assert any(a.type == "raise" for a in legal_actions(s))  # BTN has not acted: may raise
    s = act(s, "call")  # BTN calls 300 and still has chips, so a raise could be answered
    for _ in range(2):
        s = act(s, "fold")  # SB, BB
    assert s.to_act == UTG
    assert [a.type for a in legal_actions(s)] == ["fold", "call"]


def test_cumulative_incomplete_raises_reopen() -> None:
    s = new_hand(S, 1, stacks=[10000, 330, 410, 10000, 10000, 10000])
    s = act(s, "raise", "2.5bb")  # UTG 250, min_raise 150
    s = act(s, "raise", "a")  # HJ 330 (+80)
    s = act(s, "raise", "a")  # CO 410 (+80): UTG now faces +160 >= 150
    s = act(s, "call")  # BTN
    for _ in range(2):
        s = act(s, "fold")
    assert s.to_act == UTG
    assert any(a.type == "raise" for a in legal_actions(s))


def test_allin_preflop_runs_out_to_showdown() -> None:
    s = new_hand(S, 7)
    s = act(s, "raise", "a")
    for _ in range(4):
        s = act(s, "fold")
    s = act(s, "call")  # BB calls all-in
    assert s.is_terminal and s.result is not None and s.result.showdown
    assert len(s.board) == 5 and s.street == "river"
    assert sum(s.final_stacks) == 60000


def test_short_call_creates_side_pot_and_returns_uncalled() -> None:
    s = new_hand(S, 3, stacks=[10000, 10000, 10000, 10000, 10000, 2000])
    s = act(s, "raise", "a")  # UTG 10000
    for _ in range(4):
        s = act(s, "fold")
    s = act(s, "call")  # BB all-in for 2000
    assert s.result is not None
    amounts = [(p.amount, p.eligible) for p in s.result.pots]
    # main pot: 2000 + 2000 + SB's 50; UTG's extra 8000 is returned to UTG alone
    assert amounts == [(4050, (UTG, BB)), (8000, (UTG,))]
    assert s.result.payouts[UTG] >= 8000


def test_limp_setting() -> None:
    s = new_hand(settings(bet_menu={"preflop": {"limp": True}}), 1)
    assert ("call", 100, None) in summary(s)
    for _ in range(4):
        s = act(s, "fold")
    s = act(s, "call")  # SB completes
    assert summary(s)[0] == ("check", None, None)  # BB option


def test_raise_cap() -> None:
    st = settings(bet_menu={"raise_cap": 0})
    s = new_hand(st, 1)
    for _ in range(3):
        s = act(s, "fold")
    s = act(s, "raise", "2.5bb")
    s = act(s, "fold")
    s = act(s, "call")
    s = act(s, "bet", "33%")
    assert [x for x in summary(s) if x[0] == "raise"] == [("raise", 9750, "a")]


def test_allin_threshold_converts_small_stack_bet() -> None:
    st = settings(bet_menu={"allin_threshold_pct": 100})
    s = new_hand(st, 1, stacks=[10000, 10000, 10000, 1000, 10000, 10000])
    for _ in range(3):
        s = act(s, "fold")
    s = act(s, "raise", "2.5bb")  # BTN with 1000
    s = act(s, "fold")
    s = act(s, "call")
    s = act(s, "check")
    # BTN has 750 behind, pot 550. 75% = 413 leaves 337 behind vs pot-if-called 1376: SPR<1
    labels = [x[2] for x in summary(s) if x[0] == "bet"]
    assert labels == ["a"]


def test_illegal_action_rejected() -> None:
    s = new_hand(S, 1)
    with pytest.raises(IllegalActionError):
        apply_action(s, Action("check"))
    with pytest.raises(IllegalActionError):
        apply_action(s, Action("raise", to=300, label="3bb"))


# --- pots ----------------------------------------------------------------------------------


def test_three_way_side_pots() -> None:
    committed = [100, 300, 500, 500, 50, 0]
    folded = [False, False, False, False, True, True]
    pots = build_pots(committed, folded)
    assert pots == [
        Pot(450, (UTG, HJ, CO, BTN)),  # 4*100 + SB's dead 50
        Pot(600, (HJ, CO, BTN)),
        Pot(400, (CO, BTN)),
    ]
    # UTG has the best hand, then HJ, then CO/BTN tie
    results, payouts = award(pots, [9, 8, 5, 5, None, None], 6)
    assert payouts == [450, 600, 200, 200, 0, 0]
    assert sum(payouts) == sum(committed)


def test_odd_chip_goes_left_of_button() -> None:
    pots = [Pot(301, (UTG, BTN, BB))]
    _, payouts = award(pots, [5, None, None, 5, None, 5], 6)
    # postflop order from SB: BB first, then UTG, then BTN
    assert payouts[BB] == 101 and payouts[UTG] == 100 and payouts[BTN] == 100
