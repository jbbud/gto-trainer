"""Python client for the gto-solver JSON-lines process (solver/src/main.rs).

One long-lived subprocess handles requests one at a time (solves are CPU-bound and use all
cores, so there is no point running two). ``solve`` streams progress to a callback.
"""

from __future__ import annotations

import itertools
import json
import os
import subprocess
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

DEFAULT_BIN = Path.home() / ".cache/gto-trainer/solver-target/release/gto-solver"


def solver_bin() -> Path:
    return Path(os.environ.get("GTO_SOLVER_BIN", str(DEFAULT_BIN)))


DEFAULT_MW_BIN = DEFAULT_BIN.with_name("gto-mw-solver")


def mw_solver_bin() -> Path:
    """The multiway solver (solver/src/bin/mw_solver), built alongside gto-solver."""
    return Path(os.environ.get("GTO_MW_SOLVER_BIN", str(DEFAULT_MW_BIN)))


class SolverError(RuntimeError):
    pass


Progress = Callable[[dict[str, Any]], None]


class SolverClient:
    def __init__(self, binary: Path | None = None) -> None:
        self.binary = binary or solver_bin()
        if not self.binary.exists():
            raise SolverError(
                f"solver binary not found at {self.binary}; build it with "
                "`cd solver && CARGO_TARGET_DIR=~/.cache/gto-trainer/solver-target "
                "cargo build --release` or set GTO_SOLVER_BIN"
            )
        self._proc: subprocess.Popen[str] | None = None
        self._lock = threading.Lock()
        self._ids = itertools.count(1)

    def _ensure(self) -> subprocess.Popen[str]:
        if self._proc is None or self._proc.poll() is not None:
            self._proc = subprocess.Popen(
                [str(self.binary)],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
                bufsize=1,
            )
        return self._proc

    def request(self, cmd: str, progress: Progress | None = None, **params: Any) -> dict[str, Any]:
        with self._lock:
            proc = self._ensure()
            assert proc.stdin is not None and proc.stdout is not None
            rid = next(self._ids)
            proc.stdin.write(json.dumps({"id": rid, "cmd": cmd, **params}) + "\n")
            proc.stdin.flush()
            while True:
                line = proc.stdout.readline()
                if not line:
                    self._proc = None
                    raise SolverError(f"solver process exited during {cmd!r}")
                msg = json.loads(line)
                if msg.get("id") != rid:
                    continue
                if msg.get("event") == "progress":
                    if progress is not None:
                        progress(msg)
                    continue
                if not msg.get("ok"):
                    raise SolverError(msg.get("error", "unknown solver error"))
                return dict(msg)

    def close(self) -> None:
        with self._lock:
            if self._proc is not None and self._proc.poll() is None:
                assert self._proc.stdin is not None
                self._proc.stdin.close()
                try:
                    self._proc.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    self._proc.kill()
            self._proc = None

    def __enter__(self) -> SolverClient:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()
