"""Lookahead prediction, solve priority, and LRU eviction (no real solving)."""

from __future__ import annotations

import threading
import time
from pathlib import Path
from typing import Any

from gto.bots import bot_action
from gto.charts import hand_class
from gto.db import connect
from gto.engine import apply_action, legal_actions, new_hand
from gto.engine.preflop_tree import current_node
from gto.game.lookahead import predicted_spot
from gto.settings import ScenarioSettings
from gto.solver.library import SolutionLibrary
from gto.solver.manager import SolveManager
from gto.solver.spot import spot_for


class _Oracle:
    target_pct = 0.5

    def spot(self, state: Any) -> Any:
        return spot_for(state, self.target_pct)


def test_prediction_matches_chart_play() -> None:
    s0 = ScenarioSettings()
    found = 0
    for seed in range(300):
        pred = predicted_spot(s0, seed, _Oracle())  # type: ignore[arg-type]
        s = new_hand(s0, seed)
        while s.street == "preflop" and not s.is_terminal:
            if s.to_act == s.hero:
                node = current_node(s)
                f = node.freqs(hand_class(*s.hole[s.hero])) if node else None
                if not f:
                    break
                s = apply_action(s, legal_actions(s)[max(range(len(f)), key=lambda i: f[i])])
            else:
                s = apply_action(s, bot_action(s))
        reached = s.street != "preflop" and not s.is_terminal and not s.folded[s.hero]
        assert (pred is not None) == reached
        if pred is not None:
            assert pred.key == spot_for(s).key
            found += 1
    assert found > 10


class _FakeSpot:
    def __init__(self, key: str) -> None:
        self.key, self.label, self.target_pct = key, key, 0.5


class _FakeLibrary:
    def __init__(self) -> None:
        self.order: list[str] = []
        self.gate = threading.Event()

    def lookup(self, spot: Any, touch: bool = True) -> None:
        return None

    def solve(self, spot: Any, progress: Any = None, max_iters: int = 0) -> None:
        if not self.order:
            self.gate.wait(5)  # hold the first solve so the rest queue up
        self.order.append(spot.key)

    def evict(self, max_bytes: int, keep: set[str]) -> list[str]:
        return []

    def flagged_keys(self) -> set[str]:
        return set()


def test_urgent_spot_jumps_the_prefetch_queue() -> None:
    lib = _FakeLibrary()
    m = SolveManager(lib)  # type: ignore[arg-type]
    m.submit(_FakeSpot("first"), priority=10)  # type: ignore[arg-type]
    time.sleep(0.1)
    for k in ("p1", "p2", "p3"):
        m.submit(_FakeSpot(k), priority=20)  # type: ignore[arg-type]
    m.submit(_FakeSpot("p3"), priority=0)  # type: ignore[arg-type]  # the hero needs it now
    lib.gate.set()
    for _ in range(100):
        if len(lib.order) == 4:
            break
        time.sleep(0.05)
    assert lib.order == ["first", "p3", "p1", "p2"]


def test_lru_eviction_respects_keep(tmp_path: Path) -> None:
    conn = connect(tmp_path / "t.sqlite")
    lib = SolutionLibrary(conn, threading.Lock(), tmp_path / "sol")
    for i, key in enumerate(["old", "pinned", "mid", "new"]):
        p = tmp_path / "sol" / f"{key}.bin"
        p.write_bytes(b"x" * 100)
        conn.execute(
            "INSERT INTO spots (key, path, solved_at, last_used) VALUES (?, ?, ?, ?)",
            (key, str(p), "2026-01-01", f"2026-01-0{i + 1}"),
        )
    conn.commit()
    evicted = lib.evict(250, keep={"pinned"})
    assert evicted == ["old", "mid"]
    left = {r["key"] for r in conn.execute("SELECT key FROM spots")}
    assert left == {"pinned", "new"}
    assert not (tmp_path / "sol" / "old.bin").exists()
