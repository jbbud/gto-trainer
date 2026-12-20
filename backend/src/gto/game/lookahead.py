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
from collections.abc import Callable

from gto.bots import bot_action
from gto.charts import hand_class
from gto.engine import GameState, apply_action, legal_actions, new_hand
from gto.engine.preflop_tree import current_node
from gto.game.postflop import PostflopOracle
from gto.rng import new_seed
from gto.settings import ScenarioSettings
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
    return oracle.spot(s)


class DealQueue:
    def __init__(
        self,
        settings: Callable[[], ScenarioSettings],
        oracle: PostflopOracle,
        manager: SolveManager,
        depth: int = 16,
    ) -> None:
        self.settings = settings
        self.oracle = oracle
        self.manager = manager
        self.depth = depth
        self._seeds: deque[int] = deque()
        self._lock = threading.Lock()

    def next_seed(self) -> int:
        with self._lock:
            seed = self._seeds.popleft() if self._seeds else new_seed()
            fresh = []
            while len(self._seeds) < self.depth:
                s = new_seed()
                self._seeds.append(s)
                fresh.append(s)
            queued = list(self._seeds)
        threading.Thread(target=self._prefetch, args=(queued,), daemon=True).start()
        return seed

    def _prefetch(self, seeds: list[int]) -> None:
        settings = self.settings()
        for pos, seed in enumerate(seeds):
            spot = predicted_spot(settings, seed, self.oracle)
            if spot is not None:
                self.manager.submit(spot, priority=PREFETCH_PRIORITY + pos)
