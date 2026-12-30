"""Describe a heads-up flop spot for the solver and key it for the solution library.

Ranges come from the preflop chart: each player's range is every hand class weighted by the
chart's reach of their last preflop decision times the frequency of the action they took.
Boards are canonicalized by suit permutation (ranges are suit-symmetric), so one solve serves
up to 24 equivalent flops; cards are mapped through the permutation when querying.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from itertools import permutations

from gto.cards import Card, card_str, make_card, rank_of, suit_of
from gto.charts import load_chart_set
from gto.engine.postflop_tree import is_multiway, mw_spot_tree, spot_tree
from gto.engine.preflop_tree import chart_history
from gto.engine.serialize import action_to_json
from gto.engine.state import GameState
from gto.settings import POSITIONS
from gto.solver.mwtree import MULTIWAY_CAP
from gto.solver.tree import TreeCfg

SPOT_VERSION = 1
"""Bump when anything that changes a solution's meaning changes (ranges, tree port...)."""
MW_SPOT_VERSION = 1
"""The same for multiway spots (multiway solver, menu, iterations, range pruning)."""
MW_MIN_WEIGHT = 0.01
"""Multiway ranges drop hand classes played less than 1% of the time: the computed preflop
nodes give tiny weights to almost every class, which would multiply the solve time."""
MW_ITERS = 20_000
MW_BUCKETS = 200

SuitPerm = tuple[int, int, int, int]


def permute(card: Card, perm: SuitPerm) -> Card:
    return make_card(rank_of(card), perm[suit_of(card)])


def canonical_flop(flop: tuple[Card, ...]) -> tuple[tuple[Card, ...], SuitPerm]:
    """(canonical sorted flop, permutation mapping real suits -> canonical suits)."""
    best: tuple[tuple[Card, ...], SuitPerm] | None = None
    for p in permutations(range(4)):
        perm: SuitPerm = (p[0], p[1], p[2], p[3])
        cand = tuple(sorted((permute(c, perm) for c in flop), reverse=True))
        if best is None or cand < best[0]:
            best = (cand, perm)
    assert best is not None
    return best


def player_range(state: GameState, player: int) -> dict[str, float]:
    """Hand class -> weight for ``player`` given the preflop line in ``state``."""
    cid = state.settings.bet_menu.preflop.chart
    if cid is None:
        raise ValueError("spot ranges need a preflop chart")
    cs = load_chart_set(cid)
    hist = chart_history(state)
    pos = POSITIONS[player]
    last: tuple[dict[str, tuple[float, ...]], dict[str, float], int] | None = None
    for k in range(len(hist)):
        node = cs.node(hist[:k])
        if node is not None and node.actor == pos:
            last = (node.strategy, node.reach, hist[k])
    if last is None:
        raise ValueError(f"{pos} made no chart decision preflop")
    strat, reach, idx = last
    return {c: reach[c] * f[idx] for c, f in strat.items() if reach[c] * f[idx] > 1e-9}


def parse_range(text: str) -> dict[str, float]:
    """Inverse of ``range_string``."""
    out: dict[str, float] = {}
    for part in text.split(","):
        if part:
            cls, _, w = part.partition(":")
            out[cls] = float(w) if w else 1.0
    return out


def range_string(r: dict[str, float]) -> str:
    return ",".join(f"{c}:{w:.6f}".rstrip("0").rstrip(".") for c, w in sorted(r.items()))


@dataclass(frozen=True)
class Spot:
    oop: int
    ip: int
    oop_range: str
    ip_range: str
    board: tuple[Card, ...]
    """Canonical flop (suit-permuted)."""
    perm: SuitPerm
    """Real suit -> canonical suit, for this hand's cards."""
    tree: TreeCfg
    target_pct: float
    chart: str
    line: str
    line_text: str = ""
    origin: str | None = None
    """JSON {settings, seed, preflop}: how to rebuild a hand that reaches this spot (drills).
    Not part of the key."""
    """Readable preflop line, e.g. 'UTG raise 2bb, CO raise 6bb, UTG call' (not part of the key)."""
    seats: tuple[int, ...] = ()
    """Multiway spots: every player who saw the flop, in postflop order (oop / ip are the first
    and last); empty for heads-up spots."""
    ranges: tuple[str, ...] = ()
    """Multiway spots: each seat's range, aligned with ``seats``."""

    @property
    def multiway(self) -> bool:
        return len(self.seats) > 2

    @property
    def key(self) -> str:
        if self.multiway:
            mw = json.dumps(
                {
                    "mw": MW_SPOT_VERSION,
                    "chart": self.chart,
                    "line": self.line,
                    "board": [card_str(c) for c in self.board],
                    "tree": self.tree.to_json(),
                    "cap": list(MULTIWAY_CAP) if isinstance(MULTIWAY_CAP, tuple) else MULTIWAY_CAP,
                    "seats": list(self.seats),
                    "iters": MW_ITERS,
                    "buckets": MW_BUCKETS,
                },
                sort_keys=True,
            )
            return hashlib.blake2b(mw.encode(), digest_size=12).hexdigest()
        blob = json.dumps(
            {
                "v": SPOT_VERSION,
                "chart": self.chart,
                "line": self.line,
                "board": [card_str(c) for c in self.board],
                "tree": self.tree.to_json(),
                "target_pct": self.target_pct,
            },
            sort_keys=True,
        )
        return hashlib.blake2b(blob.encode(), digest_size=12).hexdigest()

    @property
    def label(self) -> str:
        if self.multiway:
            who = ", ".join(POSITIONS[p] for p in self.seats)
            return f"{who} ({len(self.seats)}-way): {self.line_text or self.line}"
        return f"{POSITIONS[self.oop]} vs {POSITIONS[self.ip]}: {self.line_text or self.line}"

    def spec(self) -> dict[str, object]:
        if self.multiway:
            return {
                "kind": "multiway",
                "seats": list(self.seats),
                "ranges": list(self.ranges),
                "board": "".join(card_str(c) for c in self.board),
                "tree": self.tree.to_json(),
            }
        return {
            "oop_range": self.oop_range,
            "ip_range": self.ip_range,
            "board": "".join(card_str(c) for c in self.board),
            "tree": self.tree.to_json(),
        }


def _mw_range(state: GameState, player: int) -> str:
    return range_string(
        {c: w for c, w in player_range(state, player).items() if w >= MW_MIN_WEIGHT}
    )


def spot_for(state: GameState, target_pct: float = 0.5) -> Spot:
    """The flop spot of a hand that has reached the flop (heads-up or multiway)."""
    if len(state.board) < 3:
        raise ValueError("the flop has not been dealt")
    seats: tuple[int, ...] = ()
    ranges: tuple[str, ...] = ()
    if is_multiway(state):
        tree, seat_list = mw_spot_tree(state)
        seats = tuple(seat_list)
        ranges = tuple(_mw_range(state, p) for p in seats)
        oop, ip = seats[0], seats[-1]
    else:
        tree, oop, ip = spot_tree(state)
    flop, perm = canonical_flop(state.board[:3])
    cid = state.settings.bet_menu.preflop.chart
    assert cid is not None
    line = ".".join(map(str, chart_history(state)))
    line_text = ", ".join(
        f"{POSITIONS[r.player]} {r.action.label}"
        for r in state.history
        if r.street == "preflop" and r.action.type != "fold"
    )
    return Spot(
        oop=oop,
        ip=ip,
        oop_range=ranges[0] if seats else range_string(player_range(state, oop)),
        ip_range=ranges[-1] if seats else range_string(player_range(state, ip)),
        seats=seats,
        ranges=ranges,
        board=flop,
        perm=perm,
        tree=tree,
        target_pct=target_pct,
        chart=cid,
        line=line,
        line_text=line_text,
        origin=json.dumps(
            {
                "settings": state.settings.to_json_obj(),
                "seed": str(state.seed),
                "preflop": [
                    action_to_json(r.action) for r in state.history if r.street == "preflop"
                ],
            }
        ),
    )
