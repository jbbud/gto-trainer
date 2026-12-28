"""Solution library: solved flop spots cached on disk (DESIGN.md 6.2).

Lookup by spot key; solve on demand (with progress) when missing; answer node queries for a
real hand by mapping cards into the canonical (suit-permuted) board the spot was solved on.
"""

from __future__ import annotations

import json
import sqlite3
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from gto.cards import Card
from gto.solver.client import Progress, SolverClient
from gto.solver.spot import Spot, permute

DEFAULT_MAX_ITERS = 1000


@dataclass(frozen=True)
class NodeView:
    """A solved decision node, from the acting player's point of view."""

    player: int
    actions: list[dict[str, Any]]
    hands: list[tuple[Card, Card]]
    """Canonical-suit combos, index-aligned with the arrays below."""
    weights: list[float]
    strategy: list[float]
    """strategy[a * n + h]: frequency of action a with hand h."""
    ev_detail: list[float]
    """ev_detail[a * n + h]: EV (chips) of action a with hand h."""
    equity: list[float]
    opp_hands: list[tuple[Card, Card]] = field(default_factory=list)
    """The opponent's combos at this node (canonical suits) and their reach weights."""
    opp_weights: list[float] = field(default_factory=list)
    opp_equity: list[float] = field(default_factory=list)

    def hand_index(self, real: tuple[Card, Card], perm: tuple[int, int, int, int]) -> int | None:
        want = {permute(real[0], perm), permute(real[1], perm)}
        for i, (a, b) in enumerate(self.hands):
            if {a, b} == want:
                return i
        return None

    def for_hand(self, i: int) -> tuple[list[float], list[float]]:
        n = len(self.hands)
        k = len(self.actions)
        return (
            [self.strategy[a * n + i] for a in range(k)],
            [self.ev_detail[a * n + i] for a in range(k)],
        )


class SolutionLibrary:
    def __init__(self, conn: sqlite3.Connection, lock: threading.Lock, root: Path) -> None:
        self.conn = conn
        self.lock = lock
        self.root = root
        self.root.mkdir(parents=True, exist_ok=True)
        # Two processes: a long solve must not block node queries for other hands.
        self._solve_client: SolverClient | None = None
        self._query_client: SolverClient | None = None

    @property
    def solve_client(self) -> SolverClient:
        if self._solve_client is None:
            self._solve_client = SolverClient()
        return self._solve_client

    @property
    def query_client(self) -> SolverClient:
        if self._query_client is None:
            self._query_client = SolverClient()
        return self._query_client

    def close(self) -> None:
        for c in (self._solve_client, self._query_client):
            if c is not None:
                c.close()

    def path_for(self, spot: Spot) -> Path:
        return self.root / f"{spot.key}.bin"

    def lookup(self, spot: Spot, touch: bool = True) -> Path | None:
        with self.lock:
            row = self.conn.execute("SELECT path FROM spots WHERE key = ?", (spot.key,)).fetchone()
            if row is not None and touch:
                with self.conn:
                    self.conn.execute(
                        "UPDATE spots SET last_used = strftime('%Y-%m-%dT%H:%M:%fZ','now') "
                        "WHERE key = ?",
                        (spot.key,),
                    )
        if row is None:
            return None
        p = Path(row["path"])
        return p if p.exists() else None

    def evict(self, max_bytes: int, keep: set[str]) -> list[str]:
        """Delete least-recently-used solutions until the files fit in ``max_bytes``.
        Spots in ``keep`` (needed by queued hands or flagged decisions) are never evicted."""
        with self.lock:
            rows = self.conn.execute(
                "SELECT key, path FROM spots ORDER BY COALESCE(last_used, solved_at) ASC"
            ).fetchall()
        sized = [(r["key"], Path(r["path"])) for r in rows]
        total = sum(p.stat().st_size for _, p in sized if p.exists())
        evicted: list[str] = []
        for key, p in sized:
            if total <= max_bytes:
                break
            if key in keep:
                continue
            size = p.stat().st_size if p.exists() else 0
            p.unlink(missing_ok=True)
            with self.lock, self.conn:
                self.conn.execute("DELETE FROM spots WHERE key = ?", (key,))
            total -= size
            evicted.append(key)
        return evicted

    def flagged_keys(self) -> set[str]:
        """Spots that must stay cached: behind flagged decisions or queued review items."""
        with self.lock:
            rows = self.conn.execute(
                "SELECT solver_json FROM decisions WHERE flagged = 1"
            ).fetchall()
        from gto.review import pinned_spot_keys

        with self.lock:
            keys = pinned_spot_keys(self.conn)
        for r in rows:
            meta = (json.loads(r["solver_json"]) or {}).get("meta") or {}
            if isinstance(meta, dict) and meta.get("spot"):
                keys.add(str(meta["spot"]))
        return keys

    def solve(
        self, spot: Spot, progress: Progress | None = None, max_iters: int = DEFAULT_MAX_ITERS
    ) -> Path:
        existing = self.lookup(spot, touch=False)
        if existing is not None:
            return existing
        path = self.path_for(spot)
        tmp = path.with_suffix(".partial")
        res = self.solve_client.request(
            "solve",
            progress=progress,
            spec=spot.spec(),
            out=str(tmp),
            max_iters=max_iters,
            target_pct=spot.target_pct,
            compress=True,
            progress_every=10,
        )
        tmp.replace(path)
        with self.lock, self.conn:
            self.conn.execute(
                "INSERT OR REPLACE INTO spots (key, path, solved_at, exploitability, label, "
                "spec_json, seconds, bytes, iterations, last_used, origin_json) "
                "VALUES (?, ?, strftime('%Y-%m-%dT%H:%M:%fZ','now'), ?, ?, ?, ?, ?, ?, "
                "strftime('%Y-%m-%dT%H:%M:%fZ','now'), ?)",
                (
                    spot.key,
                    str(path),
                    res["exploitability_pct"],
                    spot.label,
                    json.dumps(spot.spec()),
                    res["seconds"],
                    res["bytes"],
                    res["iters"],
                    spot.origin,
                ),
            )
        return path

    def query(self, spot: Spot, history: list[int]) -> dict[str, Any]:
        """Raw node query. ``history`` uses REAL card ids at chance steps; they are mapped."""
        path = self.lookup(spot)
        if path is None:
            raise LookupError(f"spot {spot.key} is not solved")
        decisions = _decision_mask(spot, history)
        mapped = [
            permute(h, spot.perm) if is_card else h
            for h, is_card in zip(history, decisions, strict=True)
        ]
        return self.query_client.request("query", path=str(path), history=mapped)

    def node(self, spot: Spot, history: list[int]) -> NodeView | None:
        r = self.query(spot, history)
        if r["node"] != "player":
            return None
        return NodeView(
            player=r["player"],
            actions=r["actions"],
            hands=[(h[0], h[1]) for h in r["hands"]],
            weights=r["weights"],
            strategy=r["strategy"],
            ev_detail=r["ev_detail"],
            equity=r["equity"],
            opp_hands=[(h[0], h[1]) for h in r.get("opp_hands", [])],
            opp_weights=r.get("opp_weights", []),
            opp_equity=r.get("opp_equity", []),
        )


def _decision_mask(spot: Spot, history: list[int]) -> list[bool]:
    """Which history entries are card ids (chance) rather than action indices."""
    from gto.solver.tree import actions, deal, root, step

    node = root(spot.tree)
    out = []
    for h in history:
        if node.chance:
            out.append(True)
            node = deal(node)
            continue
        out.append(False)
        node = step(spot.tree, node, actions(spot.tree, node)[h])
    return out
