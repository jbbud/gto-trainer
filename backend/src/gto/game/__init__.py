"""A playable hand: hero vs bots.

A hand is fully determined by ``(settings, seed, hero_actions)``: bots are deterministic
given the state (chart preflop, solver postflop), so ``rebuild`` replays the hand from the
hero's choices alone.

Postflop play needs the flop spot solved. Without an oracle, or in settings without a chart
and solver tree, a hand stops when the flop is dealt (the Stage 2 behaviour). With an oracle,
``NeedsSolve`` is raised the first time a postflop decision needs an unsolved spot; the
caller solves it and rebuilds.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import TYPE_CHECKING

from gto.bots import bot_action
from gto.engine import Action, GameState, apply_action, legal_actions, new_hand
from gto.settings import ScenarioSettings

if TYPE_CHECKING:
    from gto.game.postflop import PostflopOracle


def plays_postflop(state: GameState, oracle: PostflopOracle | None) -> bool:
    menu = state.settings.bet_menu
    return oracle is not None and menu.postflop == "solver" and menu.preflop.chart is not None


def is_over(state: GameState, oracle: PostflopOracle | None = None) -> bool:
    """Over for the hero: decided, hero folded (bots need not play on), or, without postflop
    play, the flop was reached."""
    if state.is_terminal or state.folded[state.hero]:
        return True
    if state.street == "preflop":
        return False
    if not plays_postflop(state, oracle):
        return True
    from gto.engine.postflop_tree import is_multiway

    assert oracle is not None
    return is_multiway(state) and not plays_multiway(state, oracle)


def plays_multiway(state: GameState, oracle: PostflopOracle | None) -> bool:
    """Multiway pots are played on unless the settings keep postflop heads-up (as hands
    stored before multiway play do) or the multiway solver is not built."""
    return (
        plays_postflop(state, oracle)
        and not state.settings.scenario.heads_up_postflop
        and oracle is not None
        and oracle.multiway
    )


def _ensure_solved(state: GameState, oracle: PostflopOracle | None) -> None:
    """Before anyone acts postflop, the spot must be solved (raises NeedsSolve)."""
    if oracle is not None and state.street != "preflop" and not state.is_terminal:
        from gto.game.postflop import NeedsSolve

        spot = oracle.spot(state)
        if oracle.library.lookup(spot) is None:
            raise NeedsSolve(spot)


def advance(state: GameState, oracle: PostflopOracle | None = None) -> GameState:
    """Let bots act until it is the hero's turn or the hand is over."""
    from gto.game.postflop import NeedsSolve

    try:
        while not is_over(state, oracle):
            _ensure_solved(state, oracle)
            if state.to_act == state.hero:
                break
            if state.street == "preflop":
                state = apply_action(state, bot_action(state))
            else:
                assert oracle is not None
                state = apply_action(state, oracle.bot_action(state))
    except NeedsSolve as e:
        e.state = state
        raise
    return state


def start(settings: ScenarioSettings, seed: int, oracle: PostflopOracle | None = None) -> GameState:
    return advance(new_hand(settings, seed), oracle)


def hero_act(state: GameState, action: Action, oracle: PostflopOracle | None = None) -> GameState:
    if is_over(state, oracle) or state.to_act != state.hero:
        raise ValueError("it is not the hero's turn")
    return advance(apply_action(state, action), oracle)


def rebuild(
    settings: ScenarioSettings,
    seed: int,
    hero_actions: Sequence[Action],
    oracle: PostflopOracle | None = None,
) -> GameState:
    state = start(settings, seed, oracle)
    for a in hero_actions:
        if a not in legal_actions(state):
            raise ValueError(f"stored hero action {a} is not legal on replay")
        state = hero_act(state, a, oracle)
    return state
