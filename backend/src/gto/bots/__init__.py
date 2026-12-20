"""Bot policy (DESIGN.md section 7). Stage 2: preflop chart sampling at dial 0.

A bot looks up the chart node for its actual hand class and samples an action from the
mixed frequencies with the node-keyed draw ``u = node_draw(seed, node_key)``: inverse CDF
over the chart's action order (which is also the legal-action order). The same u at the same
node key always gives the same action for the same strategy, whatever happened before.
Deviation dial, leaks and noise arrive in Stage 4.
"""

from __future__ import annotations

from collections.abc import Sequence

from gto.charts import hand_class
from gto.engine import Action, GameState, legal_actions, node_key
from gto.engine.preflop_tree import current_node
from gto.rng import node_draw


def sample_index(freqs: Sequence[float], u: float) -> int:
    """Inverse CDF: the first index whose cumulative frequency exceeds u."""
    if not 0.0 <= u < 1.0:
        raise ValueError("u must be in [0, 1)")
    cum = 0.0
    last = 0
    for i, f in enumerate(freqs):
        if f <= 0:
            continue
        cum += f
        last = i
        if u < cum:
            return i
    return last  # float rounding: u landed past the final cumulative sum


def bot_action(state: GameState) -> Action:
    """The bot's action at a preflop chart decision (forced fold where the chart has none)."""
    if state.to_act is None:
        raise ValueError("no player to act")
    if state.street != "preflop":
        raise NotImplementedError("postflop bots arrive with the solver in Stage 3")
    acts = legal_actions(state)
    node = current_node(state)
    if node is None:
        return acts[0]  # forced fold
    freqs = node.freqs(hand_class(*state.hole[state.to_act]))
    if freqs is None:
        # Cannot happen for a bot that followed the chart; fold rather than crash.
        return acts[0]
    return acts[sample_index(freqs, node_draw(state.seed, node_key(state)))]
