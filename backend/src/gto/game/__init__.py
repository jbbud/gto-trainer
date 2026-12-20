"""A playable hand: hero vs bots, Stage 2 scope (preflop with charts; stop at the flop).

A hand is fully determined by ``(settings, seed, hero_actions)``: bots are deterministic
given the state, so ``rebuild`` replays the hand from the hero's choices alone.
"""

from __future__ import annotations

from collections.abc import Sequence

from gto.bots import bot_action
from gto.engine import Action, GameState, apply_action, legal_actions, new_hand
from gto.settings import ScenarioSettings


def is_over(state: GameState) -> bool:
    """Stage 2: a hand ends when it is decided or when the flop is reached."""
    return state.is_terminal or state.street != "preflop"


def advance(state: GameState) -> GameState:
    """Let bots act until it is the hero's turn or the hand is over."""
    while not is_over(state) and state.to_act != state.hero:
        state = apply_action(state, bot_action(state))
    return state


def start(settings: ScenarioSettings, seed: int) -> GameState:
    return advance(new_hand(settings, seed))


def hero_act(state: GameState, action: Action) -> GameState:
    if is_over(state) or state.to_act != state.hero:
        raise ValueError("it is not the hero's turn")
    return advance(apply_action(state, action))


def rebuild(settings: ScenarioSettings, seed: int, hero_actions: Sequence[Action]) -> GameState:
    state = start(settings, seed)
    for a in hero_actions:
        if a not in legal_actions(state):
            raise ValueError(f"stored hero action {a} is not legal on replay")
        state = hero_act(state, a)
    return state
