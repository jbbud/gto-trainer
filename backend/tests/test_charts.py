"""Chart set loading and the chart-driven preflop tree."""

from __future__ import annotations

from collections import Counter

from gto.cards import parse_cards
from gto.charts import ALL_CLASSES, DEFAULT_CHART, class_combo_count, hand_class, load_chart_set
from gto.engine import GameState, apply_action, legal_actions, new_hand
from gto.engine.preflop_tree import chart_history, current_node
from gto.settings import ScenarioSettings


def test_chart_loads_and_is_normalized() -> None:
    cs = load_chart_set(DEFAULT_CHART)
    assert len(cs.nodes) == 78
    for node in cs.nodes.values():
        assert node.actions[0] == "fold"
        for freqs in node.strategy.values():
            assert len(freqs) == len(node.actions)
            assert abs(sum(freqs) - 1) < 1e-12
    root = cs.node(())
    assert root is not None and root.actor == "UTG" and len(root.strategy) == 169


def test_hand_class_and_grid() -> None:
    assert hand_class(*parse_cards(["Ks", "As"])) == "AKs"
    assert hand_class(*parse_cards(["Kd", "As"])) == "AKo"
    assert hand_class(*parse_cards(["7d", "7s"])) == "77"
    assert len(ALL_CLASSES) == 169 == len(set(ALL_CLASSES))
    assert ALL_CLASSES[:3] == ("AA", "AKs", "AQs") and ALL_CLASSES[13] == "AKo"
    assert sum(class_combo_count(c) for c in ALL_CLASSES) == 1326


def _walk(state: GameState, seen: set[tuple[int, ...]], ends: Counter[str]) -> None:
    if state.street != "preflop" or state.is_terminal:
        live = sum(not f for f in state.folded)
        assert live <= 2, f"{live} players continue after preflop: {chart_history(state)}"
        ends[
            "showdown"
            if state.is_terminal and state.result and state.result.showdown
            else "folds"
            if state.is_terminal
            else "flop"
        ] += 1
        return
    node = current_node(state)
    if node is not None:
        seen.add(node.history)
    for a in legal_actions(state):
        _walk(apply_action(state, a), seen, ends)


def test_exhaustive_tree_walk_matches_chart_and_stays_heads_up() -> None:
    """Every preflop line the chart allows, played through the engine."""
    seen: set[tuple[int, ...]] = set()
    ends: Counter[str] = Counter()
    _walk(new_hand(ScenarioSettings(), 1), seen, ends)
    assert seen == set(load_chart_set(DEFAULT_CHART).nodes), "some chart nodes unreachable"
    assert ends["flop"] and ends["showdown"] and ends["folds"]


def test_forced_fold_for_third_player() -> None:
    s = new_hand(ScenarioSettings(), 3)
    for label in ["raise 2bb", "fold", "fold", "call"]:  # UTG opens, HJ/CO fold, BTN calls
        s = apply_action(s, next(a for a in legal_actions(s) if a.label == label))
    # SB and BB: the chart follows only heads-up lines, so they may only fold
    assert current_node(s) is None
    assert [a.type for a in legal_actions(s)] == ["fold"]
