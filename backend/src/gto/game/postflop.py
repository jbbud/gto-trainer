"""Postflop play and grading against a solved spot (DESIGN.md 7 and 8).

``PostflopOracle`` answers "what does the solver do here" for the current engine state: it
finds the hand's spot, walks the solver node path from the hand history, and reads the
strategy and per-action EVs for a specific combo. Bots sample from it with the node-keyed
draw; the hero's decisions are graded by EV loss in bb.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

from gto.bots import sample_index
from gto.cards import card_str
from gto.charts import hand_class
from gto.engine import Action, GameState, legal_actions, node_key
from gto.engine.postflop_tree import mw_walk, walk
from gto.evaluator import evaluate, hand_type
from gto.game.ranges import (
    bucket_of,
    bucket_view,
    class_view,
    compare_ranges,
    composition,
    range_density,
)
from gto.rng import node_draw
from gto.settings import POSITIONS
from gto.solver.library import NodeView, SolutionLibrary
from gto.solver.spot import Spot, permute, spot_for


class NeedsSolve(Exception):
    def __init__(self, spot: Spot, state: GameState | None = None) -> None:
        super().__init__(f"spot {spot.key} ({spot.label}) is not solved yet")
        self.spot = spot
        self.state = state
        """The hand state where play stopped (set by ``gto.game.advance``)."""


@dataclass(frozen=True)
class HandAtNode:
    spot: Spot
    node: NodeView
    index: int | None
    """Index of the player's combo in the node's hand list (None: not in the range)."""

    @property
    def freqs(self) -> list[float] | None:
        return None if self.index is None else self.node.for_hand(self.index)[0]

    @property
    def evs(self) -> list[float] | None:
        return None if self.index is None else self.node.for_hand(self.index)[1]


class PostflopOracle:
    def __init__(self, library: SolutionLibrary, target_pct: float = 0.5) -> None:
        self.library = library
        self.target_pct = target_pct

    def spot(self, state: GameState) -> Spot:
        return spot_for(state, self.target_pct)

    @property
    def multiway(self) -> bool:
        """Whether multiway pots can be played (the multiway solver is built)."""
        return self.library.multiway_available()

    def at(self, state: GameState, player: int | None = None, ev: bool = True) -> HandAtNode:
        """The solver node for the player to act, seen with ``player``'s (default: actor's) hand.
        ``ev`` = False skips EVs where that is cheaper (multiway: bots need only strategies)."""
        spot = self.spot(state)
        if self.library.lookup(spot) is None:
            raise NeedsSolve(spot)
        if spot.multiway:
            _, _, mhist, _ = mw_walk(state)
            node = self.library.mw_node(spot, mhist, list(state.board), ev)
        else:
            _, _, hist, _, _ = walk(state)
            node = self.library.node(spot, hist)
        if node is None:
            raise RuntimeError("expected a decision node")
        p = state.to_act if player is None else player
        assert p is not None
        hole = state.hole[p]
        return HandAtNode(spot, node, node.hand_index((hole[0], hole[1]), spot.perm))

    def bot_action(self, state: GameState) -> Action:
        h = self.at(state, ev=False)
        acts = legal_actions(state)
        if h.freqs is None:  # cannot happen for a bot that followed the chart
            return next((a for a in acts if a.type == "check"), acts[0])
        return acts[sample_index(h.freqs, node_draw(state.seed, node_key(state)))]


Verdict = Literal["best", "in_mix", "small", "mistake", "blunder", "off_range"]


@dataclass(frozen=True)
class PostflopGrade:
    street: str
    position: str
    situation: str
    hand: list[str]
    hand_class: str
    board: list[str]
    actions: list[str]
    freqs: list[float] | None
    evs_bb: list[float] | None
    chosen: int
    ev_loss_bb: float | None
    verdict: Verdict
    verdict_text: str
    range_mix: list[float]
    equity: float | None
    notice: str
    takeaway: str
    meta: dict[str, object] = field(default_factory=dict)
    chart: dict[str, list[float]] = field(default_factory=dict)
    """Whole range at this node: hand class -> reach-weighted action mix (13x13 grid)."""
    chart_reach: dict[str, float] = field(default_factory=dict)
    """Hand class -> share of its live combos that are in range here (0..1)."""
    buckets: list[dict[str, object]] = field(default_factory=list)
    """Range split by hand strength: [{name, share, mix}]."""
    hero_bucket: str | None = None
    opp_position: str | None = None
    opp_chart_reach: dict[str, float] = field(default_factory=dict)
    """The opponent's range here: hand class -> share of its live combos in range."""
    opp_buckets: list[dict[str, object]] = field(default_factory=list)
    """The opponent's range by hand-strength group: [{name, share}]."""
    opponents: list[dict[str, object]] = field(default_factory=list)
    """Multiway: every opponent still in, [{position, chart_reach, buckets}], the last bettor
    (or else the next to act) first. opp_* repeat the first of them."""


def action_text(a: Action) -> str:
    if a.type in ("fold", "check"):
        return a.type.capitalize()
    assert a.to is not None
    bb = f"{a.to / 100:g}bb"
    if a.label and a.label.startswith("allin"):
        return f"All-in {bb}" if a.type != "call" else f"Call all-in {bb}"
    return {"call": f"Call {bb}", "bet": f"Bet {bb}", "raise": f"Raise to {bb}"}[a.type]


def _range_mix(node: NodeView) -> list[float]:
    n, k = len(node.hands), len(node.actions)
    tot = sum(node.weights) or 1.0
    return [
        sum(node.weights[h] * node.strategy[a * n + h] for h in range(n)) / tot for a in range(k)
    ]


TAKEAWAY_BETTING = (
    "When you can check or bet, bet when betting wins more than checking: strong hands bet for "
    "value, "
    "and some hands with little showdown value but good equity (draws, overcards) bet as "
    "bluffs. Small bets on boards that favour your range let you bet often; big bets polarize "
    "(strong hands and bluffs, few medium hands). Check hands that do well at showdown but "
    "dislike a raise, and hands with no equity you are happy to give up."
)
TAKEAWAY_FACING = (
    "Facing a bet, compare your equity against the bettor's range with the price (pot odds), "
    "then adjust for what happens later: hands that can improve or keep bluff-catching realize "
    "more equity. Across your whole range, defend roughly your MDF so bets cannot profit with "
    "any two cards; raise your strongest hands and some draws."
)


def grade_postflop(
    oracle: PostflopOracle, state: GameState, action: Action, within_mix_pct: float = 10.0
) -> PostflopGrade:
    p = state.to_act
    assert p is not None
    acts = legal_actions(state)
    chosen = acts.index(action)
    names = [action_text(a) for a in acts]
    h = oracle.at(state)
    hole = state.hole[p]
    board = list(state.board)
    hand = [card_str(c) for c in hole]
    cls = hand_class(*hole)
    made = hand_type(evaluate((*hole, *board)))
    pot = state.pot
    to_call = state.current_bet - state.street_committed[p]
    mix = _range_mix(h.node)
    facing = to_call > 0
    live = [i for i in range(len(state.folded)) if not state.folded[i]]
    spr = min(state.stacks[i] for i in live) / pot if pot else 0.0
    situation = (
        f"{state.street.capitalize()}, {POSITIONS[p]} "
        f"{'facing ' + format(to_call / 100, 'g') + 'bb' if facing else 'to act'}, "
        f"pot {pot / 100:g}bb"
    )
    split = ", ".join(
        f"{n.lower()} {m * 100:.0f}%" for n, m in zip(names, mix, strict=True) if m > 0.005
    )

    if h.freqs is None or h.evs is None:
        return PostflopGrade(
            street=state.street,
            position=POSITIONS[p],
            situation=situation,
            hand=hand,
            hand_class=cls,
            board=[card_str(c) for c in board],
            actions=names,
            freqs=None,
            evs_bb=None,
            chosen=chosen,
            ev_loss_bb=None,
            verdict="off_range",
            verdict_text=(
                f"{cls} is not in your solved range here (an earlier off-chart choice), so the "
                "solver has no answer for this hand. Not graded."
            ),
            range_mix=mix,
            equity=None,
            notice=f"The solver's whole range here: {split}.",
            takeaway=TAKEAWAY_FACING if facing else TAKEAWAY_BETTING,
        )

    freqs, evs = h.freqs, h.evs
    evs_bb = [e / 100 for e in evs]
    best = max(range(len(evs)), key=lambda i: evs[i])
    loss = max(0.0, (evs[best] - evs[chosen]) / 100)
    f = freqs[chosen]
    if chosen == best or loss < 0.005:
        verdict: Verdict = "best"
    elif f * 100 >= within_mix_pct:
        verdict = "in_mix"
    elif loss < 0.5:
        verdict = "small"
    elif loss < 3:
        verdict = "mistake"
    else:
        verdict = "blunder"
    plays = ", ".join(
        f"{n.lower()} {q * 100:.0f}%" for n, q in zip(names, freqs, strict=True) if q > 0.005
    )
    vtext = {
        "best": f"Best: {names[chosen]} has the highest EV for {cls} here.",
        "in_mix": f"{names[chosen]} is part of the solver's mix for {cls} ({f * 100:.0f}%); "
        f"it costs {loss:.2f}bb vs the top action.",
        "small": f"Small leak: {names[chosen]} costs {loss:.2f}bb vs {names[best]}.",
        "mistake": f"Mistake: {names[chosen]} costs {loss:.2f}bb vs {names[best]}.",
        "blunder": f"Blunder: {names[chosen]} costs {loss:.2f}bb vs {names[best]}.",
    }[verdict] + f" The solver plays {cls}: {plays}."

    eq = h.node.equity[h.index] if h.index is not None else None
    parts = [f"You hold {made.lower()} with {cls}."]
    multiway = h.spot.multiway and len(live) > 2
    if eq is not None:
        against = (
            f"the other {len(live) - 1} players' ranges (you must beat all of them)"
            if multiway
            else "the opponent's range"
        )
        parts.append(f"Your equity against {against} here is {eq * 100:.0f}%.")
    if facing:
        need = to_call / (pot + to_call)
        have = "" if eq is None else f", and you have {eq * 100:.0f}%"
        parts.append(
            f"Calling {to_call / 100:g}bb into {pot / 100:g}bb needs {need * 100:.0f}% equity "
            f"before realization{have}."
        )
    parts.append(f"SPR is {spr:.1f}.")
    parts.append(f"The solver's whole range in this spot goes: {split}.")
    canon_board = [permute(c, h.spot.perm) for c in board]
    chart, chart_reach = class_view(h.node, canon_board)
    buckets = bucket_view(h.node, canon_board)
    hero_bucket = bucket_of((hole[0], hole[1]), board)
    opp = h.spot.ip if p == h.spot.oop else h.spot.oop
    opp_chart_reach: dict[str, float] = {}
    opp_buckets: list[dict[str, object]] = []
    opponents: list[dict[str, object]] = []
    if h.node.others:
        # multiway: every opponent still in; the one shown first is the last bettor this
        # street, or else the next to act
        still = [o for o in h.node.others if not o.folded]
        bettor = next(
            (
                r.player
                for r in reversed(state.history)
                if r.street == state.street and r.action.type in ("bet", "raise")
            ),
            None,
        )
        still.sort(key=lambda o: (o.seat != bettor, (o.seat - p) % len(state.folded)))
        for o in still:
            opponents.append(
                {
                    "position": POSITIONS[o.seat],
                    "chart_reach": range_density(o.hands, o.weights, canon_board),
                    "buckets": composition(o.hands, o.weights, canon_board),
                }
            )
        if opponents:
            opp = next(o.seat for o in still)
            opp_chart_reach = opponents[0]["chart_reach"]  # type: ignore[assignment]
            opp_buckets = opponents[0]["buckets"]  # type: ignore[assignment]
    elif h.node.opp_hands:
        opp_chart_reach = range_density(h.node.opp_hands, h.node.opp_weights, canon_board)
        opp_buckets = composition(h.node.opp_hands, h.node.opp_weights, canon_board)
    grp = next((b for b in buckets if b["name"] == hero_bucket), None)
    if grp is not None:
        gmix = ", ".join(
            f"{n.lower()} {m * 100:.0f}%"
            for n, m in zip(names, grp["mix"], strict=True)  # type: ignore[call-overload]
            if m > 0.005
        )
        parts.append(
            f"Your hand is in the '{hero_bucket}' group ({float(grp['share']) * 100:.0f}% of the "  # type: ignore[arg-type]
            f"range), which the solver plays: {gmix}."
        )
    if opp_buckets:
        parts.append(compare_ranges(buckets, opp_buckets))
    ev_line = ", ".join(f"{n.lower()} {e:+.2f}bb" for n, e in zip(names, evs_bb, strict=True))
    parts.append(f"EV of each option with your hand: {ev_line}.")
    meta: dict[str, object] = {
        "spot": h.spot.key,
        "spot_label": h.spot.label,
        "street": state.street,
        "position": POSITIONS[p],
        "hand_class": cls,
        "made_hand": made,
        "spr": round(spr, 2),
        "pot_bb": pot / 100,
        "facing_bb": to_call / 100,
        "board": [card_str(c) for c in board],
        "players": len(live),
    }
    return PostflopGrade(
        street=state.street,
        position=POSITIONS[p],
        situation=situation,
        hand=hand,
        hand_class=cls,
        board=[card_str(c) for c in board],
        actions=names,
        freqs=freqs,
        evs_bb=evs_bb,
        chosen=chosen,
        ev_loss_bb=round(loss, 3),
        verdict=verdict,
        verdict_text=vtext,
        range_mix=mix,
        equity=eq,
        notice=" ".join(parts),
        takeaway=TAKEAWAY_FACING if facing else TAKEAWAY_BETTING,
        meta=meta,
        chart=chart,
        chart_reach=chart_reach,
        buckets=buckets,
        hero_bucket=hero_bucket,
        opp_position=POSITIONS[opp],
        opp_chart_reach=opp_chart_reach,
        opp_buckets=opp_buckets,
        opponents=opponents,
    )
