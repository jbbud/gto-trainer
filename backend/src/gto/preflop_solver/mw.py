"""Multiway preflop subgame solver for spots the chart leaves out.

- Squeezes: someone opens, the BTN flats, and the SB and BB (forced folds in the chart) get
  real choices: fold, overcall, squeeze, or shove; the opener and flatter then respond.
- Cold 4-bets: someone opens and gets 3-bet; each player behind the 3-bettor (forced folds in
  the chart) may fold, cold-call, cold 4-bet or shove. If they all fold, the hand is back on
  the chart's heads-up line, which the subtree treats as fixed (nobody's decision in the
  subtree depends on how that line plays out).

Same CFR+ over hand classes and the same calibrated realization model as ``hu``.

Card removal and multiway equity are approximated (exact only between two players):
- opponents' card overlap is applied pairwise and assumed independent of each other;
- with three or more players still in, each player's share of the pot is their realized
  equity against every opponent's range combined as a product, normalized against the
  opponents' range-average strength. These lines (overcalls) stop at the flop in the trainer.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field, replace
from fractions import Fraction

import numpy as np
from numpy.typing import NDArray

from gto.charts import History
from gto.engine import Action, GameState, apply_action, legal_actions
from gto.engine.preflop_tree import chart_history, current_node
from gto.engine.state import postflop_rank
from gto.preflop_solver.equity import COMBO_COUNT, N, load
from gto.preflop_solver.hu import RealizationModel, _generic, _range_vec, _state_at

Vec = NDArray[np.float64]
Mat = NDArray[np.float64]

SQUEEZE_MULT = {4: Fraction(9, 2), 5: Fraction(11, 2)}  # SB, BB: Leakproof's 3-bet multipliers
FOURBET_IP, FOURBET_OOP = Fraction(21, 10), Fraction(53, 20)


def _half_bb(x: Fraction) -> int:
    """Round chips to the nearest 0.5bb (50 chips), half up."""
    return int((x / 50 + Fraction(1, 2)).__floor__()) * 50


def _bb_text(chips: int) -> str:
    v = chips / 100
    return f"raise {v:g}bb"


def menu(s: GameState) -> list[Action]:
    """Actions for the player to act in a squeeze subtree (chart-style labels)."""
    p = s.to_act
    assert p is not None
    max_to = s.street_committed[p] + s.stacks[p]
    raises = [r for r in s.history if r.street == "preflop" and r.action.type == "raise"]
    entered = any(r.player == p and r.action.type != "fold" for r in s.history)
    fold = Action("fold", label="fold")
    call = Action("call", to=min(s.current_bet, max_to), label="call")
    shove = Action("raise" if max_to > s.current_bet else "call", to=max_to, label="allin")
    facing_allin = any(r.action.label == "allin" for r in s.history if r.street == "preflop")
    if facing_allin or max_to <= s.current_bet:
        label = "allin" if max_to <= s.current_bet else "call"
        return [fold, Action("call", to=min(s.current_bet, max_to), label=label)]
    if len(raises) == 1:  # facing the open (and at least one caller): squeeze option
        open_to = raises[0].action.to
        assert open_to is not None
        callers = sum(1 for r in s.history if r.street == "preflop" and r.action.type == "call")
        to = _half_bb(SQUEEZE_MULT[p] * open_to + open_to * callers)
        return [fold, call, Action("raise", to=to, label=_bb_text(to)), shove]
    if len(raises) == 2:  # facing a squeeze
        if not entered:
            return [fold, shove]  # no cold-calling a squeeze
        sq = raises[-1]
        assert sq.action.to is not None
        ip = postflop_rank(p) > postflop_rank(sq.player)
        to = _half_bb((FOURBET_IP if ip else FOURBET_OOP) * sq.action.to)
        if to >= max_to:
            return [fold, call, shove]
        return [fold, call, Action("raise", to=to, label=_bb_text(to)), shove]
    # facing a 4-bet: the squeezer may call or shove; anyone else only shoves or folds
    if p == raises[1].player:  # the squeezer
        return [fold, call, shove]
    return [fold, shove]


def cold_menu(s: GameState) -> list[Action]:
    """Actions for the player to act in a cold 4-bet subtree (open, 3-bet, then players behind).

    A cold player may fold, call, 4-bet or shove while nobody behind the 3-bettor has entered;
    after a cold call the rest may only fold or shove (overcalling a 3-bet and a cold call is
    rare, and five-way pots are where the multiway approximation is weakest). A 4-bet is
    answered by fold, call or shove from anyone already in, fold or shove from anyone not."""
    p = s.to_act
    assert p is not None
    max_to = s.street_committed[p] + s.stacks[p]
    pre = [r for r in s.history if r.street == "preflop"]
    raises = [k for k, r in enumerate(pre) if r.action.type == "raise"]
    entered = any(r.player == p and r.action.type != "fold" for r in pre)
    fold = Action("fold", label="fold")
    call = Action("call", to=min(s.current_bet, max_to), label="call")
    shove = Action("raise" if max_to > s.current_bet else "call", to=max_to, label="allin")
    if any(r.action.label == "allin" for r in pre) or max_to <= s.current_bet:
        label = "allin" if max_to <= s.current_bet else "call"
        return [fold, Action("call", to=min(s.current_bet, max_to), label=label)]
    if len(raises) == 2:
        joined = any(r.action.type == "call" for r in pre[raises[1] + 1 :])
        if entered or not joined:  # the opener facing 3-bet + callers, or the first cold entry
            last = pre[raises[1]]
            assert last.action.to is not None
            ip = postflop_rank(p) > postflop_rank(last.player)
            to = _half_bb((FOURBET_IP if ip else FOURBET_OOP) * last.action.to)
            if to < max_to:
                return [fold, call, Action("raise", to=to, label=_bb_text(to)), shove]
            return [fold, call, shove]
        return [fold, shove]
    return [fold, call, shove] if entered else [fold, shove]


@dataclass
class Terminal:
    kind: str  # "fold" | "allin" | "flop" | "chart" (back on the chart's heads-up line)
    committed: tuple[int, ...]  # per subgame player
    pot: int
    live: tuple[int, ...]  # subgame players still in
    ip_order: tuple[int, ...] = ()  # live players from first to act postflop to last
    big_pot: bool = False
    aggressor: int | None = None
    bb_player: int | None = None


@dataclass
class Decision:
    player: int
    history: History
    labels: list[str]
    children: list[Decision | Terminal]
    state: GameState


@dataclass
class Tree:
    root: Decision
    seats: tuple[int, ...]
    reach0: tuple[Vec, ...]
    decisions: list[Decision] = field(default_factory=list)


def build_squeeze_tree(history: History) -> Tree:
    """``history``: chart history at the first missing decision (SB or BB after open + flat)."""
    root_state = _state_at(history)
    entered = sorted({r.player for r in root_state.history if r.action.type != "fold"})
    return _build(root_state, tuple(sorted(set(entered) | {4, 5})), menu, chart_ok=False)


def build_cold_tree(history: History) -> Tree:
    """``history``: chart history right after a 3-bet, where a player behind it is forced out."""
    root_state = _state_at(history)
    pre = [r for r in root_state.history if r.street == "preflop"]
    behind = range(pre[-1].player + 1, 6)
    entered = {r.player for r in pre if r.action.type != "fold"}
    return _build(root_state, tuple(sorted(entered | set(behind))), cold_menu, chart_ok=True)


def _build(
    root_state: GameState,
    seats: tuple[int, ...],
    menu_fn: Callable[[GameState], list[Action]],
    *,
    chart_ok: bool,
) -> Tree:
    from gto.charts import load_chart_set

    generic = _generic(root_state.settings)
    # chart nodes are found by path: past the root the states run on chart-less settings, and a
    # non-fold at a decision the chart forces out can never be a chart history
    chart = load_chart_set(root_state.settings.bet_menu.preflop.chart or "")
    decisions: list[Decision] = []

    def walk(s: GameState, path: History) -> Decision | Terminal:
        while s.street == "preflop" and not s.is_terminal and s.to_act not in seats:
            s, path = apply_action(s, legal_actions(s)[0]), (*path, 0)
        c = tuple(s.committed[x] for x in seats)
        live = tuple(k for k, x in enumerate(seats) if not s.folded[x])
        if s.is_terminal or s.street != "preflop":
            if len(live) == 1:
                return Terminal("fold", c, s.pot, live)
            order = tuple(sorted(live, key=lambda k: postflop_rank(seats[k])))
            raisers = [
                r.player for r in s.history if r.street == "preflop" and r.action.type == "raise"
            ]
            agg = seats.index(raisers[-1]) if raisers and raisers[-1] in seats else None
            bb = seats.index(5) if 5 in seats else None
            if s.is_terminal:
                return Terminal("allin", c, s.pot, live, order, aggressor=agg, bb_player=bb)
            return Terminal(
                "flop",
                c,
                s.pot,
                live,
                order,
                big_pot=len(raisers) >= 2,
                aggressor=agg,
                bb_player=bb,
            )
        assert s.to_act is not None
        node = chart.node(path)
        if node is not None:
            if not chart_ok or len(live) != 2:
                raise ValueError(f"subtree reached chart node {node.line!r}")
            return Terminal("chart", c, s.pot, live)
        s = replace(s, settings=generic)
        acts = menu_fn(s)
        d = Decision(seats.index(s.to_act), path, [a.label or a.type for a in acts], [], s)
        decisions.append(d)
        d.children = [
            walk(apply_action(s, a, validate=False), (*path, k)) for k, a in enumerate(acts)
        ]
        return d

    root = walk(root_state, chart_history(root_state))
    assert isinstance(root, Decision)
    reach0 = tuple(_range_vec(root_state, x) for x in seats)
    return Tree(root, seats, reach0, decisions)


@dataclass
class Solution:
    strategy: dict[History, Mat]
    reach: dict[History, Vec]


def solve(tree: Tree, model: RealizationModel, iterations: int = 1000) -> Solution:
    E, W = load()
    n_p = len(tree.seats)
    combos = COMBO_COUNT

    def mass(r: Vec) -> Vec:
        """Per combo of each class: the opponent's compatible reach mass."""
        out: Vec = (W @ r) / combos
        return out

    def eq_vs(r: Vec) -> Vec:
        num = (W * E) @ r
        den = W @ r
        out: Vec = np.where(den > 0, num / np.maximum(den, 1e-12), 0.5)
        return out

    def R(t: Terminal, k: int) -> Vec:
        if t.kind == "allin":
            return np.ones(N)
        ip = t.ip_order[-1] == k
        return model.r(ip, t.big_pot, aggressor=t.aggressor == k, is_bb=t.bb_player == k)

    def term_value(t: Terminal, p: int, reach: list[Vec]) -> Vec:
        if t.kind == "chart" and p in t.live:
            # the chart's heads-up line from here: no decision in the subtree depends on its
            # value for the two players still in, so it is left out
            return np.zeros(N)
        others = [q for q in range(n_p) if q != p]
        base = np.ones(N)
        for q in others:
            if q not in t.live:
                base = base * mass(reach[q])
        if p not in t.live:
            live_mass = np.ones(N)
            for q in t.live:
                live_mass = live_mass * mass(reach[q])
            out: Vec = -t.committed[p] * combos * base * live_mass
            return out
        live_opp = [q for q in t.live if q != p]
        if not live_opp:  # everyone else folded
            return (t.pot - t.committed[p]) * combos * base
        if len(live_opp) == 1:
            q = live_opp[0]
            if t.kind == "allin":
                share = E
            else:
                rp, rq = R(t, p), R(t, q)
                a = rp[:, None] * E
                b = rq[None, :] * (1 - E)
                share = a / np.maximum(a + b, 1e-12)
            u = (share * t.pot - t.committed[p]) * W
            res: Vec = (u @ reach[q]) * base
            return res
        # three or more players in: independence approximation
        a_p = R(t, p) * np.prod([eq_vs(reach[q]) for q in live_opp], axis=0)
        abar = 0.0
        for q in live_opp:
            others_q = [x for x in t.live if x != q]
            a_q = R(t, q) * np.prod([eq_vs(reach[x]) for x in others_q], axis=0)
            w = reach[q] * combos
            abar += float((a_q * w).sum() / max(w.sum(), 1e-12))
        share_p = a_p / np.maximum(a_p + abar, 1e-12)
        live_mass = np.ones(N)
        for q in live_opp:
            live_mass = live_mass * mass(reach[q])
        out2: Vec = (share_p * t.pot - t.committed[p]) * combos * base * live_mass
        return out2

    regrets = {id(d): np.zeros((N, len(d.labels))) for d in tree.decisions}
    avg = {id(d): np.zeros((N, len(d.labels))) for d in tree.decisions}

    def current(d: Decision) -> Mat:
        rp = np.maximum(regrets[id(d)], 0.0)
        tot = rp.sum(axis=1, keepdims=True)
        out: Mat = np.where(tot > 0, rp / np.where(tot > 0, tot, 1.0), 1.0 / len(d.labels))
        return out

    def cfv(node: Decision | Terminal, p: int, reach: list[Vec], t: int) -> Vec:
        if isinstance(node, Terminal):
            return term_value(node, p, reach)
        sigma = current(node)
        if node.player == p:
            vals = np.stack([cfv(ch, p, reach, t) for ch in node.children], axis=1)
            node_v = (sigma * vals).sum(axis=1)
            regrets[id(node)] = np.maximum(regrets[id(node)] + vals - node_v[:, None], 0.0)
            avg[id(node)] += t * reach[p][:, None] * sigma
            out: Vec = node_v
            return out
        total = np.zeros(N)
        for a, ch in enumerate(node.children):
            r = list(reach)
            r[node.player] = reach[node.player] * sigma[:, a]
            total += cfv(ch, p, r, t)
        return total

    for t in range(1, iterations + 1):
        for p in range(n_p):
            cfv(tree.root, p, list(tree.reach0), t)

    strat: dict[History, Mat] = {}
    for d in tree.decisions:
        a = avg[id(d)]
        tot = a.sum(axis=1, keepdims=True)
        strat[d.history] = np.where(tot > 0, a / np.where(tot > 0, tot, 1.0), 1.0 / len(d.labels))
    reach_at: dict[History, Vec] = {}

    def fill(node: Decision | Terminal, reach: list[Vec]) -> None:
        if isinstance(node, Terminal):
            return
        reach_at[node.history] = reach[node.player]
        s = strat[node.history]
        for a, ch in enumerate(node.children):
            r = list(reach)
            r[node.player] = reach[node.player] * s[:, a]
            fill(ch, r)

    fill(tree.root, list(tree.reach0))
    return Solution(strat, reach_at)


def cold_spots() -> list[History]:
    """Chart histories right after a 3-bet (any size, or a shove) over an open, where the next
    player behind the 3-bettor has no chart node (the chart forces them out)."""
    from gto.charts import load_chart_set
    from gto.preflop_solver.hu import BASE_CHART

    cs = load_chart_set(BASE_CHART)
    out = []
    for h, n in cs.nodes.items():
        if n.raises != 1 or " call" in n.line:
            continue
        for k, a in enumerate(n.actions):
            if a == "allin" or a.startswith("raise"):
                s = _state_at((*h, k))
                opener = next(r.player for r in s.history if r.action.type == "raise")
                if s.to_act not in (None, opener) and current_node(s) is None:
                    out.append(chart_history(s))
    return sorted(out)


def squeeze_spots() -> list[History]:
    """Chart histories where the SB is forced out after an open and a BTN flat."""
    from gto.charts import load_chart_set
    from gto.preflop_solver.hu import BASE_CHART

    cs = load_chart_set(BASE_CHART)
    out = []
    for h, n in cs.nodes.items():
        if n.actor == "BTN" and n.raises == 1 and "call" in n.actions:
            out.append((*h, n.actions.index("call")))
    return sorted(out)
