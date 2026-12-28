"""Spaced repetition of missed and flagged spots.

Items are question tokens (``gto.train``) that rebuild the exact spot. Scheduling is a small
SM-2 variant:

- wrong: back in 10 minutes, ease -0.2 (floor 1.3), streak reset;
- right (best or in the mix): 1 day, then 3 days, then interval x ease; ease +0.1 (cap 3.0);
- an interval of 21+ days counts as mastered (the item still comes back, rarely).
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from gto.train import encode_token

AGAIN = timedelta(minutes=10)
FIRST_INTERVALS = (1.0, 3.0)
EASE_START, EASE_MIN, EASE_MAX = 2.5, 1.3, 3.0
MASTERED_DAYS = 21.0
MISTAKES = {"mistake", "blunder"}


def _iso(t: datetime) -> str:
    return t.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def now() -> datetime:
    return datetime.now(UTC)


@dataclass(frozen=True)
class Schedule:
    due_at: datetime
    interval_days: float
    ease: float
    reps: int
    lapses: int


def next_schedule(
    interval_days: float, ease: float, reps: int, lapses: int, correct: bool, at: datetime
) -> Schedule:
    if not correct:
        return Schedule(at + AGAIN, 0.0, max(EASE_MIN, ease - 0.2), 0, lapses + 1)
    reps += 1
    if reps <= len(FIRST_INTERVALS):
        interval = FIRST_INTERVALS[reps - 1]
    else:
        interval = max(FIRST_INTERVALS[-1], interval_days) * ease
    return Schedule(
        at + timedelta(days=interval), interval, min(EASE_MAX, ease + 0.1), reps, lapses
    )


def _add(
    conn: sqlite3.Connection,
    *,
    token: str,
    source: str,
    source_id: int | None,
    reason: str,
    grade: dict[str, Any],
    spot_key: str | None,
) -> None:
    note = grade.get("verdict_text")
    conn.execute(
        "INSERT INTO review_items (token, source, source_id, reason, street, situation, hand_json, "
        "spot_key, note, due_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
        "ON CONFLICT(token) DO UPDATE SET active = 1, reason = CASE WHEN excluded.reason = "
        "'flagged' THEN 'flagged' ELSE review_items.reason END",
        (
            token,
            source,
            source_id,
            reason,
            grade.get("street", "preflop"),
            grade.get("situation"),
            json.dumps(grade.get("hand")),
            spot_key,
            note,
            _iso(now()),
        ),
    )


def _spot_of_grade(grade: dict[str, Any]) -> str | None:
    meta = grade.get("meta") or {}
    return str(meta["spot"]) if isinstance(meta, dict) and meta.get("spot") else None


def enqueue_decision(
    conn: sqlite3.Connection, decision_id: int, grade: dict[str, Any], flagged: bool = False
) -> bool:
    """Queue a table decision if it was a mistake (or is flagged). Returns True if queued."""
    reason = "flagged" if flagged else ("mistake" if grade.get("verdict") in MISTAKES else None)
    if reason is None:
        return False
    _add(
        conn,
        token=encode_token({"k": "flagged", "d": decision_id}),
        source="decision",
        source_id=decision_id,
        reason=reason,
        grade=grade,
        spot_key=_spot_of_grade(grade),
    )
    return True


def enqueue_train(
    conn: sqlite3.Connection,
    attempt_id: int,
    token: str,
    grade: dict[str, Any],
    spot_key: str | None,
) -> bool:
    if grade.get("verdict") not in MISTAKES:
        return False
    _add(
        conn,
        token=token,
        source="train",
        source_id=attempt_id,
        reason="mistake",
        grade=grade,
        spot_key=spot_key or _spot_of_grade(grade),
    )
    return True


def backfill(conn: sqlite3.Connection) -> int:
    """Queue earlier table mistakes and flags not yet in the queue (idempotent)."""
    n = 0
    rows = conn.execute(
        "SELECT d.id, d.solver_json, d.flagged FROM decisions d WHERE NOT EXISTS ("
        "SELECT 1 FROM review_items r WHERE r.source = 'decision' AND r.source_id = d.id)"
    ).fetchall()
    for r in rows:
        n += enqueue_decision(conn, r["id"], json.loads(r["solver_json"]), bool(r["flagged"]))
    return n


def next_due(conn: sqlite3.Connection) -> sqlite3.Row | None:
    row: sqlite3.Row | None = conn.execute(
        "SELECT * FROM review_items WHERE active = 1 AND due_at <= ? ORDER BY due_at LIMIT 1",
        (_iso(now()),),
    ).fetchone()
    return row


def record(conn: sqlite3.Connection, item: sqlite3.Row, correct: bool, verdict: str) -> Schedule:
    s = next_schedule(
        item["interval_days"], item["ease"], item["reps"], item["lapses"], correct, now()
    )
    conn.execute(
        "UPDATE review_items SET due_at = ?, interval_days = ?, ease = ?, reps = ?, lapses = ?, "
        "last_result = ?, last_reviewed_at = ? WHERE id = ?",
        (
            _iso(s.due_at),
            s.interval_days,
            s.ease,
            s.reps,
            s.lapses,
            verdict,
            _iso(now()),
            item["id"],
        ),
    )
    return s


def stats(conn: sqlite3.Connection) -> dict[str, Any]:
    t = now()
    q = conn.execute
    due_now = q(
        "SELECT COUNT(*) FROM review_items WHERE active = 1 AND due_at <= ?", (_iso(t),)
    ).fetchone()[0]
    due_today = q(
        "SELECT COUNT(*) FROM review_items WHERE active = 1 AND due_at <= ?",
        (_iso(t + timedelta(days=1)),),
    ).fetchone()[0]
    total = q("SELECT COUNT(*) FROM review_items WHERE active = 1").fetchone()[0]
    mastered = q(
        "SELECT COUNT(*) FROM review_items WHERE active = 1 AND interval_days >= ?",
        (MASTERED_DAYS,),
    ).fetchone()[0]
    nxt = q(
        "SELECT MIN(due_at) FROM review_items WHERE active = 1 AND due_at > ?", (_iso(t),)
    ).fetchone()[0]
    return {
        "due_now": due_now,
        "due_today": due_today,
        "total": total,
        "mastered": mastered,
        "next_due_at": nxt,
    }


def pinned_spot_keys(conn: sqlite3.Connection) -> set[str]:
    return {
        r[0]
        for r in conn.execute(
            "SELECT DISTINCT spot_key FROM review_items WHERE active = 1 AND spot_key IS NOT NULL"
        )
    }
