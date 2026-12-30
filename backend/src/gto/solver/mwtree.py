"""Betting trees in the multiway solver's JSON format (solver/src/bin/mw_solver/tree.rs).

The format is card-independent: decisions, "deal the next street" chance nodes, fold and
showdown terminals, each terminal carrying every player's chips put in on the streets the tree
covers. ``export_hu`` converts the heads-up tree of ``gto.solver.tree`` (postflop-solver's tree,
exactly), so the two solvers can be compared on identical trees.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from gto.solver import tree as hu

STREET_INDEX = {"flop": 0, "turn": 1, "river": 2}


def export_hu(cfg: hu.TreeCfg) -> dict[str, Any]:
    """postflop-solver's heads-up tree for ``cfg`` (players: 0 = OOP, 1 = IP)."""
    nodes: list[dict[str, Any]] = []
    s = cfg.effective_stack

    def put(n: hu.Node) -> list[int]:
        return [s - n.stack[0], s - n.stack[1]]

    def build(n: hu.Node, folder: int | None = None) -> int:
        idx = len(nodes)
        nodes.append({})
        if n.terminal:
            if folder is not None:
                nodes[idx] = {"k": "f", "w": folder ^ 1, "x": put(n)}
            else:
                nodes[idx] = {"k": "s", "l": [0, 1], "x": put(n)}
            return idx
        if n.chance:
            nodes[idx] = {"k": "c", "s": STREET_INDEX[n.street], "c": [build(hu.deal(n))]}
            return idx
        assert n.player is not None
        acts = hu.actions(cfg, n)
        children = []
        for a in acts:
            child = hu.step(cfg, n, a)
            children.append(build(child, n.player if a.kind == "fold" else None))
        nodes[idx] = {
            "k": "d",
            "s": STREET_INDEX[n.street],
            "p": n.player,
            "a": [a.label for a in acts],
            "c": children,
        }
        return idx

    build(hu.root(cfg))
    return {"players": 2, "pot": cfg.starting_pot, "stack": s, "nodes": nodes}


@dataclass(frozen=True)
class MState:
    """A point in an N-player betting tree (players 0..n-1 in postflop order: 0 acts first)."""

    street: str
    to_act: int | None
    stacks: tuple[int, ...]
    """Chips behind."""
    street_in: tuple[int, ...]
    """Chips put in on this street."""
    total_in: tuple[int, ...]
    """Chips put in since the tree started."""
    folded: tuple[bool, ...]
    pending: frozenset[int]
    """Players who still have to act this street."""
    bets: int
    """Bets and raises made this street."""
    allin: bool
    """A bet or raise this street was all-in (no more raises)."""

    @property
    def live(self) -> list[int]:
        return [p for p in range(len(self.folded)) if not self.folded[p]]


def mroot(cfg: hu.TreeCfg, players: int) -> MState:
    s = cfg.effective_stack
    z = (0,) * players
    return MState(
        "flop", 0, (s,) * players, z, z, (False,) * players, frozenset(range(players)), 0, False
    )


Cap = int | tuple[int | None, int | None, int | None] | None
"""Bets + raises allowed per street (one number for all streets, or flop/turn/river)."""


def _cap(raise_cap: Cap, street: str) -> int | None:
    if isinstance(raise_cap, tuple):
        return raise_cap[STREET_INDEX[street]]
    return raise_cap


def m_actions(cfg: hu.TreeCfg, st: MState, raise_cap: Cap) -> list[hu.SAction]:
    """Actions at a decision, by postflop-solver's rules generalized to N players (identical
    for two players without a raise cap)."""
    p = st.to_act
    assert p is not None
    bet = max(st.street_in)
    to_call = bet - st.street_in[p]
    pot = cfg.starting_pot + sum(st.total_in) + to_call
    max_amount = st.street_in[p] + st.stacks[p]
    prev_amount = bet
    min_amount = max(1, min(prev_amount + to_call, max_amount))
    nlive = len(st.live)
    bet_sizes, raise_sizes = cfg.sizes(st.street)  # type: ignore[arg-type]
    acts: list[hu.SAction] = []
    if to_call == 0:
        acts.append(hu.SAction("check"))
        for sz in bet_sizes:
            if sz.kind == "pot":
                acts.append(hu.SAction("bet", hu._rnd(pot * sz.value)))
            elif sz.kind == "allin":
                acts.append(hu.SAction("allin", max_amount))
        if max_amount <= hu._rnd(pot * cfg.add_allin_threshold):
            acts.append(hu.SAction("allin", max_amount))
    else:
        acts.append(hu.SAction("fold"))
        acts.append(hu.SAction("call"))
        cap = _cap(raise_cap, st.street)
        capped = cap is not None and st.bets >= cap
        if not st.allin and not capped and max_amount > bet:
            for sz in raise_sizes:
                if sz.kind == "pot":
                    acts.append(hu.SAction("raise", prev_amount + hu._rnd(pot * sz.value)))
                elif sz.kind == "prev":
                    acts.append(hu.SAction("raise", hu._rnd(prev_amount * sz.value)))
                else:
                    acts.append(hu.SAction("allin", max_amount))
            if max_amount <= prev_amount + hu._rnd(pot * cfg.add_allin_threshold):
                acts.append(hu.SAction("allin", max_amount))

    def above_threshold(amount: int) -> bool:
        new_pot = pot + nlive * (amount - prev_amount)
        return max_amount <= amount + hu._rnd(new_pot * cfg.force_allin_threshold)

    clamped: list[hu.SAction] = []
    for a in acts:
        if a.kind in ("bet", "raise"):
            c = min(max(a.amount, min_amount), max_amount)
            if above_threshold(c):
                a = hu.SAction("allin", max_amount)
            elif c != a.amount:
                a = hu.SAction(a.kind, c)
        clamped.append(a)
    uniq = sorted(set(clamped), key=hu.SAction.sort_key)
    return hu._merge(uniq, pot, prev_amount, cfg.merging_threshold)


def m_step(st: MState, action: hu.SAction) -> MState:
    """The state after ``action``; a finished street leaves ``to_act`` None (see m_next)."""
    p = st.to_act
    assert p is not None
    n = len(st.folded)
    stacks, street_in, total_in = list(st.stacks), list(st.street_in), list(st.total_in)
    folded = list(st.folded)
    pending = set(st.pending) - {p}
    bets, allin = st.bets, st.allin
    if action.kind == "fold":
        folded[p] = True
    elif action.kind == "call":
        put = min(max(street_in) - street_in[p], stacks[p])
        stacks[p] -= put
        street_in[p] += put
        total_in[p] += put
    elif action.kind in ("bet", "raise", "allin"):
        put = action.amount - street_in[p]
        stacks[p] -= put
        street_in[p] += put
        total_in[p] += put
        bets += 1
        allin = allin or stacks[p] == 0
        pending = {q for q in range(n) if q != p and not folded[q] and stacks[q] > 0}
    live = [q for q in range(n) if not folded[q]]
    pending = {q for q in pending if not folded[q] and stacks[q] > 0}
    nxt = None
    if len(live) > 1 and pending:
        for k in range(1, n + 1):
            q = (p + k) % n
            if q in pending:
                nxt = q
                break
    return MState(
        st.street,
        nxt,
        tuple(stacks),
        tuple(street_in),
        tuple(total_in),
        tuple(folded),
        frozenset(pending),
        bets,
        allin,
    )


# The multiway menu: one size per street; a bet and one raise on the flop, bet / call / fold on
# the turn and river (each extra option multiplies a 3-way tree: a turn raise means ~2.5x the
# memory and time). All-in thresholds and merging come from the settings' bet menu.
MULTIWAY_BET = {"flop": "33%", "turn": "66%", "river": "75%"}
MULTIWAY_RAISE = "3x"
MULTIWAY_CAP: Cap = (2, 1, 1)


def multiway_config(
    pot: int, stack: int, add_allin: float, force_allin: float, merging: float
) -> hu.TreeCfg:
    return hu.TreeCfg(
        starting_pot=pot,
        effective_stack=stack,
        flop_bet=MULTIWAY_BET["flop"],
        flop_raise=MULTIWAY_RAISE,
        turn_bet=MULTIWAY_BET["turn"],
        turn_raise=MULTIWAY_RAISE,
        river_bet=MULTIWAY_BET["river"],
        river_raise=MULTIWAY_RAISE,
        add_allin_threshold=add_allin,
        force_allin_threshold=force_allin,
        merging_threshold=merging,
    )


def m_next_street(st: MState) -> MState | None:
    """After a finished street (to_act None, 2+ players in): the next street, or None after
    the river. With fewer than two players able to act it runs out (to_act stays None)."""
    nxt = {"flop": "turn", "turn": "river"}.get(st.street)
    if nxt is None:
        return None
    n = len(st.folded)
    can_act = [q for q in st.live if st.stacks[q] > 0]
    z = (0,) * n
    if len(can_act) >= 2:
        return MState(
            nxt, can_act[0], st.stacks, z, st.total_in, st.folded, frozenset(can_act), 0, False
        )
    return MState(nxt, None, st.stacks, z, st.total_in, st.folded, frozenset(), 0, False)


def build_mw(cfg: hu.TreeCfg, players: int, raise_cap: Cap = 2) -> dict[str, Any]:
    """An N-player tree in the solver's JSON format (players 0..n-1 in postflop order). Live
    players must have equal stacks (true for the trainer's preflop lines), so there are no
    side pots: an all-in can only be called or folded to."""
    nodes: list[dict[str, Any]] = []

    def build(st: MState) -> int:
        idx = len(nodes)
        nodes.append({})
        live = st.live
        x = list(st.total_in)
        if len(live) == 1:
            nodes[idx] = {"k": "f", "w": live[0], "x": x}
            return idx
        if st.to_act is None:  # street over
            nst = m_next_street(st)
            if nst is None:
                nodes[idx] = {"k": "s", "l": live, "x": x}
                return idx
            nodes[idx] = {"k": "c", "s": STREET_INDEX[st.street], "c": [build(nst)]}
            return idx
        acts = m_actions(cfg, st, raise_cap)
        children = [build(m_step(st, a)) for a in acts]
        nodes[idx] = {
            "k": "d",
            "s": STREET_INDEX[st.street],
            "p": st.to_act,
            "a": [a.label for a in acts],
            "c": children,
        }
        return idx

    build(mroot(cfg, players))
    return {
        "players": players,
        "pot": cfg.starting_pot,
        "stack": cfg.effective_stack,
        "nodes": nodes,
    }


def combo_index(a: int, b: int) -> int:
    """Index of the two-card combo {a, b} among 1326 (a-major, as the Rust side)."""
    a, b = min(a, b), max(a, b)
    return a * (103 - a) // 2 + b - a - 1


def range_weights(classes: dict[str, float]) -> list[float]:
    """Hand-class weights -> 1326 combo weights (cards 0..51 = rank * 4 + suit)."""
    ranks = "23456789TJQKA"
    out = [0.0] * 1326
    for cls, w in classes.items():
        r1, r2 = ranks.index(cls[0]), ranks.index(cls[1])
        for s1 in range(4):
            for s2 in range(4):
                a, b = r1 * 4 + s1, r2 * 4 + s2
                if a == b:
                    continue
                if len(cls) == 2 and not (r1 == r2 and s1 < s2):
                    continue
                if len(cls) == 3 and ((cls[2] == "s") != (s1 == s2)):
                    continue
                out[combo_index(a, b)] = w
    return out
