"""Multiway solver trees (gto.solver.mwtree): the N-player builder against the exact heads-up
port, and structural invariants the Rust solver relies on."""

from __future__ import annotations

from typing import Any

import pytest

from gto.solver.mwtree import build_mw, combo_index, export_hu, range_weights
from gto.solver.tree import TreeCfg


def _cfg(pot: int, stack: int, **kw: Any) -> TreeCfg:
    base: dict[str, Any] = dict(
        flop_bet="33%, 75%",
        flop_raise="3x",
        turn_bet="66%",
        turn_raise="3x",
        river_bet="75%",
        river_raise="3x",
        add_allin_threshold=1.5,
        force_allin_threshold=0.15,
        merging_threshold=0.1,
    )
    base.update(kw)
    return TreeCfg(starting_pot=pot, effective_stack=stack, **base)


@pytest.mark.parametrize(
    "cfg",
    [
        _cfg(550, 9750),
        _cfg(2350, 8800),
        _cfg(9050, 5500),
        _cfg(600, 1000, flop_bet="25%, a", turn_raise="60%"),
    ],
)
def test_two_players_uncapped_is_postflop_solvers_tree(cfg: TreeCfg) -> None:
    assert build_mw(cfg, 2, raise_cap=None) == export_hu(cfg)


def _check(tree: dict[str, Any]) -> None:
    nodes = tree["nodes"]
    n = tree["players"]
    end = [0] * len(nodes)
    for i in range(len(nodes) - 1, -1, -1):
        nxt = i + 1
        for c in nodes[i].get("c", []):
            assert c == nxt, f"node {i}: subtrees must be contiguous preorder"
            nxt = end[c]
        end[i] = nxt
    assert end[0] == len(nodes)
    for node in nodes:
        if node["k"] == "s":
            # equal stacks: everyone still in has put in the same (no side pots)
            assert len({node["x"][p] for p in node["l"]}) == 1
        if node["k"] == "f":
            assert 0 <= node["w"] < n
        if node["k"] == "d":
            assert len(node["a"]) == len(node["c"]) >= 2


@pytest.mark.parametrize("players", [3, 4])
def test_multiway_trees_are_well_formed(players: int) -> None:
    cfg = _cfg(650, 9800, flop_bet="33%")
    tree = build_mw(cfg, players, raise_cap=(2, 1, 1))
    _check(tree)
    root = tree["nodes"][0]
    assert root["p"] == 0 and root["a"][0] == "check"
    # after a bet and a raise on the flop, the cap leaves fold / call only
    bet = tree["nodes"][root["c"][1]]
    rai = tree["nodes"][bet["c"][2]]
    assert rai["a"] == ["fold", "call"]


def test_range_weights() -> None:
    w = range_weights({"AA": 1.0, "AKs": 0.5, "72o": 0.25})
    assert sum(1 for x in w if x == 1.0) == 6
    assert sum(1 for x in w if x == 0.5) == 4
    assert sum(1 for x in w if x == 0.25) == 12
    assert combo_index(0, 1) == 0 and combo_index(50, 51) == 1325
