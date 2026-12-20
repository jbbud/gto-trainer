"""Background solving with observable progress (DESIGN.md 6.2: solve on demand, progress via SSE).

One worker thread solves queued spots in order (a solve already uses every core). Each spot's
status is kept in memory for the API: queued -> running (iteration, exploitability) -> done or
error. Submitting a spot that is solved, queued or running is a no-op.
"""

from __future__ import annotations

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
        }


class SolveManager:
    def __init__(self, library: SolutionLibrary, max_iters: int = 1000) -> None:
        self.library = library
        self.max_iters = max_iters
        self._status: dict[str, SolveStatus] = {}
        self._queue: queue.Queue[Spot] = queue.Queue()
        self._lock = threading.Lock()
        self._changed = threading.Condition(self._lock)
        self._worker = threading.Thread(target=self._run, name="solver", daemon=True)
        self._worker.start()

    def submit(self, spot: Spot) -> SolveStatus:
        with self._lock:
            st = self._status.get(spot.key)
            if st is not None and st.status in ("queued", "running", "done"):
                return st
            if self.library.lookup(spot) is not None:
                st = SolveStatus(spot.key, spot.label, "done", target_pct=spot.target_pct)
            else:
                st = SolveStatus(spot.key, spot.label, "queued", target_pct=spot.target_pct)
                self._queue.put(spot)
            self._status[spot.key] = st
            self._changed.notify_all()
            return st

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
            spot = self._queue.get()
            self._set(spot.key, status="running")
            try:

                def on_progress(m: dict[str, Any], key: str = spot.key) -> None:
                    self._set(
                        key,
                        iteration=m["iter"],
                        exploitability_pct=m["exploitability_pct"],
                        seconds=m["seconds"],
                    )

                self.library.solve(spot, progress=on_progress, max_iters=self.max_iters)
                self._set(spot.key, status="done")
            except Exception as e:  # surfaced to the UI; the worker keeps going
                self._set(spot.key, status="error", error=str(e))
