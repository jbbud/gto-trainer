"""The Python action-tree port must match postflop-solver's own tree exactly.

Needs the built solver binary (``cd solver && cargo build --release``); skipped otherwise.
"""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path
from typing import Any

import pytest

from gto.solver.tree import Node, SAction, TreeCfg, actions, deal, root, step

BIN = Path(
    os.environ.get(
        "GTO_SOLVER_BIN",
        Path.home() / ".cache/gto-trainer/solver-target/release/gto-solver",
    )
)
pytestmark = pytest.mark.skipif(not BIN.exists(), reason="solver binary not built")


def _rust_trees(cfgs: list[TreeCfg]) -> list[dict[str, Any]]:
    lines = "".join(
        json.dumps({"id": i, "cmd": "tree", "config": c.to_json()}) + "\n"
        for i, c in enumerate(cfgs)
    )
    out = subprocess.run([str(BIN)], input=lines, capture_output=True, text=True, check=True)
    resp = [json.loads(line) for line in out.stdout.splitlines()]
    assert all(r["ok"] for r in resp), resp
    return [r["tree"] for r in sorted(resp, key=lambda r: r["id"])]


def _skip_chance(node: Node) -> Node:
    while node.chance:
        node = deal(node)
    return node


def _py_tree(cfg: TreeCfg, node: Node) -> dict[str, Any]:
    """Same shape as the Rust dump: an all-in runout is terminal, chance wraps the next
    decision node."""
    if _skip_chance(node).terminal:
        return {"node": "terminal"}
    if node.chance:
        return {"node": "chance", "child": _py_tree(cfg, _skip_chance(node))}
    acts = actions(cfg, node)
    return {
        "node": "player",
        "player": node.player,
        "actions": [_json(a) for a in acts],
        "children": [_py_tree(cfg, step(cfg, node, a)) for a in acts],
    }


def _json(a: SAction) -> dict[str, Any]:
    return (
        {"kind": a.kind}
        if a.kind in ("fold", "check", "call")
        else {"kind": a.kind, "amount": a.amount}
    )


def _cfg(pot: int, stack: int, **kw: Any) -> TreeCfg:
    base: dict[str, Any] = dict(
        flop_bet="33%, 75%",
        flop_raise="3x",
        turn_bet="50%, 100%",
        turn_raise="3x",
        river_bet="50%, 100%",
        river_raise="3x",
    )
    base.update(kw)
    return TreeCfg(starting_pot=pot, effective_stack=stack, **base)


CONFIGS = [
    _cfg(550, 9750),  # BTN vs BB single-raised pot, default menu
    _cfg(450, 9800),  # UTG 2bb open vs BB
    _cfg(2350, 8800),  # 3-bet pot
    _cfg(4850, 7550, merging_threshold=0.0),
    _cfg(9050, 5500),  # 4-bet pot: low SPR exercises forced all-ins
    _cfg(551, 9751, add_allin_threshold=0.0, force_allin_threshold=0.0),
    _cfg(
        600,
        1000,
        flop_bet="25%, 50%, 100%, a",
        flop_raise="2.5x, 60%",
        turn_bet="33%, 66%",
        turn_raise="2x",
        river_bet="75%, 150%",
        river_raise="2x, a",
    ),
    _cfg(333, 777, merging_threshold=0.3, force_allin_threshold=0.3),
]


def test_python_tree_matches_solver_tree() -> None:
    for cfg, rust in zip(CONFIGS, _rust_trees(CONFIGS), strict=True):
        assert _py_tree(cfg, root(cfg)) == rust, cfg
