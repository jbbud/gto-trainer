"""Heads-up preflop subgame solver over hand classes (CFR+ with linear averaging).

A subgame starts at a chart node (e.g. the BB facing a BTN open) with both players' ranges
fixed by the chart, and follows the engine's chart tree until the hand is decided, goes
all-in, or reaches the flop. Payoffs:

- fold: the other player takes the pot;
- all-in: pot split by raw equity (class vs class, exact combo compatibility);
- flop: pot split by *realized* equity, R_a * E / (R_a * E + R_b * (1 - E)), where R depends on
  position, pot type, and a few hand features (``RealizationModel``). This is the one
  modelling assumption; it is calibrated against Leakproof's own heads-up spots.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace

import numpy as np
from numpy.typing import NDArray

from gto.charts import ChartNode, History, class_combo_count, load_chart_set
from gto.engine import Action, GameState, apply_action, legal_actions, new_hand
from gto.engine.preflop_tree import chart_history, current_node
from gto.engine.state import postflop_rank
from gto.preflop_solver.equity import CLASSES, INDEX, N, load
from gto.settings import ScenarioSettings
from gto.solver.spot import player_range

Vec = NDArray[np.float64]
Mat = NDArray[np.float64]


def _features() -> dict[str, Vec]:
    from gto.cards import RANKS

    suited = np.zeros(N)
    pair = np.zeros(N)
    conn = np.zeros(N)
    high = np.zeros(N)
    for i, c in enumerate(CLASSES):
        r1, r2 = RANKS.index(c[0]), RANKS.index(c[1])
        pair[i] = r1 == r2
        suited[i] = c.endswith("s")
        gap = abs(r1 - r2)
        conn[i] = 1.0 if 1 <= gap <= 2 else 0.0
        high[i] = (r1 + r2) / 24.0  # 0 for 22, 1 for AA
    return {"suited": suited, "pair": pair, "conn": conn, "high": high}


FEATURES = _features()


@dataclass(frozen=True)
class RealizationModel:
    """log R = ip * IP + (suited, pair, conn, high) . weights, all scaled down in 3-bet+ pots."""

    ip: float = 0.10
    suited: float = 0.06
    pair: float = 0.02
    conn: float = 0.04
    high: float = 0.05
    big_pot_scale: float = 0.5
    """Multiplier on every effect in 3-bet+ pots (lower SPR: equity is realized more fully)."""
    initiative: float = 0.10
    """Bonus for the last preflop raiser (range advantage, betting first in position or not)."""
    flat_bb_oop: float = 0.0
    """Extra for the BB flatting out of position in a single-raised pot (closes the action, best
    price, sees every flop with a wide range)."""
    flat_bb_ip: float = 0.0
    """Extra for the BB flatting in position (vs the SB) in a single-raised pot."""
    flat_other: float = 0.0
    """Extra for any other flatter in a single-raised pot (the BTN in this chart)."""

    def r(
        self, in_position: bool, big_pot: bool, aggressor: bool = False, is_bb: bool = False
    ) -> Vec:
        f = FEATURES
        flat = 0.0
        if not aggressor and not big_pot:
            flat = (
                (self.flat_bb_ip if in_position else self.flat_bb_oop) if is_bb else self.flat_other
            )
        log_r = (
            flat
            + (self.ip if in_position else 0.0)
            + (self.initiative if aggressor else 0.0)
            + self.suited * f["suited"]
            + self.pair * f["pair"]
            + self.conn * f["conn"]
            + self.high * (f["high"] - 0.5)
        )
        if big_pot:
            log_r = log_r * self.big_pot_scale
        return np.exp(log_r)


@dataclass
class Terminal:
    kind: str  # "fold" | "allin" | "flop"
    committed: tuple[int, int]  # chips each subgame player has put in this hand
    pot: int
    winner: int | None = None  # for fold terminals: 0 or 1
    ip_player: int = 0
    big_pot: bool = False
    aggressor: int | None = None  # subgame player who made the last preflop raise
    bb_player: int | None = None  # subgame player in the big blind, if any


@dataclass
class Decision:
    player: int  # 0 or 1 (subgame player index)
    history: History
    labels: list[str]
    children: list[Decision | Terminal]
    chart: ChartNode | None = None
    state: GameState | None = None


@dataclass
class Tree:
    root: Decision
    players: tuple[int, int]  # table seats (0=UTG .. 5=BB) of subgame players 0 and 1
    reach0: tuple[Vec, Vec]  # entry ranges (per-combo weight 0..1 by class)
    decisions: list[Decision] = field(default_factory=list)


BASE_CHART = "leakproof-6max-100bb-norake-1.0.0"
"""The solver works from Leakproof's own nodes: the computed overlay is its output, never its
input (and the overlay's nodes must not stand in for the chart it is compared against)."""


def _with_chart(settings: ScenarioSettings, chart: str | None) -> ScenarioSettings:
    obj = settings.to_json_obj()
    return ScenarioSettings.model_validate(
        obj
        | {"bet_menu": obj["bet_menu"] | {"preflop": obj["bet_menu"]["preflop"] | {"chart": chart}}}
    )


def base_settings() -> ScenarioSettings:
    """Default table, base Leakproof chart (no overlay)."""
    return _with_chart(ScenarioSettings(), BASE_CHART)


def _state_at(history: History) -> GameState:
    s = new_hand(base_settings(), 0)
    for i in history:
        s = apply_action(s, legal_actions(s)[i])
    return s


def _range_vec(state: GameState, seat: int) -> Vec:
    """Per-class weight (0..1) of a seat's range at ``state``: chart reach x frequency, or all
    hands for a player who has not made a voluntary decision yet."""
    if not any(r.player == seat and r.street == "preflop" for r in state.history):
        return np.ones(N)
    rng = player_range(state, seat)
    return np.array([rng.get(c, 0.0) for c in CLASSES])


def _generic(settings: ScenarioSettings) -> ScenarioSettings:
    """Same table without a chart: the engine's own size rules, used past the chart's edge."""
    return _with_chart(settings, None)


def _off_chart_actions(s: GameState) -> list[Action]:
    """Fold / call / all-in for an involved player the chart has no node for (the chart omits
    replies to actions it never takes, e.g. a 100bb shove over an open)."""
    acts = legal_actions(s)
    p = s.to_act
    assert p is not None
    max_to = s.street_committed[p] + s.stacks[p]
    return [a for a in acts if a.type in ("fold", "call") or a.to == max_to]


def build_tree(history: History) -> Tree:
    root_state = _state_at(history)
    me = root_state.to_act
    assert me is not None
    opp = root_state.last_aggressor
    if opp is None:
        raise ValueError("calibration subgames start facing a raise")
    seats = (me, opp)
    decisions: list[Decision] = []
    generic = _generic(root_state.settings)

    def walk(s: GameState, path: History) -> Decision | Terminal:
        while s.street == "preflop" and not s.is_terminal and s.to_act not in seats:
            s, path = apply_action(s, legal_actions(s)[0]), (*path, 0)  # third player folds
        c = (s.committed[seats[0]], s.committed[seats[1]])
        live = [k for k in (0, 1) if not s.folded[seats[k]]]
        if s.is_terminal or s.street != "preflop":
            if len(live) == 1:
                return Terminal("fold", c, s.pot, winner=live[0])
            ip = 0 if postflop_rank(seats[0]) > postflop_rank(seats[1]) else 1
            if s.is_terminal:  # all-in, ran out to showdown
                return Terminal("allin", c, s.pot, ip_player=ip)
            big = (
                sum(1 for r in s.history if r.street == "preflop" and r.action.type == "raise") >= 2
            )
            # the engine clears last_aggressor when the flop is dealt: take it from the history
            raisers = [
                r.player for r in s.history if r.street == "preflop" and r.action.type == "raise"
            ]
            agg = seats.index(raisers[-1]) if raisers and raisers[-1] in seats else None
            bb = seats.index(5) if 5 in seats else None
            return Terminal(
                "flop", c, s.pot, ip_player=ip, big_pot=big, aggressor=agg, bb_player=bb
            )
        assert s.to_act is not None
        node = current_node(s) if s.settings.bet_menu.preflop.chart is not None else None
        if node is None:
            s = replace(s, settings=generic)  # past the chart's edge
            acts = _off_chart_actions(s)
        else:
            acts = legal_actions(s)
        d = Decision(
            player=seats.index(s.to_act),
            history=path,
            labels=[a.label or a.type for a in acts],
            children=[],
            chart=node,
            state=s,
        )
        decisions.append(d)
        d.children = [walk(apply_action(s, a), (*path, k)) for k, a in enumerate(acts)]
        return d

    root = walk(root_state, chart_history(root_state))
    assert isinstance(root, Decision)
    reach = (_range_vec(root_state, me), _range_vec(root_state, opp))
    return Tree(root, seats, reach, decisions)


@dataclass
class Solution:
    strategy: dict[History, Mat]  # history -> (N classes x actions) average strategy
    reach: dict[History, Vec]  # acting player's per-class reach at the node (avg strategy)


def solve(tree: Tree, model: RealizationModel, iterations: int = 1500) -> Solution:
    E, W = load()
    r_by: dict[tuple[bool, bool, bool, bool], Vec] = {}

    def R(player: int, ip_player: int, big: bool, aggressor: int | None, bb: int | None) -> Vec:
        key = (player == ip_player, big, player == aggressor, player == bb)
        if key not in r_by:
            r_by[key] = model.r(*key)
        return r_by[key]

    # terminal payoff matrices (player 0's payoff U0[i, j]; player 1's U1[j, i]) * compatibility
    term_mats: dict[int, tuple[Mat, Mat]] = {}

    def mats(t: Terminal) -> tuple[Mat, Mat]:
        key = id(t)
        if key in term_mats:
            return term_mats[key]
        c0, c1 = t.committed
        if t.kind == "fold":
            share0 = np.full((N, N), 1.0 if t.winner == 0 else 0.0)
        elif t.kind == "allin":
            share0 = E
        else:
            ra = R(0, t.ip_player, t.big_pot, t.aggressor, t.bb_player)
            rb = R(1, t.ip_player, t.big_pot, t.aggressor, t.bb_player)
            a = ra[:, None] * E
            b = rb[None, :] * (1 - E)
            share0 = a / np.maximum(a + b, 1e-12)
        u0 = (share0 * t.pot - c0) * W  # rows: player 0 class, cols: player 1 class
        u1 = ((1 - share0) * t.pot - c1) * W
        term_mats[key] = (u0, u1.T)  # u1.T: rows player 1 class, cols player 0 class
        return term_mats[key]

    regrets: dict[int, Mat] = {id(d): np.zeros((N, len(d.labels))) for d in tree.decisions}
    avg: dict[int, Mat] = {id(d): np.zeros((N, len(d.labels))) for d in tree.decisions}

    def current(d: Decision) -> Mat:
        rp = np.maximum(regrets[id(d)], 0.0)
        tot = rp.sum(axis=1, keepdims=True)
        k = len(d.labels)
        return np.where(tot > 0, rp / np.where(tot > 0, tot, 1.0), 1.0 / k)

    def cfv(node: Decision | Terminal, p: int, reach: tuple[Vec, Vec], t: int) -> Vec:
        """Counterfactual values for player p's classes (opponent reach applied)."""
        if isinstance(node, Terminal):
            u = mats(node)[p]
            out: Vec = u @ reach[1 - p]
            return out
        sigma = current(node)
        if node.player == p:
            vals = np.stack([cfv(ch, p, reach, t) for ch in node.children], axis=1)  # N x actions
            node_v = (sigma * vals).sum(axis=1)
            regrets[id(node)] = np.maximum(regrets[id(node)] + vals - node_v[:, None], 0.0)
            avg[id(node)] += t * reach[p][:, None] * sigma
            return node_v
        total = np.zeros(N)
        for a, ch in enumerate(node.children):
            r = list(reach)
            r[node.player] = reach[node.player] * sigma[:, a]
            total += cfv(ch, p, (r[0], r[1]), t)
        return total

    for t in range(1, iterations + 1):
        for p in (0, 1):
            cfv(tree.root, p, tree.reach0, t)

    strat: dict[History, Mat] = {}
    reach_at: dict[History, Vec] = {}
    for d in tree.decisions:
        a = avg[id(d)]
        tot = a.sum(axis=1, keepdims=True)
        strat[d.history] = np.where(tot > 0, a / np.where(tot > 0, tot, 1.0), 1.0 / len(d.labels))

    # reach of the acting player under the average strategy
    def fill(node: Decision | Terminal, reach: tuple[Vec, Vec]) -> None:
        if isinstance(node, Terminal):
            return
        reach_at[node.history] = reach[node.player]
        s = strat[node.history]
        for a, ch in enumerate(node.children):
            r = list(reach)
            r[node.player] = reach[node.player] * s[:, a]
            fill(ch, (r[0], r[1]))

    fill(tree.root, tree.reach0)
    return Solution(strat, reach_at)


@dataclass(frozen=True)
class NodeComparison:
    history: History
    actor: str
    labels: list[str]
    ours: list[float]
    chart: list[float]
    class_agreement: float
    """Share of combos (weighted by the chart's reach) whose top action matches the chart's."""
    mean_abs_diff: float
    """Combo-weighted mean absolute difference in action frequencies."""


def compare(tree: Tree, sol: Solution) -> list[NodeComparison]:
    out = []
    for d in tree.decisions:
        if d.chart is None:
            continue
        node = d.chart
        k = len(d.labels)
        chart_s = np.zeros((N, k))
        w = np.zeros(N)
        for c, f in node.strategy.items():
            i = INDEX[c]
            chart_s[i] = f
            w[i] = class_combo_count(c) * node.reach[c]
        ours_s = sol.strategy[d.history]
        tot = w.sum()
        agree = float((w * (ours_s.argmax(1) == chart_s.argmax(1))).sum() / tot)
        mad = float((w[:, None] * np.abs(ours_s - chart_s)).sum() / tot / 2)
        out.append(
            NodeComparison(
                history=d.history,
                actor=node.actor,
                labels=d.labels,
                ours=list((w[:, None] * ours_s).sum(0) / tot),
                chart=list((w[:, None] * chart_s).sum(0) / tot),
                class_agreement=agree,
                mean_abs_diff=mad,
            )
        )
    return out


def calibration_spots() -> list[History]:
    """Every chart node where a player faces a single open (the heads-up subgames we can check)."""
    cs = load_chart_set(BASE_CHART)
    return sorted(h for h, n in cs.nodes.items() if n.raises == 1)
