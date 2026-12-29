"""Fit the realization model so our subgame solves reproduce Leakproof's heads-up spots.

Objective: combo-weighted mean absolute difference between our strategy and the chart's at
every chart node of the subgame, with the first decision (facing the open) weighted double.
Fitted on a training subset of the 15 "facing an open" spots and checked on the rest.
Optimizer: Nelder-Mead (no SciPy dependency).
"""

from __future__ import annotations

import json
from collections.abc import Callable, Sequence
from dataclasses import asdict, fields
from pathlib import Path

import numpy as np

from gto.charts import History
from gto.preflop_solver.hu import (
    RealizationModel,
    Tree,
    build_tree,
    calibration_spots,
    compare,
    solve,
)

PARAMS = [f.name for f in fields(RealizationModel)]


def model_from(x: Sequence[float] | np.ndarray) -> RealizationModel:
    return RealizationModel(**dict(zip(PARAMS, (float(v) for v in x), strict=True)))


def spot_loss(tree: Tree, model: RealizationModel, iterations: int) -> float:
    comps = compare(tree, solve(tree, model, iterations))
    w = [2.0 if k == 0 else 1.0 for k in range(len(comps))]
    return float(sum(wi * c.mean_abs_diff for wi, c in zip(w, comps, strict=True)) / sum(w))


def loss(trees: Sequence[Tree], model: RealizationModel, iterations: int) -> float:
    return float(np.mean([spot_loss(t, model, iterations) for t in trees]))


def nelder_mead(
    f: Callable[[np.ndarray], float],
    x0: np.ndarray,
    step: float,
    iters: int,
    log: Callable[[int, float, np.ndarray], None] | None = None,
) -> tuple[np.ndarray, float]:
    n = len(x0)
    pts = [x0] + [x0 + step * np.eye(n)[i] for i in range(n)]
    vals = [f(p) for p in pts]
    for it in range(iters):
        order = np.argsort(vals)
        pts = [pts[i] for i in order]
        vals = [vals[i] for i in order]
        if log:
            log(it, vals[0], pts[0])
        centroid = np.mean(pts[:-1], axis=0)
        xr = centroid + (centroid - pts[-1])
        fr = f(xr)
        if fr < vals[0]:
            xe = centroid + 2 * (centroid - pts[-1])
            fe = f(xe)
            pts[-1], vals[-1] = (xe, fe) if fe < fr else (xr, fr)
        elif fr < vals[-2]:
            pts[-1], vals[-1] = xr, fr
        else:
            xc = centroid + 0.5 * (pts[-1] - centroid)
            fc = f(xc)
            if fc < vals[-1]:
                pts[-1], vals[-1] = xc, fc
            else:
                for i in range(1, n + 1):
                    pts[i] = pts[0] + 0.5 * (pts[i] - pts[0])
                    vals[i] = f(pts[i])
    best = int(np.argmin(vals))
    return pts[best], vals[best]


def split(spots: list[History]) -> tuple[list[History], list[History]]:
    """Deterministic split: every third spot is held out."""
    return [h for i, h in enumerate(spots) if i % 3 != 2], [
        h for i, h in enumerate(spots) if i % 3 == 2
    ]


def main(iters: int = 60, solve_iters: int = 400) -> None:
    train_h, test_h = split(calibration_spots())
    train = [build_tree(h) for h in train_h]
    test = [build_tree(h) for h in test_h]
    prev = Path(__file__).with_name("data") / "realization_model.json"
    start = json.loads(prev.read_text())["model"] if prev.exists() else {}
    x0 = np.array([start.get(p, getattr(RealizationModel(), p)) for p in PARAMS])

    def f(x: np.ndarray) -> float:
        if not 0 <= x[PARAMS.index("big_pot_scale")] <= 1.5:  # must stay sensible
            return 9.0
        return loss(train, model_from(x), solve_iters)

    base_train, base_test = f(x0), loss(test, model_from(x0), solve_iters)
    print(f"start: train {base_train:.3f}  test {base_test:.3f}", flush=True)
    best, val = nelder_mead(
        f,
        x0,
        0.15,
        iters,
        lambda it, v, x: print(
            f"iter {it:3d} train {v:.3f}  {np.round(x, 3).tolist()}", flush=True
        ),
    )
    model = model_from(best)
    test_loss = loss(test, model, solve_iters)
    print(f"done: train {val:.3f}  test {test_loss:.3f}  model {asdict(model)}", flush=True)
    out = Path(__file__).with_name("data") / "realization_model.json"
    out.write_text(
        json.dumps(
            {
                "model": asdict(model),
                "train_loss": val,
                "test_loss": test_loss,
                "start_train_loss": base_train,
                "start_test_loss": base_test,
                "train_spots": [list(h) for h in train_h],
                "test_spots": [list(h) for h in test_h],
            },
            indent=1,
        )
        + "\n"
    )


if __name__ == "__main__":
    main()
