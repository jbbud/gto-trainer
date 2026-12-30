"""Check the multiway solver against postflop-solver on a heads-up spot (identical tree).

Solves the same flop with both, then compares strategies and EVs at a few nodes (flop root,
turn and river after checks): range-weighted mean |frequency difference|, aggregate action
frequencies, and EV difference in big blinds.

Run from backend/:  uv run python scripts/validate_mw_solver.py [--iters N] [--buckets B]
"""

from __future__ import annotations

import argparse
import json
import os
import time
from pathlib import Path

from gto.engine import apply_action, legal_actions, new_hand
from gto.solver.client import SolverClient
from gto.solver.mwtree import combo_index, export_hu, range_weights
from gto.solver.spot import player_range, spot_for

CACHE = Path.home() / ".cache/gto-trainer/mwval"
MW_BIN = Path(
    os.environ.get(
        "GTO_MW_SOLVER_BIN", Path.home() / ".cache/gto-trainer/solver-target/release/gto-mw-solver"
    )
)


def spot_state(seed: int, line: list[str]):  # type: ignore[no-untyped-def]
    from gto.preflop_solver.hu import base_settings

    s = new_hand(base_settings(), seed)
    for label in line:
        s = apply_action(s, next(a for a in legal_actions(s) if (a.label or a.type) == label))
    assert s.street == "flop", s.street
    return s


def compare(pf: dict, mw: dict, bb: float) -> dict:  # type: ignore[type-arg]
    hands = [tuple(sorted(h)) for h in pf["hands"]]
    n = len(hands)
    a = len(pf["actions"])
    mwh = {tuple(sorted(h["cards"])): h for h in mw["hands"]}
    wsum = diff = evd = evw = 0.0
    agg_pf = [0.0] * a
    agg_mw = [0.0] * a
    for i, h in enumerate(hands):
        w = pf["weights"][i]
        m = mwh.get(h)
        if w <= 0 or m is None or m["reach"] <= 0:
            continue
        sp = [pf["strategy"][k * n + i] for k in range(a)]
        sm = m["strategy"]
        wsum += w
        diff += w * sum(abs(x - y) for x, y in zip(sp, sm, strict=True)) / 2
        for k in range(a):
            agg_pf[k] += w * sp[k]
            agg_mw[k] += w * sm[k]
        if "ev" in m and m["ev"][0] is not None:
            mw_ev = sum(p * e for p, e in zip(sm, m["ev"], strict=True))
            evd += w * abs(mw_ev - pf["ev"][i]) / bb
            evw += w
    return {
        "actions": [x["label"] if isinstance(x, dict) else x for x in mw["actions"]],
        "freq_pf": [round(x / wsum, 3) for x in agg_pf],
        "freq_mw": [round(x / wsum, 3) for x in agg_mw],
        "mean_abs_diff": round(diff / wsum, 3),
        "ev_diff_bb": round(evd / evw, 3) if evw else None,
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--iters", type=int, default=20000)
    ap.add_argument("--buckets", type=int, default=200)
    ap.add_argument("--seed", type=int, default=11)
    ap.add_argument("--pf-iters", type=int, default=1000)
    ap.add_argument("--no-floor", action="store_true", help="linear CFR instead of CFR+")
    ap.add_argument("--samples", type=int, default=300, help="runouts averaged for flop/turn EVs")
    ap.add_argument("--rivers", type=int, default=0, help="also average river nodes over N runouts")
    ap.add_argument("--resolve", type=int, default=0, help="river nodes from an exact re-solve")
    args = ap.parse_args()
    CACHE.mkdir(parents=True, exist_ok=True)

    s = spot_state(args.seed, ["fold", "fold", "fold", "raise 2.5bb", "fold", "call"])
    spot = spot_for(s)
    tree = export_hu(spot.tree)
    print("board", spot.board, "tree nodes", len(tree["nodes"]))
    # canonical board: ranges are suit-symmetric (class weights), so the real hand's cards are
    # irrelevant here
    board = list(spot.board)
    ranges = [range_weights(player_range(s, spot.oop)), range_weights(player_range(s, spot.ip))]

    pf_path = CACHE / f"pf-{spot.key}.bin"
    with SolverClient() as pf:
        if not pf_path.exists():
            t = time.time()
            r = pf.request(
                "solve",
                spec=spot.spec(),
                out=str(pf_path),
                max_iters=args.pf_iters,
                target_pct=0.3,
                compress=False,
            )
            print(f"postflop-solver: {time.time() - t:.0f}s, expl {r['exploitability_pct']:.2f}%")
        tag = f"{args.iters}-{args.buckets}-{int(not args.no_floor)}-{MW_BIN.parent.parent.name}"
        mw_path = CACHE / f"mw-{spot.key}-{tag}.bin"
        with SolverClient(MW_BIN) as mw:
            if not mw_path.exists():
                t = time.time()
                r = mw.request(
                    "solve",
                    tree=tree,
                    board=board,
                    ranges=ranges,
                    iters=args.iters,
                    buckets=args.buckets,
                    seed=1,
                    floor=not args.no_floor,
                    out=str(mw_path),
                    progress_every=max(1, args.iters // 10),
                    progress=lambda m: print("  mw", m["iter"], f"{m['elapsed']:.0f}s"),
                )
                print(f"mw solver: {time.time() - t:.0f}s, {r['decisions']} decisions")
            bb = 100.0
            # nodes: flop root (OOP), IP after a check, turn and river after checks
            deck = [c for c in range(52) if c not in board]
            turn, river = deck[7], deck[23]
            cases = [
                ("flop OOP", [], None, None),
                ("flop IP vs check", [0], None, None),
                ("turn OOP after x-x", [0, 0], turn, None),
                ("river OOP after x-x, x-x", [0, 0, 0, 0], turn, river),
            ]
            for name, hist, t_, r_ in cases:
                pf_hist = list(hist)
                if t_ is not None:
                    pf_hist = hist[:2] + [t_] + hist[2:4]
                if r_ is not None:
                    pf_hist = pf_hist + [r_]
                q_pf = pf.request("query", path=str(pf_path), history=pf_hist)
                params = {"path": str(mw_path), "history": hist, "samples": args.samples}
                if t_ is not None:
                    params["turn"] = t_
                if r_ is not None:
                    params["river"] = r_
                q_mw = mw.request("ev", **params)
                print(name, json.dumps(compare(q_pf, q_mw, bb)))
            if args.rivers:
                import random

                rng = random.Random(5)
                for name, hist in [
                    ("river OOP x-x,x-x", [0, 0, 0, 0]),
                    ("river IP vs check, x-x,x-x", [0, 0, 0, 0, 0]),
                ]:
                    diffs, evs = [], []
                    for _ in range(args.rivers):
                        t_, r_ = rng.sample(deck, 2)
                        pf_hist = [0, 0, t_, 0, 0, r_] + hist[4:]
                        q_pf = pf.request("query", path=str(pf_path), history=pf_hist)
                        cmd = "resolve" if args.resolve else "ev"
                        q_mw = mw.request(
                            cmd,
                            path=str(mw_path),
                            history=hist,
                            turn=t_,
                            river=r_,
                            iters=args.resolve,
                        )
                        c = compare(q_pf, q_mw, bb)
                        diffs.append(c["mean_abs_diff"])
                        if c["ev_diff_bb"] is not None:
                            evs.append(c["ev_diff_bb"])
                    print(
                        f"{name} over {args.rivers} runouts: mean_abs_diff "
                        f"{sum(diffs) / len(diffs):.3f}, ev_diff_bb {sum(evs) / len(evs):.3f}"
                    )
    _ = combo_index


if __name__ == "__main__":
    main()
