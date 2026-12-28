"""Training API (Stage 6): preflop quiz, postflop spot drills, flagged-decision replay."""

from __future__ import annotations

import json
import sqlite3
import threading
from collections import Counter
from typing import Annotated, Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from gto.bots import bot_action
from gto.engine import apply_action, new_hand
from gto.game.opponent import opponent_range
from gto.game.postflop import NeedsSolve, PostflopOracle
from gto.review import enqueue_train
from gto.rng import new_seed
from gto.settings import ScenarioSettings
from gto.solver.manager import SolveManager
from gto.solver.spot import spot_for
from gto.train import (
    SITUATIONS,
    TrainError,
    decode_token,
    drillable_spots,
    flagged_list,
    flagged_question,
    grade_answer,
    postflop_question,
    preflop_question,
    question_view,
    state_for,
)

PREPARE_PRIORITY = 50


class AnswerRequest(BaseModel):
    token: str
    index: Annotated[int, Field(ge=0)]
    time_ms: Annotated[int, Field(ge=0)] = 0
    accept_threshold_pct: Annotated[float, Field(ge=0, le=100)] = 10.0
    within_mix_pct: Annotated[float, Field(ge=0, le=100)] = 10.0


class PrepareRequest(BaseModel):
    count: Annotated[int, Field(ge=1, le=50)] = 5
    matchup: str | None = None


def train_router(
    conn: sqlite3.Connection,
    lock: threading.Lock,
    oracle: PostflopOracle | None,
    manager: SolveManager | None,
    default_settings: ScenarioSettings | None = None,
) -> APIRouter:
    router = APIRouter(prefix="/api/train")

    def fail(e: Exception) -> HTTPException:
        return HTTPException(422, str(e))

    @router.get("/preflop/question")
    def preflop_q(position: str | None = None, situation: str | None = None) -> dict[str, Any]:
        if situation is not None and situation not in SITUATIONS:
            raise HTTPException(422, f"situation must be one of {sorted(SITUATIONS)}")
        try:
            state, token = preflop_question(new_seed(), position or None, situation or None)
        except TrainError as e:
            raise fail(e) from e
        return question_view("preflop", state, token)

    @router.get("/postflop/matchups")
    def matchups() -> dict[str, Any]:
        with lock:
            rows = drillable_spots(conn)
        counts = Counter((r["label"] or "").split(":")[0] for r in rows)
        active = manager.snapshot() if manager is not None else []
        return {
            "enabled": oracle is not None,
            "matchups": [{"matchup": m, "spots": n} for m, n in counts.most_common()],
            "solving": len(active),
        }

    @router.get("/postflop/question")
    def postflop_q(matchup: str | None = None) -> dict[str, Any]:
        if oracle is None:
            raise HTTPException(503, "postflop drills need the solver binary")
        try:
            state, token = postflop_question(new_seed(), oracle, conn, matchup or None)
        except (TrainError, NeedsSolve) as e:
            raise fail(e) from e
        return question_view("postflop", state, token)

    @router.post("/postflop/prepare")
    def prepare(req: PrepareRequest) -> dict[str, Any]:
        """Queue solves for spots that come up in real play (bot-only hands to the flop)."""
        if oracle is None or manager is None:
            raise HTTPException(503, "needs the solver binary")
        settings = default_settings or ScenarioSettings()
        queued: list[str] = []
        for _ in range(req.count * 60):
            if len(queued) >= req.count:
                break
            s = new_hand(settings, new_seed())
            while s.street == "preflop" and not s.is_terminal:
                s = apply_action(s, bot_action(s))
            if s.is_terminal:
                continue
            spot = spot_for(s, oracle.target_pct)
            if req.matchup and spot.label.split(":")[0] != req.matchup:
                continue
            if oracle.library.lookup(spot, touch=False) is not None or spot.key in queued:
                continue
            manager.submit(spot, priority=PREPARE_PRIORITY)
            queued.append(spot.key)
        return {"queued": len(queued), "minutes_estimate": round(len(queued) * 3.3, 1)}

    @router.get("/flagged")
    def flagged() -> list[dict[str, Any]]:
        with lock:
            return flagged_list(conn)

    @router.get("/flagged/{decision_id}/question")
    def flagged_q(decision_id: int) -> dict[str, Any]:
        try:
            with lock:
                state, token = flagged_question(conn, decision_id)
        except TrainError as e:
            raise HTTPException(404, str(e)) from e
        return question_view("flagged", state, token)

    @router.get("/opponent-range")
    def train_opponent_range(token: str) -> dict[str, Any]:
        """Study mode: the opponent's range at this question's decision (null if none)."""
        try:
            _, state = state_for(token, conn)
            return {"range": opponent_range(state, oracle)}
        except (TrainError, NeedsSolve) as e:
            raise fail(e) from e

    @router.post("/answer")
    def answer(req: AnswerRequest) -> dict[str, Any]:
        try:
            kind, state = state_for(req.token, conn)
            g = grade_answer(state, req.index, oracle, req.accept_threshold_pct, req.within_mix_pct)
        except (TrainError, NeedsSolve) as e:
            raise fail(e) from e
        # the range grids are large and not needed for the leak report
        stored = {k: v for k, v in g.items() if k not in ("chart", "chart_reach")}
        params = {
            "token": req.token,
            "street": state.street,
            "situation": g.get("situation"),
            "hand": g.get("hand"),
            "verdict": g["verdict"],
            "grade": stored,
        }
        with lock, conn:
            cur = conn.execute(
                "INSERT INTO drill_attempts (type, mode, difficulty, seed, params_json, answer, "
                "correct_answer, error, allowed_error, correct, time_ms, time_limit_ms) "
                "VALUES (?, 'untimed', 0, ?, ?, ?, ?, ?, 0, ?, ?, NULL)",
                (
                    f"train_{kind}",
                    req.token[:64],
                    json.dumps(params),
                    req.index,
                    g["best_index"] if g["best_index"] is not None else -1,
                    g.get("ev_loss_bb"),
                    int(g["correct"]),
                    req.time_ms,
                ),
            )
            tok = decode_token(req.token)
            enqueue_train(
                conn,
                int(cur.lastrowid or 0),
                req.token,
                g,
                str(tok["o"]) if tok.get("k") == "postflop" else None,
            )
        return g | {"train_kind": kind}

    @router.get("/stats")
    def stats() -> list[dict[str, Any]]:
        with lock:
            rows = conn.execute(
                "SELECT type, COUNT(*) AS n, SUM(correct) AS c, AVG(error) AS loss "
                "FROM drill_attempts WHERE type LIKE 'train_%' GROUP BY type"
            ).fetchall()
        return [
            {
                "kind": r["type"].removeprefix("train_"),
                "attempts": r["n"],
                "correct": r["c"],
                "accuracy": r["c"] / r["n"],
                "avg_ev_loss_bb": r["loss"],
            }
            for r in rows
        ]

    return router
