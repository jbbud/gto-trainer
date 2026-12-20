"""Exact Python port of postflop-solver's action-tree construction (src/action_tree.rs,
``push_actions`` / ``BuildTreeInfo`` / ``merge_bet_actions`` at the pinned commit).

The engine uses it to offer exactly the postflop actions the solver's tree contains, without
spawning the solver. ``tests/test_solver_tree.py`` compares it node by node with the Rust
tree dump. Supported size grammar: "N%" (pot relative), "Nx" (raise: multiple of the
previous bet) and "a" (all-in), comma-separated.

Players: 0 = OOP, 1 = IP. Amounts are street totals in chips, like the engine's raise-to.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, replace
from typing import Literal

Kind = Literal["fold", "check", "call", "bet", "raise", "allin"]
Street = Literal["flop", "turn", "river"]
STREET_ORDER: tuple[Street, ...] = ("flop", "turn", "river")
_KIND_ORDER = {"fold": 1, "check": 2, "call": 3, "bet": 4, "raise": 5, "allin": 6}


@dataclass(frozen=True)
class SAction:
    kind: Kind
    amount: int = 0

    def sort_key(self) -> tuple[int, int]:
        return (_KIND_ORDER[self.kind], self.amount)

    @property
    def label(self) -> str:
        return self.kind if self.kind in ("fold", "check", "call") else f"{self.kind} {self.amount}"


@dataclass(frozen=True)
class Size:
    kind: Literal["pot", "prev", "allin"]
    value: float = 0.0


def parse_sizes(text: str, is_raise: bool) -> tuple[Size, ...]:
    parts = [p.strip() for p in text.split(",")]
    if parts and parts[-1] == "":
        parts.pop()
    out = []
    for p in parts:
        s = p.lower()
        if s.endswith("x"):
            if not is_raise:
                raise ValueError(f"relative size not allowed for bets: {p}")
            v = float(s[:-1])
            if v <= 1.0:
                raise ValueError(f"multiplier must be > 1: {p}")
            out.append(Size("prev", v))
        elif s.endswith("%"):
            out.append(Size("pot", float(s[:-1]) / 100.0))
        elif s == "a":
            out.append(Size("allin"))
        else:
            raise ValueError(f"unsupported bet size {p!r} (use N%, Nx, a)")
    return tuple(out)


@dataclass(frozen=True)
class TreeCfg:
    starting_pot: int
    effective_stack: int
    flop_bet: str
    flop_raise: str
    turn_bet: str
    turn_raise: str
    river_bet: str
    river_raise: str
    add_allin_threshold: float = 1.5
    force_allin_threshold: float = 0.15
    merging_threshold: float = 0.1
    rake_rate: float = 0.0
    rake_cap: float = 0.0

    def sizes(self, street: Street) -> tuple[tuple[Size, ...], tuple[Size, ...]]:
        bet, rai = {
            "flop": (self.flop_bet, self.flop_raise),
            "turn": (self.turn_bet, self.turn_raise),
            "river": (self.river_bet, self.river_raise),
        }[street]
        return parse_sizes(bet, False), parse_sizes(rai, True)

    def to_json(self) -> dict[str, object]:
        return {
            "starting_pot": self.starting_pot,
            "effective_stack": self.effective_stack,
            "flop_bet": self.flop_bet,
            "flop_raise": self.flop_raise,
            "turn_bet": self.turn_bet,
            "turn_raise": self.turn_raise,
            "river_bet": self.river_bet,
            "river_raise": self.river_raise,
            "add_allin_threshold": self.add_allin_threshold,
            "force_allin_threshold": self.force_allin_threshold,
            "merging_threshold": self.merging_threshold,
            "rake_rate": self.rake_rate,
            "rake_cap": self.rake_cap,
        }


def _rnd(x: float) -> int:
    """Rust f64::round: half away from zero."""
    return int(math.floor(x + 0.5)) if x >= 0 else -int(math.floor(-x + 0.5))


@dataclass(frozen=True)
class Node:
    """Position in the abstract tree (cards abstracted away)."""

    street: Street
    player: int | None
    """0/1 at a decision; None at a terminal or a chance node."""
    terminal: bool
    chance: bool
    amount: int
    """Chips each player has matched since the tree started (node.amount upstream)."""
    prev_action: str
    num_bets: int
    allin_flag: bool
    oop_call_flag: bool
    stack: tuple[int, int]
    prev_amount: int
    after_chance_player: int | None = None
    """For chance nodes: who acts next (None: run out to the end)."""


def root(cfg: TreeCfg, street: Street = "flop") -> Node:
    s = cfg.effective_stack
    return Node(street, 0, False, False, 0, "none", 0, False, False, (s, s), 0)


def actions(cfg: TreeCfg, node: Node) -> list[SAction]:
    """The sorted, merged action list at a decision node (= solver action indices)."""
    if node.player is None:
        raise ValueError("not a decision node")
    p = node.player
    o = p ^ 1
    player_stack, opp_stack = node.stack[p], node.stack[o]
    prev_amount = node.prev_amount
    to_call = player_stack - opp_stack
    pot = cfg.starting_pot + 2 * (node.amount + to_call)
    max_amount = opp_stack + prev_amount
    min_amount = max(1, min(prev_amount + to_call, max_amount))
    bet_sizes, raise_sizes = cfg.sizes(node.street)

    acts: list[SAction] = []
    if node.prev_action in ("none", "check", "chance"):
        acts.append(SAction("check"))
        for sz in bet_sizes:
            if sz.kind == "pot":
                acts.append(SAction("bet", _rnd(pot * sz.value)))
            elif sz.kind == "allin":
                acts.append(SAction("allin", max_amount))
            else:
                raise ValueError("relative size on a bet")
        if max_amount <= _rnd(pot * cfg.add_allin_threshold):
            acts.append(SAction("allin", max_amount))
    else:
        acts.append(SAction("fold"))
        acts.append(SAction("call"))
        if not node.allin_flag:
            for sz in raise_sizes:
                if sz.kind == "pot":
                    acts.append(SAction("raise", prev_amount + _rnd(pot * sz.value)))
                elif sz.kind == "prev":
                    acts.append(SAction("raise", _rnd(prev_amount * sz.value)))
                else:
                    acts.append(SAction("allin", max_amount))
            if max_amount <= prev_amount + _rnd(pot * cfg.add_allin_threshold):
                acts.append(SAction("allin", max_amount))

    def above_threshold(amount: int) -> bool:
        new_pot = pot + 2 * (amount - prev_amount)
        return max_amount <= amount + _rnd(new_pot * cfg.force_allin_threshold)

    clamped: list[SAction] = []
    for a in acts:
        if a.kind in ("bet", "raise"):
            c = min(max(a.amount, min_amount), max_amount)
            if above_threshold(c):
                a = SAction("allin", max_amount)
            elif c != a.amount:
                a = SAction(a.kind, c)
        clamped.append(a)

    uniq = sorted(set(clamped), key=SAction.sort_key)
    return _merge(uniq, pot, prev_amount, cfg.merging_threshold)


def _merge(acts: list[SAction], pot: int, offset: int, param: float) -> list[SAction]:
    eps = 1e-12
    cur = 2**31 - 1
    out: list[SAction] = []
    for a in reversed(acts):
        amount = a.amount if a.kind in ("bet", "raise", "allin") else -1
        if amount > 0:
            ratio = (amount - offset) / pot
            cur_ratio = (cur - offset) / pot
            threshold = (cur_ratio - param) / (1.0 + param)
            if ratio < threshold * (1.0 - eps):
                out.append(a)
                cur = amount
        else:
            out.append(a)
    out.reverse()
    return out


def _next_street(street: Street) -> Street | None:
    i = STREET_ORDER.index(street)
    return STREET_ORDER[i + 1] if i + 1 < 3 else None


def step(cfg: TreeCfg, node: Node, action: SAction) -> Node:
    """The child of ``node`` after ``action`` (a decision node), mirroring upstream."""
    if node.player is None:
        raise ValueError("not a decision node")
    p, o = node.player, node.player ^ 1
    to_call = node.stack[p] - node.stack[o]
    amount = node.amount
    num_bets, allin_flag, oop_call_flag = node.num_bets, node.allin_flag, node.oop_call_flag
    stack = list(node.stack)
    prev_amount = node.prev_amount
    nxt = _next_street(node.street)
    after_call: tuple[bool, bool] = (nxt is None, nxt is not None)  # (terminal, chance)

    if action.kind == "fold":
        return replace(node, player=None, terminal=True, chance=False, prev_action="fold")
    if action.kind == "check":
        oop_call_flag = False
        if p == 0:
            return replace(node, player=1, prev_action="check", oop_call_flag=False)
        terminal, chance = after_call
    elif action.kind == "call":
        amount += to_call
        num_bets = 0
        oop_call_flag = p == 0
        stack[p] = stack[o]
        prev_amount = 0
        terminal, chance = after_call
    else:
        amount += to_call
        num_bets += 1
        allin_flag = action.kind == "allin"
        stack[p] -= action.amount - prev_amount + to_call
        prev_amount = action.amount
        return Node(
            node.street,
            o,
            False,
            False,
            amount,
            action.kind,
            num_bets,
            allin_flag,
            oop_call_flag,
            (stack[0], stack[1]),
            prev_amount,
        )
    base = Node(
        node.street,
        None,
        terminal,
        chance,
        amount,
        action.kind,
        num_bets,
        allin_flag,
        oop_call_flag,
        (stack[0], stack[1]),
        prev_amount,
    )
    if chance:
        return replace(base, after_chance_player=None if allin_flag else 0)
    return base


def deal(node: Node) -> Node:
    """Pass a chance node: next street, OOP to act (or still running out after an all-in)."""
    if not node.chance:
        raise ValueError("not a chance node")
    nxt = _next_street(node.street)
    assert nxt is not None
    info = replace(node, street=nxt, chance=False, prev_action="chance")
    if node.allin_flag:
        more = _next_street(nxt) is not None
        return replace(info, player=None, terminal=not more, chance=more)
    return replace(info, player=0)
