"""Immutable game-state types.

Players are indexed by position in preflop action order: 0=UTG, 1=HJ, 2=CO, 3=BTN, 4=SB,
5=BB (``gto.settings.POSITIONS``). Seats rotate implicitly: every hand is dealt from the
point of view of positions, and hero's position is drawn from the seed.

Amounts are integer chips (default 1 bb = 100 chips). ``Action.to`` is a "raise-to"
amount: the actor's total contribution on the current street after the action.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

from gto.cards import Card
from gto.settings import POSITIONS, ScenarioSettings

Street = Literal["preflop", "flop", "turn", "river"]
STREETS: tuple[Street, ...] = ("preflop", "flop", "turn", "river")
BOARD_SIZE: dict[Street, int] = {"preflop": 0, "flop": 3, "turn": 4, "river": 5}

ActionType = Literal["fold", "check", "call", "bet", "raise"]
ACTION_TYPES: tuple[ActionType, ...] = ("fold", "check", "call", "bet", "raise")

N_PLAYERS = len(POSITIONS)
SB, BB = 4, 5


def postflop_rank(player: int) -> int:
    """0 for SB (first to act postflop) ... 5 for BTN (last). Also the odd-chip order."""
    return (player - SB) % N_PLAYERS


@dataclass(frozen=True)
class Action:
    type: ActionType
    to: int | None = None
    """Street total after the action, for call/bet/raise. None for fold/check."""
    label: str | None = None
    """Bet-menu size string for bet/raise (e.g. '33%', '3x', '2.5bb', 'a')."""


@dataclass(frozen=True)
class ActionRecord:
    street: Street
    player: int
    action: Action
    all_in: bool


@dataclass(frozen=True)
class PotResult:
    amount: int
    eligible: tuple[int, ...]
    winners: tuple[int, ...]
    shares: tuple[int, ...]
    """Chips won by each entry of ``winners`` (same order)."""


@dataclass(frozen=True)
class HandResult:
    pots: tuple[PotResult, ...]
    payouts: tuple[int, ...]
    """Chips each player collects from the pots (includes returned uncalled bets)."""
    showdown: bool
    strengths: tuple[int | None, ...]
    """eval7 strength per player at showdown; None if folded or no showdown."""


@dataclass(frozen=True)
class GameState:
    settings: ScenarioSettings
    seed: int
    deck_attempt: int
    hero: int
    starting_stacks: tuple[int, ...]
    hole: tuple[tuple[Card, Card], ...]
    board: tuple[Card, ...]
    street: Street
    stacks: tuple[int, ...]
    """Chips behind (not yet committed)."""
    committed: tuple[int, ...]
    """Total put in the pot this hand, including antes and blinds."""
    street_committed: tuple[int, ...]
    folded: tuple[bool, ...]
    last_faced: tuple[int | None, ...]
    """The street's bet level right after this player's last action on the street; None if
    they have not acted on this street. Drives the 'incomplete raise does not reopen' rule."""
    current_bet: int
    min_raise: int
    """Size of the last full raise increment on this street (bb at the start of a street)."""
    raises: int
    """Number of actions on this street that increased the bet (blinds excluded)."""
    last_aggressor: int | None
    to_act: int | None
    history: tuple[ActionRecord, ...] = field(default=())
    result: HandResult | None = None

    @property
    def is_terminal(self) -> bool:
        return self.result is not None

    @property
    def pot(self) -> int:
        return sum(self.committed)

    @property
    def final_stacks(self) -> tuple[int, ...]:
        if self.result is None:
            raise ValueError("hand is not finished")
        return tuple(s + p for s, p in zip(self.stacks, self.result.payouts, strict=True))
