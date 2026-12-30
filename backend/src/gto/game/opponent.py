"""The opponent's range at the hero's decision, for study mode (shown before deciding).

Preflop: the last raiser's chart range. Postflop: the opponent's solver range at this node,
as a density grid and hand-strength groups, plus how it compares with the hero's range.
"""

from __future__ import annotations

from typing import Any

from gto.engine import GameState
from gto.game.postflop import PostflopOracle
from gto.game.preflop_grade import raiser_range
from gto.game.ranges import compare_ranges, composition, range_density
from gto.settings import POSITIONS
from gto.solver.spot import permute


def opponent_range(state: GameState, oracle: PostflopOracle | None) -> dict[str, Any] | None:
    p = state.to_act
    if p is None or p != state.hero:
        return None
    if state.street == "preflop":
        pos, rng, width = raiser_range(state)
        if pos is None:
            return None
        return {"street": "preflop", "position": pos, "chart": rng, "width": width}
    if oracle is None:
        return None
    h = oracle.at(state, ev=False)
    if not h.node.opp_hands:
        return None
    board = [permute(c, h.spot.perm) for c in state.board]
    mine = composition(h.node.hands, h.node.weights, board)
    if h.node.others:  # multiway: every opponent still in, in acting order after you
        still = sorted(
            (o for o in h.node.others if not o.folded),
            key=lambda o: (o.seat - p) % len(state.folded),
        )
        opps = []
        for o in still:
            theirs = composition(o.hands, o.weights, board)
            opps.append(
                {
                    "position": POSITIONS[o.seat],
                    "chart_reach": range_density(o.hands, o.weights, board),
                    "buckets": theirs,
                    "comparison": compare_ranges(mine, theirs),
                }
            )
        return {"street": state.street, **opps[0], "opponents": opps}
    opp = h.spot.ip if p == h.spot.oop else h.spot.oop
    theirs = composition(h.node.opp_hands, h.node.opp_weights, board)
    return {
        "street": state.street,
        "position": POSITIONS[opp],
        "chart_reach": range_density(h.node.opp_hands, h.node.opp_weights, board),
        "buckets": theirs,
        "comparison": compare_ranges(mine, theirs),
    }
