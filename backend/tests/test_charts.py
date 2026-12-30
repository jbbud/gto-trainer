"""Chart set loading and the chart-driven preflop tree."""

from __future__ import annotations

from collections import Counter

from gto.cards import parse_cards
from gto.charts import ALL_CLASSES, DEFAULT_CHART, class_combo_count, hand_class, load_chart_set
from gto.engine import GameState, apply_action, legal_actions, new_hand
from gto.engine.preflop_tree import current_node
from gto.settings import ScenarioSettings

BASE_CHART = "leakproof-6max-100bb-norake-1.0.0"


def test_chart_loads_and_is_normalized() -> None:
    assert len(load_chart_set(BASE_CHART).nodes) == 78
    assert len(load_chart_set(BASE_CHART + "+computed-1").nodes) == 78 + 641  # released: frozen
    cs = load_chart_set(DEFAULT_CHART)
    assert len(cs.nodes) > 78
    base = load_chart_set(BASE_CHART).nodes
    for h, node in cs.nodes.items():
        assert node.computed == (h not in base)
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


def _walk(
    state: GameState, seen: set[tuple[int, ...]], ends: Counter[str], forced: Counter[str]
) -> None:
    if state.street != "preflop" or state.is_terminal:
        live = sum(not f for f in state.folded)
        ends[f"{live}-way"] += 1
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
    acts = legal_actions(state)
    if len(acts) == 1:
        raises = sum(1 for r in state.history if r.action.type == "raise")
        forced["cold 4-bet" if raises >= 2 else "other"] += 1
    for a in acts:
        _walk(apply_action(state, a), seen, ends, forced)


def test_exhaustive_tree_walk_matches_chart() -> None:
    """Every preflop line the chart allows, played through the engine."""
    seen: set[tuple[int, ...]] = set()
    ends: Counter[str] = Counter()
    forced: Counter[str] = Counter()
    _walk(new_hand(ScenarioSettings(), 1), seen, ends, forced)
    assert seen == set(load_chart_set(DEFAULT_CHART).nodes), "some chart nodes unreachable"
    assert ends["flop"] and ends["showdown"] and ends["folds"]
    assert ends["3-way"] and ends["4-way"]  # squeeze-spot overcalls see a (multiway) flop
    # the overlay covers replies the chart omits, squeeze and cold 4-bet spots: no forced folds
    assert not forced, forced


def test_squeeze_spot_is_playable() -> None:
    s = new_hand(ScenarioSettings(), 3)
    for label in ["raise 2bb", "fold", "fold", "call"]:  # UTG opens, HJ/CO fold, BTN calls
        s = apply_action(s, next(a for a in legal_actions(s) if a.label == label))
    node = current_node(s)
    assert node is not None and node.computed and node.actor == "SB"
    assert [a.label for a in legal_actions(s)] == ["fold", "call", "raise 11bb", "allin"]


def test_cold_four_bet_spot_is_playable() -> None:
    s = new_hand(ScenarioSettings(), 3)
    for label in ["raise 2bb", "fold", "fold", "raise 6bb"]:  # UTG opens, BTN 3-bets
        s = apply_action(s, next(a for a in legal_actions(s) if a.label == label))
    node = current_node(s)
    assert node is not None and node.computed and node.actor == "SB"
    assert [a.label for a in legal_actions(s)] == ["fold", "call", "raise 16bb", "allin"]
    s = apply_action(s, legal_actions(s)[0])  # SB folds; BB folds too: back on the chart
    s = apply_action(s, legal_actions(s)[0])
    node = current_node(s)
    assert node is not None and not node.computed and node.actor == "UTG"


def test_forced_fold_without_overlay() -> None:
    from gto.preflop_solver.hu import base_settings

    s = new_hand(base_settings(), 3)
    for label in ["raise 2bb", "fold", "fold", "call"]:  # UTG opens, BTN calls
        s = apply_action(s, next(a for a in legal_actions(s) if a.label == label))
    assert current_node(s) is None and [a.type for a in legal_actions(s)] == ["fold"]
