"""Spaced-repetition API: the next due spot, answers, and queue stats."""

from __future__ import annotations

import json
import sqlite3
import threading
from typing import Annotated, Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from gto.game.postflop import NeedsSolve, PostflopOracle
from gto.review import MASTERED_DAYS, backfill, next_due, record, stats
from gto.train import TrainError, grade_answer, question_view, state_for


class ReviewAnswer(BaseModel):
    index: Annotated[int, Field(ge=0)]
    time_ms: Annotated[int, Field(ge=0)] = 0


def review_router(
    conn: sqlite3.Connection, lock: threading.Lock, oracle: PostflopOracle | None
) -> APIRouter:
    router = APIRouter(prefix="/api/review")

    def item_info(item: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": item["id"],
            "reason": item["reason"],
            "note": item["note"],
            "first_seen": item["created_at"],
            "reps": item["reps"],
            "lapses": item["lapses"],
            "interval_days": item["interval_days"],
            "last_result": item["last_result"],
        }

    @router.get("/stats")
    def review_stats() -> dict[str, Any]:
        with lock, conn:
            backfill(conn)
            return stats(conn)

    @router.get("/next")
    def review_next() -> dict[str, Any]:
        """The next due spot (skipping, and deactivating, spots that can no longer be rebuilt)."""
        with lock, conn:
            backfill(conn)
        for _ in range(20):
            with lock:
                item = next_due(conn)
            if item is None:
                with lock:
                    return {"item": None, "question": None, "stats": stats(conn)}
            try:
                kind, state = state_for(item["token"], conn)
                if state.street != "preflop" and oracle is None:
                    raise TrainError("postflop review needs the solver")
                view = question_view("review", state, item["token"])
            except (TrainError, NeedsSolve, ValueError) as e:
                with lock, conn:
                    conn.execute(
                        "UPDATE review_items SET active = 0, note = ? WHERE id = ?",
                        (f"retired: {e}", item["id"]),
                    )
                continue
            with lock:
                return {"item": item_info(item), "question": view, "stats": stats(conn)}
        raise HTTPException(500, "could not rebuild any due review spot")

    @router.post("/{item_id}/answer")
    def review_answer(item_id: int, req: ReviewAnswer) -> dict[str, Any]:
        with lock:
            item = conn.execute("SELECT * FROM review_items WHERE id = ?", (item_id,)).fetchone()
        if item is None:
            raise HTTPException(404, "no such review item")
        try:
            _, state = state_for(item["token"], conn)
            g = grade_answer(state, req.index, oracle)
        except (TrainError, NeedsSolve) as e:
            raise HTTPException(422, str(e)) from e
        with lock, conn:
            sched = record(conn, item, bool(g["correct"]), str(g["verdict"]))
            conn.execute(
                "INSERT INTO drill_attempts (type, mode, difficulty, seed, params_json, answer, "
                "correct_answer, error, allowed_error, correct, time_ms, time_limit_ms) "
                "VALUES ('review', 'untimed', 0, ?, ?, ?, ?, ?, 0, ?, ?, NULL)",
                (
                    str(item_id),
                    json.dumps({"verdict": g["verdict"]}),
                    req.index,
                    g["best_index"] if g["best_index"] is not None else -1,
                    g.get("ev_loss_bb"),
                    int(g["correct"]),
                    req.time_ms,
                ),
            )
            st = stats(conn)
        return g | {
            "schedule": {
                "due_at": sched.due_at.isoformat(),
                "interval_days": sched.interval_days,
                "mastered": sched.interval_days >= MASTERED_DAYS,
            },
            "stats": st,
        }

    return router
