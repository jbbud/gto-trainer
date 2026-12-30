"""Grade a hero preflop decision against the chart and explain the spot (DESIGN.md 6.1).

Charts carry no EV, so grading is by frequency: an action the chart takes at least
``threshold_pct`` of the time with this hand class is acceptable; the highest-frequency
action is "best". The coaching text is built from the chart's own numbers: how wide the
ranges are, how the range that reaches this spot splits between actions, and the price.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

from gto.cards import card_str
from gto.charts import ChartNode, class_combo_count, hand_class, load_chart_set
from gto.engine import Action, GameState, legal_actions
from gto.engine.preflop_tree import current_node
from gto.engine.state import postflop_rank
from gto.settings import POSITIONS

Verdict = Literal["best", "in_mix", "mistake", "forced", "off_chart"]

OPEN_ORDER = ("UTG", "HJ", "CO", "BTN", "SB")


@dataclass(frozen=True)
class PreflopGrade:
    position: str
    situation: str
    hand: list[str]
    hand_class: str
    actions: list[str]
    """Display names of the chart actions, in chart order."""
    freqs: list[float] | None
    """Chart frequency of each action for this hand class (None if forced)."""
    chosen: int
    verdict: Verdict
    verdict_text: str
    range_mix: list[float]
    """How the whole range that reaches this spot splits between the actions."""
    notice: str
    takeaway: str
    chart: dict[str, list[float]] = field(default_factory=dict)
    """Strategy for every class that can reach this node (for the 13x13 grid)."""
    chart_line: str = ""
    meta: dict[str, object] = field(default_factory=dict)
    """Structured spot data for analytics: raises faced, opener seat, hand class."""
    opp_position: str | None = None
    opp_range: dict[str, float] = field(default_factory=dict)
    """When facing a raise: the raiser's range by hand class (chart reach x frequency)."""
    opp_width: float | None = None
    """Share of all 1,326 combos in the raiser's range."""


def _pct(x: float) -> str:
    return f"{x * 100:.0f}%"


def action_name(chart_action: str, raises: int, facing_allin: bool) -> str:
    if chart_action == "fold":
        return "Fold"
    if chart_action == "call":
        return "Call"
    if chart_action == "allin":
        return "Call all-in" if facing_allin else "All-in"
    size = chart_action.removeprefix("raise ").removesuffix("bb")
    verb = {0: "Open", 1: "3-bet", 2: "4-bet"}.get(raises, f"{raises + 1}-bet")
    return f"{verb} to {size}bb"


def pretty_line(line: str, hero_pos: str) -> str:
    """'UTG raise 2bb, CO raise 6bb' -> 'you open to 2bb, CO 3-bets to 6bb' (from UTG's view)."""
    out = []
    level = 0
    for step in [x for x in line.split(", ") if x]:
        who, _, act = step.partition(" ")
        you = who == hero_pos
        subj = "you" if you else who
        if act.startswith("raise "):
            verb = {0: "open", 1: "3-bet", 2: "4-bet"}.get(level, f"{level + 1}-bet")
            verb = verb if you else (verb + "s" if verb == "open" else verb + "s")
            out.append(f"{subj} {verb} to {act.removeprefix('raise ')}")
            level += 1
        elif act == "allin":
            out.append(f"{subj} {'go' if you else 'goes'} all-in")
            level += 1
        elif act == "call":
            out.append(f"{subj} {'call' if you else 'calls'}")
        else:
            out.append(step)
    return ", ".join(out)


def _range_mix(node: ChartNode) -> list[float]:
    total = 0.0
    mix = [0.0] * len(node.actions)
    for cls, freqs in node.strategy.items():
        w = class_combo_count(cls) * node.reach[cls]
        total += w
        for i, f in enumerate(freqs):
            mix[i] += w * f
    return [m / total for m in mix] if total else mix


def _open_pct(chart_id: str, position: str) -> float:
    """Share of all 1,326 combos the chart opens first-in from ``position``."""
    node = load_chart_set(chart_id).node((0,) * OPEN_ORDER.index(position))
    if node is None:
        return 0.0
    raise_i = next(i for i, a in enumerate(node.actions) if a != "fold")
    return sum(class_combo_count(c) * f[raise_i] for c, f in node.strategy.items()) / 1326


FORCED_NOTICE = (
    "This chart only follows heads-up lines: once two players are in, anyone else folds. "
    "Real games have overcalls and squeezes here; v1 keeps every flop heads-up so the "
    "postflop solver (Stage 3) can grade it. Not graded."
)

SQUEEZE_TAKEAWAY = (
    "Facing an open and a call, the caller's range is capped (it would have 3-bet its best "
    "hands) and there is extra dead money, so squeezing pays well, but you need a big size "
    "because two players can continue. Squeeze a strong, mostly linear range (big pairs, "
    "broadways, the better suited aces) and fold most of the rest. The SB almost never flats: it "
    "would play a multiway pot out of position with the BB still to act. The BB closes the "
    "action and gets the best price, so it can call wider."
)
COLD_TAKEAWAY = (
    "Facing an open and a 3-bet before you have acted, you are up against two strong ranges, "
    "and anyone behind you can still wake up. Continue rarely (about 4-7% of hands): 4-bet your "
    "best hands (AA, KK, AK, plus a few big suited hands such as AQs and KQs that block the "
    "strongest calls) and fold almost everything else, including hands you would happily open "
    "or 3-bet. Cold calling is rarer still, mostly medium-to-big pairs: a call can be squeezed "
    "and plays a bloated pot without the initiative."
)


def _takeaway(node: ChartNode) -> str:
    acted = any(part.startswith(f"{node.actor} ") for part in node.line.split(", "))
    if node.raises == 1 and " call" in node.line:
        return SQUEEZE_TAKEAWAY
    if node.raises == 2 and not acted:
        return COLD_TAKEAWAY
    return TAKEAWAY[min(node.raises, 3)]


TAKEAWAY = {
    0: (
        "Opening ranges widen as fewer players are left behind you: you are less likely to run "
        "into a strong hand and more likely to have position after the flop. Hands at the edge "
        "of a range are mostly suited (they make flushes and play well postflop) or contain an "
        "ace or king (blockers). A mixed hand means either choice is fine; Leakproof rounds "
        "mixes to whole combos, so you can play a mix by suit (e.g. open only two of the four "
        "suited combos)."
    ),
    1: (
        "Facing an open, ask three things. How strong is the opener's range (earlier position "
        "is tighter, so continue tighter)? Will you be in position after the flop (in position "
        "you can call more)? What is the price (the BB already has 1bb in and gets the best "
        "price)? 3-bet your strongest hands for value plus some hands that block the opener's "
        "continuing range (suited wheel aces like A5s) as bluffs; flat only where the chart "
        "allows it."
    ),
    2: (
        "Facing a 3-bet, the pot is already large relative to the stacks (low SPR), so continue "
        "with hands that do well there: 4-bet the strongest and a few ace blockers, call with "
        "strong suited hands and pairs, fold the rest. Folding often here is normal: a 3-bet "
        "range is strong."
    ),
    3: (
        "At this depth it is mostly all-in or fold, so it is a pure equity decision: compare "
        "your hand's equity against their 4-bet or shove range with the price above. Premium "
        "pairs and AK continue; holding an ace makes their AA/AK less likely (a blocker)."
    ),
}


def raiser_range(state: GameState) -> tuple[str | None, dict[str, float], float | None]:
    """(seat, range, width) of the last aggressor's chart range; empty if nobody raised."""
    agg = state.last_aggressor
    if agg is None:
        return None, {}, None
    from gto.solver.spot import player_range

    rng = player_range(state, agg)
    width = sum(class_combo_count(c) * w for c, w in rng.items()) / 1326
    return POSITIONS[agg], rng, width


def grade_preflop(state: GameState, action: Action, threshold_pct: float = 10.0) -> PreflopGrade:
    """Grade ``action`` taken by the player to act in ``state`` (a preflop chart decision)."""
    p = state.to_act
    if p is None or state.street != "preflop":
        raise ValueError("not a preflop decision")
    acts = legal_actions(state)
    chosen = acts.index(action)
    pos = POSITIONS[p]
    cards = list(state.hole[p])
    hand = [card_str(c) for c in cards]
    cls = hand_class(*cards)
    node = current_node(state)
    if node is None:
        return PreflopGrade(
            position=pos,
            situation=f"{pos}, third player into a heads-up pot",
            hand=hand,
            hand_class=cls,
            actions=["Fold"],
            freqs=None,
            chosen=0,
            verdict="forced",
            verdict_text="Forced fold (outside the chart's heads-up tree).",
            range_mix=[1.0],
            notice=FORCED_NOTICE,
            takeaway=TAKEAWAY[min(state.raises, 3)],
            meta={"position": pos, "raises": state.raises, "hand_class": cls, "forced": True},
        )

    facing_allin = state.stacks[p] <= state.current_bet - state.street_committed[p]
    opp_pos, opp_rng, opp_width = raiser_range(state)
    names = [action_name(a, node.raises, facing_allin) for a in node.actions]
    freqs = node.freqs(cls)
    mix = _range_mix(node)
    chart_id = state.settings.bet_menu.preflop.chart
    assert chart_id is not None

    # --- verdict --------------------------------------------------------------------------
    plays = ", ".join(
        f"{n.lower()} {_pct(f)}" for n, f in zip(names, freqs or [], strict=False) if f > 0
    )
    if freqs is None:
        verdict: Verdict = "off_chart"
        vtext = (
            f"An earlier choice took {cls} somewhere the chart never goes with "
            "it, so there is no chart answer for this decision (not counted as a mistake)."
        )
    else:
        f = freqs[chosen]
        best = max(range(len(freqs)), key=lambda i: freqs[i])
        if chosen == best or f >= freqs[best] - 1e-9:
            verdict = "best"
            vtext = f"{cls} here plays {plays}."
        elif f * 100 >= threshold_pct:
            verdict = "in_mix"
            vtext = f"{names[chosen]} is part of the mix ({_pct(f)}). The chart plays {plays}."
        else:
            verdict = "mistake"
            how_often = "never" if f == 0 else f"only {_pct(f)} of the time"
            vtext = (
                f"The chart {how_often} chooses {names[chosen]} with {cls} here. It plays {plays}."
            )

    # --- what to notice -------------------------------------------------------------------
    parts: list[str] = []
    if node.raises == 0:
        op = _open_pct(chart_id, pos)
        widths = ", ".join(f"{q} {_open_pct(chart_id, q) * 100:.0f}%" for q in OPEN_ORDER)
        parts.append(
            f"Folded to you in the {pos}. The chart opens {op * 100:.0f}% of all hands from "
            f"here ({widths})."
        )
        situation = f"{pos}, folded to you"
    else:
        agg = state.last_aggressor
        agg_pos = POSITIONS[agg] if agg is not None else "?"
        situation = f"{pos}: {pretty_line(node.line, pos)}"
        if node.raises == 1 and agg_pos in OPEN_ORDER:
            parts.append(
                f"The {agg_pos} opened; this chart opens {_open_pct(chart_id, agg_pos) * 100:.0f}% "
                f"from the {agg_pos}, so expect "
                f"{'a strong, tight' if agg_pos in ('UTG', 'HJ') else 'a wide'} range."
            )
        if agg is not None:
            ip = postflop_rank(p) > postflop_rank(agg)
            parts.append(f"After the flop you would be {'in' if ip else 'out of'} position.")
        to_call = node.to_call_bb
        need = to_call / (node.pot_bb + to_call)
        parts.append(
            f"Calling costs {to_call:g}bb to play for a {node.pot_bb + to_call:g}bb pot, so a "
            f"call needs {need * 100:.0f}% equity before position and later betting."
        )
        if node.raises == 1 and "call" not in node.actions:
            parts.append(
                f"The {pos} has no flat call in this chart: with players still behind or out "
                "of position, a call invites squeezes, so it is 3-bet or fold."
            )
    split = ", ".join(
        f"{n.lower()} {_pct(m)}" for n, m in zip(names, mix, strict=True) if m > 0.005
    )
    if node.computed:
        parts.append(
            "This spot is not in Leakproof's chart (it only covers heads-up lines); the strategy "
            "is computed by the trainer's preflop solver, calibrated against Leakproof. Treat it "
            "as approximate."
        )
    whose = "computed strategy's" if node.computed else "chart's"
    parts.append(f"Of all the hands that reach this spot, the {whose} range goes: {split}.")

    return PreflopGrade(
        position=pos,
        situation=situation,
        hand=hand,
        hand_class=cls,
        actions=names,
        freqs=list(freqs) if freqs is not None else None,
        chosen=chosen,
        verdict=verdict,
        verdict_text=vtext,
        range_mix=mix,
        notice=" ".join(parts),
        takeaway=_takeaway(node),
        chart={c: list(f) for c, f in node.strategy.items()},
        chart_line=node.line,
        opp_position=opp_pos,
        opp_range=opp_rng,
        opp_width=opp_width,
        meta={
            "position": pos,
            "raises": node.raises,
            "hand_class": cls,
            "aggressor": POSITIONS[state.last_aggressor]
            if state.last_aggressor is not None
            else None,
        },
    )
