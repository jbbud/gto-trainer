"""History API: past hands and the leak report."""

from __future__ import annotations

import json
import sqlite3
import threading
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any

from fastapi import APIRouter, HTTPException, Query

from gto.analytics import leak_report

BACKFILL_PER_REQUEST = 25


def history_router(
    conn: sqlite3.Connection,
    lock: threading.Lock,
    view_for: Callable[[int], dict[str, Any]],
    summarize: Callable[[dict[str, Any]], None],
) -> APIRouter:
    """``view_for(hand_id)`` rebuilds a hand view; ``summarize(view)`` stores its summary."""
    router = APIRouter(prefix="/api/history")

    @router.get("/hands")
    def hands(
        limit: Annotated[int, Query(ge=1, le=200)] = 50,
        offset: Annotated[int, Query(ge=0)] = 0,
    ) -> dict[str, Any]:
        with lock:
            missing = [
                r["id"]
                for r in conn.execute(
                    "SELECT id FROM hands WHERE summary_json IS NULL ORDER BY id DESC LIMIT ?",
                    (BACKFILL_PER_REQUEST,),
                )
            ]
        for hid in missing:  # hands from before summaries existed: replay once
            try:
                summarize(view_for(hid))
            except Exception:  # an unreplayable hand must not break the list
                with lock, conn:
                    conn.execute(
                        "UPDATE hands SET summary_json = ? WHERE id = ?",
                        (json.dumps({"status": "unavailable"}), hid),
                    )
        with lock:
            total = conn.execute("SELECT COUNT(*) FROM hands").fetchone()[0]
            rows = conn.execute(
                "SELECT id, code, started_at, finished_at, summary_json FROM hands "
                "ORDER BY id DESC LIMIT ? OFFSET ?",
                (limit, offset),
            ).fetchall()
        items = []
        for r in rows:
            summ = json.loads(r["summary_json"]) if r["summary_json"] else {"status": "unknown"}
            items.append(
                {
                    "id": r["id"],
                    "code": r["code"],
                    "started_at": r["started_at"],
                    "finished_at": r["finished_at"],
                    **summ,
                }
            )
        return {"total": total, "items": items}

    @router.get("/leaks")
    def leaks(
        source: str = "all", days: Annotated[int | None, Query(ge=1)] = None
    ) -> dict[str, Any]:
        if source not in ("all", "table", "drills"):
            raise HTTPException(422, "source must be all, table or drills")
        since = None
        if days is not None:
            since = (datetime.now(UTC) - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%S")
        with lock:
            return leak_report(conn, source, since)

    return router
