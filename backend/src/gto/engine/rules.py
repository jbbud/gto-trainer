"""Pure rules: start a hand, list legal actions, apply an action.

Every function returns a new ``GameState``; nothing is mutated. The engine never samples:
callers (hero input, bots) choose an element of ``legal_actions(state)``.

Conventions
-----------
* Deal is by position: position ``i`` gets ``deck[2i], deck[2i+1]``; the board is
  ``deck[12:17]`` (no burn cards; they carry no information). The deck depends only on
  ``(seed, deck_attempt)``.
* Hero position: drawn from ``derive(seed, "hero_position")`` when settings say "random".
* Legal-action order (stable, used later for inverse-CDF bot sampling):
  fold, check, call, then bets/raises by ascending amount.
* Fold is not offered when check is available.
* Raising is not offered when no other live player could respond (everyone else all-in).
* An all-in raise that is less than a full raise does not reopen betting for players who
  already acted, unless the cumulative increase since their last action is a full raise.
* When at most one player can still bet, remaining streets are dealt out to showdown.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import replace

from gto.cards import DECK, Card
from gto.engine.betting import resolve_raises
from gto.engine.pots import award, build_pots
from gto.engine.state import (
    BB,
    BOARD_SIZE,
    N_PLAYERS,
    SB,
    STREETS,
    Action,
    ActionRecord,
    ActionType,
    GameState,
    HandResult,
)
from gto.evaluator import evaluate
from gto.rng import NodeKey, check_seed, rng_for
from gto.settings import POSITIONS, ScenarioSettings


class IllegalActionError(ValueError):
    pass


# --- dealing -------------------------------------------------------------------------------


def deal_deck(seed: int, deck_attempt: int = 0) -> tuple[Card, ...]:
    deck = list(DECK)
    rng_for(seed, "deck", deck_attempt).shuffle(deck)
    return tuple(deck)


def hero_position(seed: int, settings: ScenarioSettings) -> int:
    pos = settings.hero.position
    if pos == "random":
        return rng_for(seed, "hero_position").randbelow(N_PLAYERS)
    return POSITIONS.index(pos)


def _set[T](t: tuple[T, ...], i: int, v: T) -> tuple[T, ...]:
    return (*t[:i], v, *t[i + 1 :])


def new_hand(
    settings: ScenarioSettings,
    seed: int,
    *,
    stacks: Sequence[int] | None = None,
    deck_attempt: int = 0,
) -> GameState:
    """Deal a hand and post antes and blinds.

    ``stacks`` overrides the per-player starting stacks (default: ``settings.table.stack``
    for everyone). It is recorded in the state, so a snapshot stays self-contained.
    """
    check_seed(seed)
    t = settings.table
    start = tuple(stacks) if stacks is not None else (t.stack,) * N_PLAYERS
    if len(start) != N_PLAYERS or any(s <= 0 for s in start):
        raise ValueError("need 6 positive starting stacks")
    if settings.bet_menu.preflop.chart is not None and any(s != t.stack for s in start):
        raise ValueError("a preflop chart fixes the stacks; use chart=None for custom stacks")
    deck = deal_deck(seed, deck_attempt)
    hole = tuple((deck[2 * i], deck[2 * i + 1]) for i in range(N_PLAYERS))

    stk = list(start)
    committed = [0] * N_PLAYERS
    street_c = [0] * N_PLAYERS
    for i in range(N_PLAYERS):
        a = min(t.ante, stk[i])
        stk[i] -= a
        committed[i] += a
    for i, blind in ((SB, t.sb), (BB, t.bb)):
        b = min(blind, stk[i])
        stk[i] -= b
        committed[i] += b
        street_c[i] += b

    state = GameState(
        settings=settings,
        seed=seed,
        deck_attempt=deck_attempt,
        hero=hero_position(seed, settings),
        starting_stacks=start,
        hole=hole,
        board=(),
        street="preflop",
        stacks=tuple(stk),
        committed=tuple(committed),
        street_committed=tuple(street_c),
        folded=(False,) * N_PLAYERS,
        last_faced=(None,) * N_PLAYERS,
        current_bet=max(street_c),
        min_raise=t.bb,
        raises=0,
        last_aggressor=None,
        to_act=None,
    )
    return _settle(state, after=BB)


# --- queries -------------------------------------------------------------------------------


def _live(state: GameState) -> list[int]:
    return [i for i in range(N_PLAYERS) if not state.folded[i]]


def _actors(state: GameState) -> list[int]:
    """Live players who still have chips behind."""
    return [i for i in _live(state) if state.stacks[i] > 0]


def _needs_action(state: GameState, p: int) -> bool:
    if state.folded[p] or state.stacks[p] == 0:
        return False
    if state.street_committed[p] < state.current_bet:
        return True
    return state.last_faced[p] is None and len(_actors(state)) >= 2


def _next_needing_action(state: GameState, after: int) -> int | None:
    for k in range(1, N_PLAYERS + 1):
        p = (after + k) % N_PLAYERS
        if _needs_action(state, p):
            return p
    return None


def _can_raise(state: GameState, p: int) -> bool:
    if state.stacks[p] <= state.current_bet - state.street_committed[p]:
        return False
    if not any(q != p for q in _actors(state)):
        return False
    lf = state.last_faced[p]
    return lf is None or state.current_bet - lf >= state.min_raise


def legal_actions(state: GameState) -> list[Action]:
    """All menu-legal actions for the player to act, in canonical order.

    Preflop with a chart set, these are exactly the chart's actions at this node (see
    ``preflop_tree``); otherwise they come from the bet-menu size rules.
    """
    p = state.to_act
    if p is None:
        return []
    if state.street == "preflop" and state.settings.bet_menu.preflop.chart is not None:
        from gto.engine.preflop_tree import chart_actions

        return chart_actions(state)
    if state.street != "preflop" and state.settings.bet_menu.postflop == "solver":
        from gto.engine.postflop_tree import solver_actions

        return solver_actions(state)
    sc = state.street_committed[p]
    to_call = state.current_bet - sc
    out: list[Action] = []
    if to_call > 0:
        out.append(Action("fold"))
        limp_banned = (
            state.street == "preflop"
            and state.raises == 0
            and not state.settings.bet_menu.preflop.limp
            and p != BB
        )
        if not limp_banned:
            out.append(Action("call", to=min(state.current_bet, sc + state.stacks[p])))
    else:
        out.append(Action("check"))
    if _can_raise(state, p):
        kind: ActionType = "bet" if state.current_bet == 0 else "raise"
        out.extend(Action(kind, to=to, label=lbl) for lbl, to in resolve_raises(state, p))
    return out


def node_key(state: GameState) -> NodeKey:
    """Key for bot draws: (street, actor position, actor's decision index on this street).

    Deliberately excludes the action history, so counterfactual lines share draws at the
    same (street, actor, nth decision) -- see DESIGN.md section 5 / decision Q3.
    """
    p = state.to_act
    if p is None:
        raise ValueError("no player to act")
    idx = sum(1 for r in state.history if r.street == state.street and r.player == p)
    return (state.street, POSITIONS[p], idx)


# --- transitions ---------------------------------------------------------------------------


def apply_action(state: GameState, action: Action, *, validate: bool = True) -> GameState:
    """Apply ``action`` for the player to act. ``validate=False`` skips the menu check (used
    only by the preflop subgame solver to explore sizes that are not in the chart yet)."""
    p = state.to_act
    if p is None:
        raise IllegalActionError("hand is over")
    if validate and action not in legal_actions(state):
        raise IllegalActionError(f"{action} is not legal for {POSITIONS[p]}")

    stacks, committed, sc = state.stacks, state.committed, state.street_committed
    current_bet, min_raise, raises = state.current_bet, state.min_raise, state.raises
    last_aggressor = state.last_aggressor
    folded = state.folded

    if action.type == "fold":
        folded = _set(folded, p, True)
    elif action.type in ("call", "bet", "raise"):
        assert action.to is not None
        add = action.to - sc[p]
        stacks = _set(stacks, p, stacks[p] - add)
        committed = _set(committed, p, committed[p] + add)
        sc = _set(sc, p, action.to)
        if action.to > current_bet:
            inc = action.to - current_bet
            if inc >= min_raise:
                min_raise = inc
            current_bet = action.to
            raises += 1
            last_aggressor = p

    record = ActionRecord(state.street, p, action, all_in=stacks[p] == 0 and not folded[p])
    new = replace(
        state,
        stacks=stacks,
        committed=committed,
        street_committed=sc,
        folded=folded,
        last_faced=_set(state.last_faced, p, current_bet),
        current_bet=current_bet,
        min_raise=min_raise,
        raises=raises,
        last_aggressor=last_aggressor,
        history=(*state.history, record),
    )
    return _settle(new, after=p)


def _settle(state: GameState, after: int) -> GameState:
    """Find the next actor, or advance streets / finish the hand."""
    while True:
        if len(_live(state)) == 1:
            return _finish(state, showdown=False)
        nxt = _next_needing_action(state, after)
        if nxt is not None:
            return replace(state, to_act=nxt)
        if state.street == "river":
            return _finish(state, showdown=True)
        state = _next_street(state)
        after = SB - 1  # postflop action starts at SB


def _next_street(state: GameState) -> GameState:
    street = STREETS[STREETS.index(state.street) + 1]
    deck = deal_deck(state.seed, state.deck_attempt)
    board = deck[2 * N_PLAYERS : 2 * N_PLAYERS + BOARD_SIZE[street]]
    return replace(
        state,
        street=street,
        board=board,
        street_committed=(0,) * N_PLAYERS,
        last_faced=(None,) * N_PLAYERS,
        current_bet=0,
        min_raise=state.settings.table.bb,
        raises=0,
        last_aggressor=None,
        to_act=None,
    )


def _finish(state: GameState, showdown: bool) -> GameState:
    if showdown:
        while state.street != "river":  # cannot happen; _settle deals streets first
            state = _next_street(state)
        strengths: tuple[int | None, ...] = tuple(
            None if state.folded[i] else evaluate((*state.hole[i], *state.board))
            for i in range(N_PLAYERS)
        )
    else:
        strengths = (None,) * N_PLAYERS
    pots = build_pots(state.committed, state.folded)
    pot_results, payouts = award(pots, strengths, N_PLAYERS)
    result = HandResult(tuple(pot_results), tuple(payouts), showdown, strengths)
    return replace(state, to_act=None, result=result)


# --- replay --------------------------------------------------------------------------------


def replay(
    settings: ScenarioSettings,
    seed: int,
    actions: Iterable[Action],
    *,
    stacks: Sequence[int] | None = None,
    deck_attempt: int = 0,
) -> GameState:
    """Rebuild a state from its seed and the actions taken. Raises on any illegal action."""
    state = new_hand(settings, seed, stacks=stacks, deck_attempt=deck_attempt)
    for a in actions:
        state = apply_action(state, a)
    return state
