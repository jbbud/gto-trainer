"""Preflop legal actions from a chart set (settings.bet_menu.preflop.chart).

Each engine Action produced here carries the chart's action string as its label ('fold',
'call', 'raise 9bb', 'allin'), so the chart history of a state is recovered from the action
history alone. Decisions the chart does not contain are forced folds (label None), recorded
as index 0 like upstream does.
"""

from __future__ import annotations

from fractions import Fraction

from gto.charts import ChartNode, ChartSet, History, load_chart_set
from gto.engine.state import Action, ActionType, GameState
from gto.settings import POSITIONS


class ChartMismatchError(RuntimeError):
    """The chart and the engine disagree about the game (a data or engine bug)."""


def chart_set(state: GameState) -> ChartSet | None:
    cid = state.settings.bet_menu.preflop.chart
    return None if cid is None else load_chart_set(cid)


def chart_history(state: GameState) -> History:
    """Chart history (action indices, folds included) of the preflop actions so far."""
    cs = chart_set(state)
    if cs is None:
        raise ValueError("settings have no preflop chart")
    hist: History = ()
    for rec in state.history:
        if rec.street != "preflop":
            break
        node = cs.node(hist)
        if node is None:
            if rec.action.type != "fold":
                raise ChartMismatchError(f"non-fold at forced-fold decision {hist}")
            idx = 0
        else:
            if rec.action.label not in node.actions:
                raise ChartMismatchError(f"{rec.action} not in chart actions {node.actions}")
            idx = node.actions.index(rec.action.label)
        hist = (*hist, idx)
    return hist


def current_node(state: GameState) -> ChartNode | None:
    """Chart node for the player to act preflop; None means a forced fold."""
    cs = chart_set(state)
    if cs is None or state.street != "preflop" or state.to_act is None:
        return None
    return cs.node(chart_history(state))


def _bb_to_chips(text: str, bb: int) -> int:
    return int(Fraction(text) * bb)


def chart_actions(state: GameState) -> list[Action]:
    p = state.to_act
    if p is None:
        return []
    node = current_node(state)
    if node is None:
        return [Action("fold")]
    if node.actor != POSITIONS[p]:
        raise ChartMismatchError(f"chart expects {node.actor} to act, engine has {POSITIONS[p]}")
    sc = state.street_committed[p]
    max_to = sc + state.stacks[p]
    out: list[Action] = []
    for a in node.actions:
        if a == "fold":
            out.append(Action("fold", label="fold"))
        elif a == "call":
            out.append(Action("call", to=min(state.current_bet, max_to), label="call"))
        elif a == "allin":
            kind: ActionType = "call" if max_to <= state.current_bet else "raise"
            out.append(Action(kind, to=max_to, label="allin"))
        elif a.startswith("raise ") and a.endswith("bb"):
            to = _bb_to_chips(a[len("raise ") : -2], state.settings.table.bb)
            if not state.current_bet < to < max_to:
                raise ChartMismatchError(f"{a} not a legal raise here (bet {state.current_bet})")
            out.append(Action("raise", to=to, label=a))
        else:
            raise ChartMismatchError(f"unknown chart action {a!r}")
    return out
