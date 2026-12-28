"""FastAPI app. Run with:  uv run uvicorn gto.api.app:create_app --factory --reload

Drill questions are stateless: the client receives (type, difficulty, seed) plus the
display fields, never the answer. On submit the server regenerates the question from that
identity, grades it, and logs the attempt.
"""

from __future__ import annotations

import json
import sqlite3
import threading
from pathlib import Path
from typing import Annotated, Any

from fastapi import FastAPI, HTTPException
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from gto.api.hands import hands_router, store_summary
from gto.api.history import history_router
from gto.api.review import review_router
from gto.api.train import train_router
from gto.db import connect, db_path_from_env
from gto.drills import DRILLS, GENERATOR_VERSION, generate
from gto.drills.base import MAX_DIFFICULTY, MIN_DIFFICULTY, Question
from gto.drills.grading import (
    DEFAULT_TOLERANCE_PCT,
    MODES,
    AttemptSummary,
    Mode,
    grade,
    next_difficulty,
)
from gto.game.postflop import PostflopOracle
from gto.rng import SEED_MAX, new_seed
from gto.settings import ScenarioSettings
from gto.solver.client import solver_bin
from gto.solver.library import SolutionLibrary
from gto.solver.manager import SolveManager

WEB_DIST = Path(__file__).resolve().parents[4] / "web" / "dist"
RECENT_LIMIT = 20

Difficulty = Annotated[int, Field(ge=MIN_DIFFICULTY, le=MAX_DIFFICULTY)]
Tolerance = Annotated[float, Field(gt=0, le=50)]


class DrillInfo(BaseModel):
    type: str
    name: str
    description: str
    when_used: str


class DrillCatalog(BaseModel):
    drills: list[DrillInfo]
    modes: list[str]
    default_tolerance_pct: float


class QuestionRequest(BaseModel):
    type: str
    mode: Mode
    difficulty: Difficulty | None = None
    """Pin a difficulty; omit for adaptive."""


class QuestionOut(BaseModel):
    type: str
    difficulty: int
    seed: str
    generator_version: int
    prompt: str
    unit: str
    decimals: int
    facts: list[tuple[str, str]]
    cards: dict[str, list[str]]
    target_ms: int
    time_limit_ms: int | None


class AnswerRequest(BaseModel):
    type: str
    difficulty: Difficulty
    seed: str
    mode: Mode
    tolerance_pct: Tolerance = DEFAULT_TOLERANCE_PCT
    answer: float | None
    time_ms: Annotated[int, Field(ge=0)]


class AnswerOut(BaseModel):
    correct: bool
    timed_out: bool
    correct_answer: float
    decimals: int
    unit: str
    error: float | None
    allowed_error: float
    explanation: str
    notice: str
    takeaway: str
    next_difficulty: int


class StatRow(BaseModel):
    type: str
    mode: str
    attempts: int
    correct: int
    accuracy: float
    avg_time_ms: float
    difficulty: int


def _parse_seed(s: str) -> int:
    try:
        seed = int(s)
    except ValueError as e:
        raise HTTPException(422, "seed must be a decimal string") from e
    if not 0 <= seed <= SEED_MAX:
        raise HTTPException(422, "seed out of range")
    return seed


def _check_type(t: str) -> None:
    if t not in DRILLS:
        raise HTTPException(404, f"unknown drill type {t!r}")


def _question_out(q: Question, mode: Mode) -> QuestionOut:
    return QuestionOut(
        type=q.type,
        difficulty=q.difficulty,
        seed=str(q.seed),
        generator_version=GENERATOR_VERSION,
        prompt=q.prompt,
        unit=q.unit,
        decimals=q.decimals,
        facts=list(q.facts),
        cards=q.cards,
        target_ms=q.target_ms,
        time_limit_ms=q.target_ms if mode == "timed" else None,
    )


def create_app(
    db_path: Path | str | None = None,
    *,
    solver: bool = True,
    default_settings: ScenarioSettings | None = None,
    target_pct: float = 0.5,
) -> FastAPI:
    """``solver=False`` (or no solver binary) makes hands stop at the flop (Stage 2 mode).
    ``default_settings`` overrides the settings of fresh hands (tests use a tiny tree)."""
    app = FastAPI(title="GTO Trainer", version="0.1")
    path = Path(db_path) if db_path is not None else db_path_from_env()
    conn = connect(path)
    lock = threading.Lock()
    app.state.db = conn

    def recent(t: str, mode: str) -> list[AttemptSummary]:
        rows = conn.execute(
            "SELECT difficulty, correct, time_ms, time_limit_ms FROM drill_attempts "
            "WHERE type = ? AND mode = ? ORDER BY id DESC LIMIT ?",
            (t, mode, RECENT_LIMIT),
        ).fetchall()
        return [
            AttemptSummary(r["difficulty"], bool(r["correct"]), r["time_ms"], r["time_limit_ms"])
            for r in reversed(rows)
        ]

    @app.get("/api/health")
    def health() -> dict[str, bool]:
        return {"ok": True}

    @app.get("/api/drills")
    def catalog() -> DrillCatalog:
        return DrillCatalog(
            drills=[
                DrillInfo(
                    type=s.type, name=s.name, description=s.description, when_used=s.when_used
                )
                for s in DRILLS.values()
            ],
            modes=list(MODES),
            default_tolerance_pct=DEFAULT_TOLERANCE_PCT,
        )

    @app.post("/api/drills/question")
    def question(req: QuestionRequest) -> QuestionOut:
        _check_type(req.type)
        if req.difficulty is not None:
            d = req.difficulty
        else:
            with lock:
                d = next_difficulty(recent(req.type, req.mode))
        return _question_out(generate(req.type, d, new_seed()), req.mode)

    @app.post("/api/drills/answer")
    def answer(req: AnswerRequest) -> AnswerOut:
        _check_type(req.type)
        q = generate(req.type, req.difficulty, _parse_seed(req.seed))
        g = grade(q, req.mode, req.answer, req.time_ms, req.tolerance_pct)
        params: dict[str, Any] = {
            "generator_version": GENERATOR_VERSION,
            "prompt": q.prompt,
            "facts": q.facts,
            "cards": q.cards,
            "unit": q.unit,
            "tolerance_pct": req.tolerance_pct if req.mode == "estimation" else None,
        }
        with lock:
            with conn:
                conn.execute(
                    "INSERT INTO drill_attempts (type, mode, difficulty, seed, params_json, "
                    "answer, correct_answer, error, allowed_error, correct, time_ms, "
                    "time_limit_ms) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        q.type,
                        req.mode,
                        q.difficulty,
                        str(q.seed),
                        json.dumps(params),
                        req.answer,
                        q.answer,
                        g.error,
                        g.allowed_error,
                        int(g.correct),
                        req.time_ms,
                        q.target_ms,
                    ),
                )
            nd = next_difficulty(recent(q.type, req.mode))
        return AnswerOut(
            correct=g.correct,
            timed_out=g.timed_out,
            correct_answer=q.answer,
            decimals=q.decimals,
            unit=q.unit,
            error=g.error,
            allowed_error=g.allowed_error,
            explanation=q.explanation,
            notice=q.notice,
            takeaway=q.takeaway,
            next_difficulty=nd,
        )

    @app.get("/api/drills/stats")
    def stats() -> list[StatRow]:
        with lock:
            rows: list[sqlite3.Row] = conn.execute(
                "SELECT type, mode, COUNT(*) AS n, SUM(correct) AS c, AVG(time_ms) AS t "
                "FROM drill_attempts GROUP BY type, mode ORDER BY type, mode"
            ).fetchall()
            return [
                StatRow(
                    type=r["type"],
                    mode=r["mode"],
                    attempts=r["n"],
                    correct=r["c"],
                    accuracy=r["c"] / r["n"],
                    avg_time_ms=r["t"],
                    difficulty=next_difficulty(recent(r["type"], r["mode"])),
                )
                for r in rows
            ]

    oracle: PostflopOracle | None = None
    manager: SolveManager | None = None
    if solver and solver_bin().exists():
        sol_dir = (path.parent if str(path) != ":memory:" else Path(".")) / "solutions"
        library = SolutionLibrary(conn, lock, sol_dir)
        oracle = PostflopOracle(library, target_pct=target_pct)
        manager = SolveManager(library)
    app.state.oracle = oracle
    hr = hands_router(conn, lock, oracle, manager, default_settings)
    app.include_router(hr)
    app.include_router(
        history_router(conn, lock, hr.view_for, lambda v: store_summary(conn, lock, v))  # type: ignore[attr-defined]
    )
    app.include_router(train_router(conn, lock, oracle, manager, default_settings))
    app.include_router(review_router(conn, lock, oracle))

    if WEB_DIST.is_dir():
        app.mount("/", StaticFiles(directory=WEB_DIST, html=True), name="web")

    return app
