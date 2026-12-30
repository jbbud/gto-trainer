"""Postflop legal actions from the solver's action tree (settings.bet_menu.postflop='solver').

The tree is built by the exact Python port in ``gto.solver.tree`` from the street menus and
the pot/stacks when the flop is dealt. Each engine Action carries the tree action's label
('check', 'bet 182', 'allin 9750', ...), so the tree position, and the solver's node path
(action indices plus dealt cards), can be recovered from the hand history alone.
"""

from __future__ import annotations

from gto.engine.state import Action, ActionType, GameState, postflop_rank
from gto.settings import BetMenu
from gto.solver.mwtree import (
    MULTIWAY_CAP,
    MState,
    m_actions,
    m_next_street,
    m_step,
    mroot,
    multiway_config,
)
from gto.solver.tree import Node, SAction, TreeCfg, actions, deal, root, step


class TreeMismatchError(RuntimeError):
    pass


def _sizes(xs: tuple[str, ...]) -> str:
    return ", ".join(xs)


def tree_config(menu: BetMenu, starting_pot: int, effective_stack: int) -> TreeCfg:
    return TreeCfg(
        starting_pot=starting_pot,
        effective_stack=effective_stack,
        flop_bet=_sizes(menu.flop.bet),
        flop_raise=_sizes(menu.flop.raise_),
        turn_bet=_sizes(menu.turn.bet),
        turn_raise=_sizes(menu.turn.raise_),
        river_bet=_sizes(menu.river.bet),
        river_raise=_sizes(menu.river.raise_),
        add_allin_threshold=menu.add_allin_threshold_pct / 100,
        force_allin_threshold=(menu.allin_threshold_pct or 0) / 100,
        merging_threshold=menu.merging_threshold_pct / 100,
    )


def flop_seats(state: GameState) -> list[int]:
    """Players who saw the flop, in postflop order (first to act first)."""
    live = [
        i
        for i in range(len(state.folded))
        if not any(
            r.player == i and r.action.type == "fold" and r.street == "preflop"
            for r in state.history
        )
    ]
    return sorted(live, key=postflop_rank)


def is_multiway(state: GameState) -> bool:
    return state.street != "preflop" and len(flop_seats(state)) > 2


def flop_players(state: GameState) -> tuple[int, int]:
    """(OOP, IP) of the heads-up pot that reached the flop."""
    live = flop_seats(state)
    if len(live) != 2:
        raise TreeMismatchError(f"solver mode needs a heads-up flop, got {len(live)} players")
    a, b = sorted(live, key=postflop_rank)
    return a, b


def _postflop_contrib(state: GameState) -> list[int]:
    """Chips each player put in after the flop, from street totals in the history."""
    per: dict[tuple[str, int], int] = {}
    for r in state.history:
        if r.street != "preflop" and r.action.to is not None:
            per[(r.street, r.player)] = r.action.to
    out = [0] * len(state.stacks)
    for (_, p), to in per.items():
        out[p] += to
    return out


def mw_spot_tree(state: GameState) -> tuple[TreeCfg, list[int]]:
    """(multiway tree config, seats in postflop order) for this hand's multiway flop."""
    seats = flop_seats(state)
    post = _postflop_contrib(state)
    at_flop = [c - x for c, x in zip(state.committed, post, strict=True)]
    stacks = {state.starting_stacks[p] - at_flop[p] for p in seats}
    if len(stacks) != 1:
        raise TreeMismatchError("multiway trees need equal stacks at the flop")
    m = state.settings.bet_menu
    cfg = multiway_config(
        sum(at_flop),
        stacks.pop(),
        m.add_allin_threshold_pct / 100,
        (m.allin_threshold_pct or 0) / 100,
        m.merging_threshold_pct / 100,
    )
    return cfg, seats


def mw_walk(state: GameState) -> tuple[TreeCfg, MState, list[int], list[int]]:
    """Replay a multiway hand's postflop history through the N-player tree.

    Returns (config, current tree state, action indices so far, seats in postflop order).
    """
    cfg, seats = mw_spot_tree(state)
    st: MState | None = mroot(cfg, len(seats))
    hist: list[int] = []
    for r in state.history:
        if r.street == "preflop":
            continue
        while st is not None and st.to_act is None:
            st = m_next_street(st)
        if st is None or st.street != r.street:
            raise TreeMismatchError(f"tree and history disagree about the street at {r}")
        if st.to_act is None or seats[st.to_act] != r.player:
            raise TreeMismatchError(f"tree and history disagree about who acts at {r}")
        acts = m_actions(cfg, st, MULTIWAY_CAP)
        labels = [a.label for a in acts]
        if r.action.label not in labels:
            raise TreeMismatchError(f"{r.action} not in tree actions {labels}")
        i = labels.index(r.action.label)
        hist.append(i)
        st = m_step(st, acts[i])
    if state.to_act is not None:
        while st is not None and st.to_act is None:
            st = m_next_street(st)
        if st is None or st.street != state.street:
            raise TreeMismatchError("tree and engine disagree about the street")
    assert st is not None
    return cfg, st, hist, seats


def spot_tree(state: GameState) -> tuple[TreeCfg, int, int]:
    """(tree config, OOP, IP) for this hand's flop."""
    oop, ip = flop_players(state)
    post = _postflop_contrib(state)
    at_flop = [c - x for c, x in zip(state.committed, post, strict=True)]
    pot = sum(at_flop)
    eff = min(state.starting_stacks[p] - at_flop[p] for p in (oop, ip))
    return tree_config(state.settings.bet_menu, pot, eff), oop, ip


def walk(state: GameState) -> tuple[TreeCfg, Node, list[int], int, int]:
    """Replay the postflop history through the tree.

    Returns (config, current node with chance skipped, solver history, oop, ip). The solver
    history lists the action index at each decision and the card id at each chance node.
    """
    cfg, oop, ip = spot_tree(state)
    node = root(cfg)
    hist: list[int] = []
    board_pos = 3
    for r in state.history:
        if r.street == "preflop":
            continue
        if node.chance:
            hist.append(state.board[board_pos])
            board_pos += 1
            node = deal(node)
        role = 0 if r.player == oop else 1
        if node.player != role:
            raise TreeMismatchError(f"tree expects player {node.player}, history has {role}")
        acts = actions(cfg, node)
        labels = [a.label for a in acts]
        if r.action.label not in labels:
            raise TreeMismatchError(f"{r.action} not in tree actions {labels}")
        i = labels.index(r.action.label)
        hist.append(i)
        node = step(cfg, node, acts[i])
    if node.chance and not node.terminal and state.to_act is not None:
        hist.append(state.board[board_pos])
        node = deal(node)
    return cfg, node, hist, oop, ip


def _to_engine(state: GameState, a: SAction) -> Action:
    p = state.to_act
    assert p is not None
    if a.kind in ("fold", "check"):
        return Action(a.kind, label=a.label)
    max_to = state.street_committed[p] + state.stacks[p]
    if a.kind == "call":
        return Action("call", to=min(state.current_bet, max_to), label=a.label)
    if a.amount > max_to:
        raise TreeMismatchError(f"tree amount {a.amount} exceeds stack {max_to}")
    kind: ActionType = "bet" if state.current_bet == 0 else "raise"
    return Action(kind, to=a.amount, label=a.label)


def solver_actions(state: GameState) -> list[Action]:
    if is_multiway(state):
        cfg, st, _, seats = mw_walk(state)
        if st.to_act is None or seats[st.to_act] != state.to_act:
            raise TreeMismatchError("tree and engine disagree about who acts")
        return [_to_engine(state, a) for a in m_actions(cfg, st, MULTIWAY_CAP)]
    _, node, _, oop, _ = walk(state)
    role = 0 if state.to_act == oop else 1
    if node.player != role:
        raise TreeMismatchError(f"tree expects player {node.player} to act, engine has {role}")
    return [_to_engine(state, a) for a in actions(spot_tree(state)[0], node)]
