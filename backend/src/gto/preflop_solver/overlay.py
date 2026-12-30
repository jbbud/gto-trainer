"""Generate the computed chart overlay: squeeze spots and replies the chart omits.

Writes ``gto/charts/data/<overlay>.json``: chart nodes in Leakproof's own format (history,
actor, line, raises, pot_bb, to_call_bb, actions, classes{reach, strategy}) for
- the SB/BB decisions after an open and a BTN flat, and everything after a squeeze
  (``mw``, four players);
- replies to actions the chart never takes (e.g. a 100bb shove over an open) (``hu``);
- the players behind a 3-bet over an open (cold call / cold 4-bet / shove), and everything
  after until the line is back on the chart (``mw``, up to six players).

Run from backend/:  uv run python -m gto.preflop_solver.overlay
"""

from __future__ import annotations

import json
import time
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import numpy as np

from gto.charts import load_chart_set
from gto.engine import GameState
from gto.preflop_solver import hu, mw
from gto.preflop_solver.equity import CLASSES
from gto.settings import POSITIONS

OVERLAY_ID = "computed-2"
"""computed-1: squeeze spots and omitted replies. computed-2 adds the cold 4-bet spots (and
re-solves the opener's reply to a 3-bet shove with the players behind included). A released
overlay file is never rewritten: change the id."""
MIN_REACH = 1e-3
"""Classes kept at a node: reach above this fraction of the node's largest reach. Relative, so
lines the actor almost never takes still get a strategy (CFR learns one there regardless of the
actor's own reach) for the hero to be graded against after a rare action."""


def _line(s: GameState) -> str:
    parts = []
    for r in s.history:
        if r.street != "preflop" or r.action.type == "fold":
            continue
        label = r.action.label or r.action.type
        parts.append(f"{POSITIONS[r.player]} {label}")
    return ", ".join(parts)


def _node(
    s: GameState,
    history: tuple[int, ...],
    labels: list[str],
    strat: np.ndarray,
    reach: np.ndarray,
    source: str,
) -> dict[str, Any]:
    p = s.to_act
    assert p is not None
    raises = sum(1 for r in s.history if r.street == "preflop" and r.action.type == "raise")
    classes = {}
    top = float(reach.max())
    for i, c in enumerate(CLASSES):
        if reach[i] > MIN_REACH * top or top == 0:
            f = [round(float(x), 4) for x in strat[i]]
            tot = sum(f)
            r = float(f"{float(reach[i]):.4g}")
            classes[c] = {"reach": r, "strategy": [x / tot for x in f]}
    return {
        "line": _line(s),
        "history": list(history),
        "actor": POSITIONS[p],
        "raises": raises,
        "pot_bb": s.pot / 100,
        "to_call_bb": (s.current_bet - s.street_committed[p]) / 100,
        "actions": labels,
        "classes": classes,
        "source": source,
    }


def generate(
    squeeze_iters: int = 1000, hu_iters: int = 1500, cold_iters: int = 1000
) -> dict[str, Any]:
    model_path = Path(__file__).with_name("data") / "realization_model.json"
    model = hu.RealizationModel(**json.loads(model_path.read_text())["model"])
    nodes: dict[tuple[int, ...], dict[str, Any]] = {}
    t0 = time.time()
    # replies the chart omits, from the heads-up subtrees
    for h in hu.calibration_spots():
        tree = hu.build_tree(h)
        sol = hu.solve(tree, model, hu_iters)
        for d in tree.decisions:
            if d.chart is None and len(d.labels) > 1 and d.state is not None:
                nodes[d.history] = _node(
                    d.state,
                    d.history,
                    d.labels,
                    sol.strategy[d.history],
                    sol.reach[d.history],
                    "computed: reply the chart omits",
                )
    print(f"replies: {len(nodes)} nodes ({time.time() - t0:.0f}s)", flush=True)
    for h in mw.squeeze_spots():
        mtree = mw.build_squeeze_tree(h)
        msol = mw.solve(mtree, model, squeeze_iters)
        for md in mtree.decisions:
            if len(md.labels) > 1:
                nodes[md.history] = _node(
                    md.state,
                    md.history,
                    md.labels,
                    msol.strategy[md.history],
                    msol.reach[md.history],
                    "computed: squeeze spot",
                )
        print(
            f"squeeze {h}: {len(mtree.decisions)} decisions ({time.time() - t0:.0f}s)", flush=True
        )
    for h in mw.cold_spots():
        ctree = mw.build_cold_tree(h)
        csol = mw.solve(ctree, model, cold_iters)
        for cd in ctree.decisions:
            if len(cd.labels) > 1:
                nodes[cd.history] = _node(
                    cd.state,
                    cd.history,
                    cd.labels,
                    csol.strategy[cd.history],
                    csol.reach[cd.history],
                    "computed: cold 4-bet spot",
                )
        print(f"cold {h}: {len(ctree.decisions)} decisions ({time.time() - t0:.0f}s)", flush=True)
    base = load_chart_set(hu.BASE_CHART).nodes
    clash = [h for h in nodes if h in base]
    assert not clash, f"computed nodes collide with the chart: {clash[:3]}"
    return {
        "id": OVERLAY_ID,
        "note": (
            "Computed by the trainer's preflop subgame solver (CFR over hand classes, flops "
            "valued by a realization model calibrated against Leakproof). Approximate."
        ),
        "generated_at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "model": asdict(model),
        "iterations": {"squeeze": squeeze_iters, "replies": hu_iters, "cold": cold_iters},
        "nodes": [nodes[k] for k in sorted(nodes)],
    }


def main() -> None:
    data = generate()
    out = Path(__file__).resolve().parents[1] / "charts" / "data" / f"overlay-{OVERLAY_ID}.json"
    if out.exists():
        raise SystemExit(
            f"{out.name} exists; overlays are immutable once released, bump OVERLAY_ID"
        )
    out.write_text(json.dumps(data, separators=(",", ":")) + "\n")
    print(f"wrote {len(data['nodes'])} nodes to {out}")


if __name__ == "__main__":
    main()
