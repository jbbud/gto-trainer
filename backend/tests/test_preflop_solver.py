"""Preflop subgame solver: equity table, trees, and agreement with Leakproof."""

from __future__ import annotations

import json
from importlib import resources

import numpy as np

from gto.preflop_solver.equity import COMBO_COUNT, INDEX, load
from gto.preflop_solver.hu import RealizationModel, Terminal, build_tree, compare, solve


def _model() -> RealizationModel:
    raw = resources.files("gto.preflop_solver.data").joinpath("realization_model.json").read_text()
    return RealizationModel(**json.loads(raw)["model"])


def test_equity_table() -> None:
    E, W = load()
    assert E.shape == W.shape == (169, 169)
    assert np.allclose(E + E.T, 1.0)
    assert abs(E[INDEX["AA"], INDEX["KK"]] - 0.82) < 0.02
    assert abs(E[INDEX["AKo"], INDEX["QQ"]] - 0.43) < 0.02
    assert W.sum() == 1326 * 1225  # every pair of disjoint combos
    assert np.allclose(W.sum(axis=1), COMBO_COUNT * 1225)


def test_tree_has_no_forced_folds_for_involved_players() -> None:
    t = build_tree((0, 0, 0, 1, 0))  # BB facing a BTN open
    for d in t.decisions:
        assert len(d.labels) >= 2, d.history  # every decision is a real choice
    shove = t.root.children[t.root.labels.index("allin")]
    assert not isinstance(shove, Terminal)  # the BTN may call a BB shove


def test_calibrated_solves_match_leakproof() -> None:
    m = _model()
    # raise-or-fold spot: near exact
    t = build_tree((0, 0, 0, 1))  # SB facing a BTN open
    root = compare(t, solve(t, m, 800))[0]
    assert root.class_agreement > 0.9
    assert max(abs(a - b) for a, b in zip(root.ours, root.chart, strict=True)) < 0.05
    # calling spot: the hardest case for the realization model
    t = build_tree((0, 0, 0, 1, 0))  # BB facing a BTN open
    root = compare(t, solve(t, m, 800))[0]
    assert root.class_agreement > 0.7
    assert max(abs(a - b) for a, b in zip(root.ours, root.chart, strict=True)) < 0.12


def test_overlay_nodes_are_complete() -> None:
    from gto.charts import DEFAULT_CHART, load_chart_set

    nodes = [n for n in load_chart_set(DEFAULT_CHART).nodes.values() if n.computed]
    assert nodes
    for n in nodes:
        assert n.strategy, f"no classes at {n.line}"  # every line keeps a strategy to grade by
        assert n.actions[0] == "fold" and len(n.actions) > 1


def test_cold_trees_stop_at_the_chart() -> None:
    from gto.charts import load_chart_set
    from gto.preflop_solver import mw
    from gto.preflop_solver.hu import BASE_CHART

    base = load_chart_set(BASE_CHART).nodes
    spots = mw.cold_spots()
    assert len(spots) == 20
    for h in spots:
        tree = mw.build_cold_tree(h)
        assert all(d.history not in base for d in tree.decisions)
        assert all(len(d.labels) > 1 for d in tree.decisions)  # nobody is forced out
