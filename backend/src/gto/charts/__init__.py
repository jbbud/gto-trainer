"""Preflop chart sets (DESIGN.md 6.1): versioned, read-only data keyed by action history.

A chart set is a tree of heads-up preflop decisions. Each node is identified by its
``history``: the index of the action taken at every preflop decision so far, folds included.
Decisions the chart does not contain are forced folds (the chart only follows lines with at
most two voluntary players, so a third player who could come in folds).

Chart sets are immutable once shipped: a new version gets a new id, so a stored hand that
names a chart id always replays identically.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from functools import cache
from importlib import resources

from gto.cards import RANKS, Card, rank_of, suit_of

History = tuple[int, ...]


@dataclass(frozen=True)
class ChartGame:
    players: int
    sb: int
    bb: int
    ante: int
    stack: int


@dataclass(frozen=True)
class ChartSetInfo:
    id: str
    folder: str
    game: ChartGame
    attribution: str
    license_url: str
    overlay: str | None = None
    """File in gto/charts/data with computed nodes added on top (spots the base chart omits)."""


CHART_SETS: dict[str, ChartSetInfo] = {
    "leakproof-6max-100bb-norake-1.0.0": ChartSetInfo(
        id="leakproof-6max-100bb-norake-1.0.0",
        folder="leakproof-6max-100bb-norake-1.0.0",
        game=ChartGame(players=6, sb=50, bb=100, ante=0, stack=10_000),
        attribution=(
            "Preflop ranges: Leakproof 6max-100bb-norake 1.0.0 "
            "(https://github.com/a-hanamoto/leakproof-preflop-ranges), CC BY 4.0"
        ),
        license_url="https://creativecommons.org/licenses/by/4.0/",
    ),
}


def _with_overlay(base: str, overlay: str, what: str) -> None:
    """Register ``<base>+<overlay>``: the base chart plus overlay-<overlay>.json's nodes.
    Overlays are immutable once released (old hands replay against the one they used)."""
    info = CHART_SETS[base]
    cid = f"{base}+{overlay}"
    CHART_SETS[cid] = ChartSetInfo(
        id=cid,
        folder=info.folder,
        game=info.game,
        attribution=f"{info.attribution}; {what} computed by this trainer (approximate)",
        license_url=info.license_url,
        overlay=f"overlay-{overlay}.json",
    )


_with_overlay(
    "leakproof-6max-100bb-norake-1.0.0", "computed-1", "squeeze spots and omitted replies"
)
_with_overlay(
    "leakproof-6max-100bb-norake-1.0.0",
    "computed-2",
    "squeeze spots, cold 4-bet spots and omitted replies",
)
DEFAULT_CHART = "leakproof-6max-100bb-norake-1.0.0+computed-2"


@dataclass(frozen=True)
class ChartNode:
    history: History
    actor: str
    line: str
    raises: int
    pot_bb: float
    to_call_bb: float
    actions: tuple[str, ...]
    """Upstream action strings: 'fold', 'call', 'raise 9bb' (raise to 9bb), 'allin'."""
    strategy: dict[str, tuple[float, ...]]
    """Hand class -> frequency per action (sums to 1). Only classes that can reach here."""
    reach: dict[str, float]
    source: str = "leakproof"
    """'leakproof', or 'computed: ...' for overlay nodes from the trainer's preflop solver."""

    @property
    def computed(self) -> bool:
        return self.source.startswith("computed")

    def freqs(self, hand_class: str) -> tuple[float, ...] | None:
        return self.strategy.get(hand_class)


@dataclass(frozen=True)
class ChartSet:
    info: ChartSetInfo
    nodes: dict[History, ChartNode]

    def node(self, history: History) -> ChartNode | None:
        return self.nodes.get(history)


@cache
def load_chart_set(chart_id: str) -> ChartSet:
    if chart_id not in CHART_SETS:
        raise ValueError(f"unknown chart set {chart_id!r}; known: {sorted(CHART_SETS)}")
    info = CHART_SETS[chart_id]
    data = resources.files("gto.charts.data")
    raw = json.loads(data.joinpath(info.folder, "nodes.json").read_text("utf-8"))
    base_count = len(raw)
    if info.overlay is not None:
        raw = raw + json.loads(data.joinpath(info.overlay).read_text("utf-8"))["nodes"]
    nodes: dict[History, ChartNode] = {}
    for k, n in enumerate(raw):
        hist = tuple(int(i) for i in n["history"])
        actions = tuple(str(a) for a in n["actions"])
        strat: dict[str, tuple[float, ...]] = {}
        reach: dict[str, float] = {}
        for cls, v in n["classes"].items():
            s = [float(x) for x in v["strategy"]]
            if len(s) != len(actions) or any(x < 0 for x in s) or abs(sum(s) - 1) > 1e-4:
                raise ValueError(f"bad strategy for {cls} at {n['line']!r}")
            total = sum(s)
            strat[cls] = tuple(x / total for x in s)
            reach[cls] = float(v["reach"])
        if hist in nodes:
            raise ValueError(f"duplicate chart node {hist}")
        nodes[hist] = ChartNode(
            history=hist,
            actor=n["actor"],
            line=n["line"],
            raises=int(n["raises"]),
            pot_bb=float(n["pot_bb"]),
            to_call_bb=float(n["to_call_bb"]),
            actions=actions,
            strategy=strat,
            reach=reach,
            source=n.get("source", "leakproof") if k >= base_count else "leakproof",
        )
    return ChartSet(info, nodes)


def hand_class(c1: Card, c2: Card) -> str:
    """'AKs', 'AKo' or 'AA' (higher rank first)."""
    r1, r2 = rank_of(c1), rank_of(c2)
    if r1 == r2:
        return RANKS[r1] * 2
    hi, lo = max(r1, r2), min(r1, r2)
    return RANKS[hi] + RANKS[lo] + ("s" if suit_of(c1) == suit_of(c2) else "o")


def class_combo_count(cls: str) -> int:
    return 6 if len(cls) == 2 else (4 if cls.endswith("s") else 12)


ALL_CLASSES: tuple[str, ...] = tuple(
    RANKS[max(i, j)] + RANKS[min(i, j)] + ("" if i == j else ("s" if i > j else "o"))
    for i in range(12, -1, -1)
    for j in range(12, -1, -1)
)
"""The 169 classes in 13x13 grid order: row i, column j; suited above the diagonal."""
