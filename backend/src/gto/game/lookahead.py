"""Deal queue with lookahead solving.

Fresh hands are dealt from a queue of pre-generated seeds. The flop of a hand is fixed by its
seed, so for each upcoming hand we predict the preflop line, assuming the hero plays the
chart's most frequent action and the bots play as they will (they are deterministic), and
submit that flop spot for background solving. By the time the hero reaches the flop it is
usually solved already. A wrong prediction only means a progress bar for that hand.
"""

from __future__ import annotations

import threading
from collections import deque

from gto.bots import bot_action
from gto.charts import hand_class
from gto.engine import GameState, apply_action, legal_actions, new_hand
from gto.engine.preflop_tree import current_node
from gto.game import plays_multiway
from gto.game.postflop import PostflopOracle
from gto.rng import new_seed
from gto.settings import POSITIONS, ScenarioSettings
from gto.solver.manager import SolveManager
from gto.solver.spot import Spot

PREFETCH_PRIORITY = 10


def predicted_spot(settings: ScenarioSettings, seed: int, oracle: PostflopOracle) -> Spot | None:
    """The flop spot this hand reaches if the hero plays the chart's top action preflop."""
    s: GameState = new_hand(settings, seed)
    while s.street == "preflop" and not s.is_terminal:
        if s.to_act == s.hero:
            acts = legal_actions(s)
            node = current_node(s)
            freqs = node.freqs(hand_class(*s.hole[s.hero])) if node is not None else None
            if not freqs:
                return None
            s = apply_action(s, acts[max(range(len(freqs)), key=lambda i: freqs[i])])
            if s.folded[s.hero]:
                return None
        else:
            s = apply_action(s, bot_action(s))
    if s.is_terminal or s.folded[s.hero]:
        return None
    if sum(not f for f in s.folded) > 2 and not plays_multiway(s, oracle):
        return None
    return oracle.spot(s)


MAX_TRIES = 50_000


def matches_line(settings: ScenarioSettings, seed: int) -> bool:
    """Does this deal produce the settings' action line before the hero's first decision?"""
    line = settings.scenario.action_line
    if line is None:
        return True
    s = new_hand(settings, seed)
    while s.street == "preflop" and not s.is_terminal and s.to_act != s.hero:
        s = apply_action(s, bot_action(s))
    if s.to_act != s.hero or s.street != "preflop":
        return False
    acted = [r for r in s.history if r.street == "preflop"]
    if line == "open":
        return all(r.action.type == "fold" for r in acted)
    opener = line.split(":", 1)[1]
    raisers = [r for r in acted if r.action.type != "fold"]
    return (
        len(raisers) == 1
        and POSITIONS[raisers[0].player] == opener
        and raisers[0].action.type == "raise"
    )


def find_seed(settings: ScenarioSettings) -> int:
    """A fresh seed whose deal matches the settings' action line (any seed if none)."""
    for _ in range(MAX_TRIES):
        seed = new_seed()
        if matches_line(settings, seed):
            return seed
    raise RuntimeError(f"no deal matched {settings.scenario.action_line!r} in {MAX_TRIES} tries")


class DealQueue:
    """Pre-dealt seeds per settings (seat/line choices change between hands), each upcoming
    hand's predicted flop spot solved in the background."""

    def __init__(self, oracle: PostflopOracle, manager: SolveManager, depth: int = 16) -> None:
        self.oracle = oracle
        self.manager = manager
        self.depth = depth
        self._queues: dict[str, deque[int]] = {}
        self._lock = threading.Lock()

    def next_seed(self, settings: ScenarioSettings) -> int:
        key = settings.hash_hex()
        with self._lock:
            q = self._queues.setdefault(key, deque())
            seed = q.popleft() if q else None
        if seed is None:
            seed = find_seed(settings)
        threading.Thread(target=self._refill, args=(settings, key), daemon=True).start()
        return seed

    def _refill(self, settings: ScenarioSettings, key: str) -> None:
        with self._lock:
            have = len(self._queues.setdefault(key, deque()))
        fresh = [find_seed(settings) for _ in range(max(0, self.depth - have))]
        with self._lock:
            q = self._queues[key]
            q.extend(fresh)
            queued = list(q)
        for pos, seed in enumerate(queued):
            spot = predicted_spot(settings, seed, self.oracle)
            if spot is not None:
                self.manager.submit(spot, priority=PREFETCH_PRIORITY + pos)
