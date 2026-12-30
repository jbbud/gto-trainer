"""Background solving with observable progress (DESIGN.md 6.2: solve on demand, progress via SSE).

One worker thread solves queued spots by priority (a solve already uses every core): 0 for a
spot a hand is waiting on, higher numbers for lookahead prefetches. Re-submitting a queued
spot with a more urgent priority moves it up. Each spot's status is kept in memory for the
API: queued -> running (iteration, exploitability) -> done or error. After each solve the
cache is trimmed to ``max_bytes`` (least recently used first), never touching spots that are
queued, running, or referenced by flagged decisions.
"""

from __future__ import annotations

import itertools
import queue
import threading
import time
from dataclasses import dataclass, field, replace
from typing import Any, Literal

from gto.solver.library import SolutionLibrary
from gto.solver.spot import Spot

Status = Literal["queued", "running", "done", "error"]


@dataclass(frozen=True)
class SolveStatus:
    key: str
    label: str
    status: Status
    iteration: int = 0
    exploitability_pct: float | None = None
    target_pct: float = 0.5
    seconds: float = 0.0
    error: str | None = None
    queued_at: float = field(default_factory=time.time)
    iterations_total: int | None = None
    """Multiway solves: the fixed iteration count (they have no exploitability measure)."""

    def to_json(self) -> dict[str, Any]:
        return {
            "key": self.key,
            "label": self.label,
            "status": self.status,
            "iteration": self.iteration,
            "exploitability_pct": self.exploitability_pct,
            "target_pct": self.target_pct,
            "seconds": self.seconds,
            "error": self.error,
            "iterations_total": self.iterations_total,
        }


class SolveManager:
    def __init__(
        self, library: SolutionLibrary, max_iters: int = 1000, max_bytes: int = 10 * 2**30
    ) -> None:
        self.library = library
        self.max_iters = max_iters
        self.max_bytes = max_bytes
        self._status: dict[str, SolveStatus] = {}
        self._priority: dict[str, int] = {}
        self._seq = itertools.count()
        self._queue: queue.PriorityQueue[tuple[int, int, Spot]] = queue.PriorityQueue()
        self._lock = threading.Lock()
        self._changed = threading.Condition(self._lock)
        self._worker = threading.Thread(target=self._run, name="solver", daemon=True)
        self._worker.start()

    def submit(self, spot: Spot, priority: int = 0) -> SolveStatus:
        with self._lock:
            st = self._status.get(spot.key)
            if st is not None and st.status == "queued":
                if priority < self._priority.get(spot.key, priority + 1):
                    self._priority[spot.key] = priority
                    self._queue.put((priority, next(self._seq), spot))  # stale entry skipped
                return st
            if st is not None and st.status in ("running", "done"):
                return st
            if self.library.lookup(spot, touch=False) is not None:
                st = SolveStatus(spot.key, spot.label, "done", target_pct=spot.target_pct)
            else:
                st = SolveStatus(spot.key, spot.label, "queued", target_pct=spot.target_pct)
                self._priority[spot.key] = priority
                self._queue.put((priority, next(self._seq), spot))
            self._status[spot.key] = st
            self._changed.notify_all()
            return st

    def snapshot(self) -> list[SolveStatus]:
        """Queued and running solves, most urgent first."""
        with self._lock:
            active = [s for s in self._status.values() if s.status in ("queued", "running")]
            return sorted(
                active, key=lambda s: (s.status != "running", self._priority.get(s.key, 0))
            )

    def active_keys(self) -> set[str]:
        with self._lock:
            return {k for k, s in self._status.items() if s.status in ("queued", "running")}

    def status(self, key: str) -> SolveStatus | None:
        with self._lock:
            return self._status.get(key)

    def wait_change(self, key: str, last: SolveStatus | None, timeout: float) -> SolveStatus | None:
        """Block until ``key``'s status differs from ``last`` (or timeout)."""
        with self._changed:
            self._changed.wait_for(lambda: self._status.get(key) != last, timeout=timeout)
            return self._status.get(key)

    def _set(self, key: str, **changes: Any) -> None:
        with self._changed:
            self._status[key] = replace(self._status[key], **changes)
            self._changed.notify_all()

    def _run(self) -> None:
        while True:
            prio, _, spot = self._queue.get()
            with self._lock:
                st = self._status.get(spot.key)
                stale = st is None or st.status != "queued" or prio != self._priority.get(spot.key)
            if stale:
                continue
            self._set(spot.key, status="running")
            try:

                def on_progress(m: dict[str, Any], key: str = spot.key) -> None:
                    # multiway solves report iterations and elapsed time (no exploitability)
                    self._set(
                        key,
                        iteration=m["iter"],
                        exploitability_pct=m.get("exploitability_pct"),
                        seconds=m.get("seconds", m.get("elapsed", 0.0)),
                        iterations_total=m.get("of"),
                    )

                self.library.solve(spot, progress=on_progress, max_iters=self.max_iters)
                self._set(spot.key, status="done")
                self.library.evict(
                    self.max_bytes, keep=self.active_keys() | self.library.flagged_keys()
                )
            except Exception as e:  # surfaced to the UI; the worker keeps going
                self._set(spot.key, status="error", error=str(e))
