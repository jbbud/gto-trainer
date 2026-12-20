"""Bet-menu resolution: turn menu size strings into concrete legal raise-to amounts.

Rules applied, in order, for each menu size:

1. Compute the raw raise-to amount:
   * ``N%``  -> current_bet + N% * (pot + amount to call)   (a first bet: N% of the pot)
   * ``Nx``  -> N * current_bet                            (skipped when there is no bet)
   * ``Nbb`` -> N big blinds
   * ``a``   -> all-in
2. Round half-up to a whole chip.
3. If ``allin_threshold_pct`` is set and the stack left behind after the bet is called
   would be <= that percent of the pot, convert to all-in.
4. At or above the player's maximum, it becomes all-in (label ``'a'``).
5. Below the legal minimum raise-to (or not above the current bet), it is dropped.
6. Duplicate amounts are merged (all-in label wins, otherwise the first menu entry), and
   the result is sorted by amount.
"""

from __future__ import annotations

from fractions import Fraction

from gto.engine.state import SB, GameState, postflop_rank
from gto.settings import BetMenu

ALLIN = "a"


def menu_sizes(state: GameState, player: int) -> tuple[str, ...]:
    """The size strings the menu offers ``player`` at this node (before resolution)."""
    menu: BetMenu = state.settings.bet_menu
    if state.street == "preflop":
        pm = menu.preflop
        if state.raises == 0:
            sizes = pm.sb_open if player == SB else pm.open
        elif state.raises == 1:
            agg = state.last_aggressor
            ip = agg is not None and postflop_rank(player) > postflop_rank(agg)
            sizes = pm.three_bet_ip if ip else pm.three_bet_oop
        elif state.raises == 2:
            sizes = pm.four_bet
        else:
            sizes = pm.five_bet
        allin = pm.allin
    else:
        sm = getattr(menu, state.street)
        if state.raises == 0:
            sizes = sm.bet
        elif menu.raise_cap is not None and state.raises - 1 >= menu.raise_cap:
            sizes = ()
        else:
            sizes = sm.raise_
        allin = sm.allin
    return (*sizes, ALLIN) if allin else tuple(sizes)


def _round_half_up(x: Fraction) -> int:
    return int((x + Fraction(1, 2)).__floor__())


def raw_raise_to(state: GameState, player: int, size: str) -> int | None:
    sc = state.street_committed[player]
    max_to = sc + state.stacks[player]
    if size == ALLIN:
        return max_to
    if size.endswith("%"):
        frac = Fraction(size[:-1]) / 100
        to_call = state.current_bet - sc
        return _round_half_up(state.current_bet + frac * (state.pot + to_call))
    if size.endswith("bb"):
        return _round_half_up(Fraction(size[:-2]) * state.settings.table.bb)
    if size.endswith("x"):
        if state.current_bet == 0:
            return None
        return _round_half_up(Fraction(size[:-1]) * state.current_bet)
    raise ValueError(f"unparseable size {size!r}")


def resolve_raises(state: GameState, player: int) -> list[tuple[str, int]]:
    """(label, raise_to) options, assuming the player is allowed to raise at all."""
    sc = state.street_committed[player]
    max_to = sc + state.stacks[player]
    if max_to <= state.current_bet:
        return []
    min_to = state.current_bet + state.min_raise
    threshold = state.settings.bet_menu.allin_threshold_pct
    out: dict[int, str] = {}
    for size in menu_sizes(state, player):
        to = raw_raise_to(state, player, size)
        if to is None:
            continue
        label = size
        if threshold is not None and to < max_to:
            behind = max_to - to
            pot_if_called = state.pot + (to - sc) + (to - state.current_bet)
            if behind * 100 <= threshold * pot_if_called:
                to = max_to
        if to >= max_to:
            to, label = max_to, ALLIN
        elif to < min_to or to <= state.current_bet:
            continue
        if to not in out or label == ALLIN:
            out[to] = label
    return sorted(((lbl, to) for to, lbl in out.items()), key=lambda t: t[1])
