"""Spaced repetition: scheduling and the review API."""

from __future__ import annotations

import json
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from gto.api.app import create_app
from gto.review import next_schedule

T0 = datetime(2026, 1, 1, tzinfo=UTC)


def test_schedule() -> None:
    s = next_schedule(0, 2.5, 0, 0, correct=False, at=T0)
    assert s.due_at == T0 + timedelta(minutes=10) and s.ease == pytest.approx(2.3) and s.lapses == 1
    s1 = next_schedule(0, 2.5, 0, 0, True, T0)
    assert s1.interval_days == 1 and s1.reps == 1
    s2 = next_schedule(s1.interval_days, s1.ease, s1.reps, 0, True, T0)
    assert s2.interval_days == 3
    s3 = next_schedule(s2.interval_days, s2.ease, s2.reps, 0, True, T0)
    assert s3.interval_days == pytest.approx(3 * 2.7)
    assert next_schedule(0, 1.3, 0, 0, False, T0).ease == 1.3  # floor
    assert next_schedule(30, 3.0, 5, 0, True, T0).ease == 3.0  # cap


@pytest.fixture
def client(tmp_path: Path) -> Iterator[TestClient]:
    with TestClient(create_app(tmp_path / "t.sqlite", solver=False)) as c:
        yield c


def test_missed_quiz_spots_come_back(client: TestClient) -> None:
    assert client.get("/api/review/stats").json()["due_now"] == 0
    assert client.get("/api/review/next").json()["item"] is None
    best = None
    for _ in range(30):  # shove everything until something is a mistake
        q = client.get("/api/train/preflop/question").json()
        g = client.post(
            "/api/train/answer", json={"token": q["token"], "index": len(q["legal"]) - 1}
        ).json()
        if g["verdict"] == "mistake":
            best = g["best_index"]
            break
    assert best is not None
    st = client.get("/api/review/stats").json()
    assert st["due_now"] == 1 and st["total"] == 1
    r = client.get("/api/review/next").json()
    assert r["question"]["kind"] == "review" and r["item"]["reason"] == "mistake"
    assert r["question"]["hand"] == q["hand"]
    # the first grade's text names the answer: never sent with the question
    assert "note" not in r["item"] and g["verdict_text"] not in json.dumps(r)
    # answer it right: pushed out a day
    a = client.post(
        f"/api/review/{r['item']['id']}/answer",
        json={"token": r["question"]["token"], "index": best},
    ).json()
    assert a["correct"] and a["schedule"]["interval_days"] == 1
    assert a["first_note"] == g["verdict_text"]  # shown after answering
    assert a["stats"]["due_now"] == 0 and client.get("/api/review/next").json()["item"] is None
    # review attempts do not count in the leak report or create new items
    assert client.get("/api/review/stats").json()["total"] == 1


def test_wrong_review_answer_comes_back_soon(client: TestClient) -> None:
    for _ in range(30):
        q = client.get("/api/train/preflop/question").json()
        g = client.post(
            "/api/train/answer", json={"token": q["token"], "index": len(q["legal"]) - 1}
        ).json()
        if g["verdict"] == "mistake":
            break
    r = client.get("/api/review/next").json()
    a = client.post(
        f"/api/review/{r['item']['id']}/answer",
        json={"token": r["question"]["token"], "index": len(q["legal"]) - 1},
    ).json()
    assert not a["correct"] and a["schedule"]["interval_days"] == 0
    due = datetime.fromisoformat(a["schedule"]["due_at"])
    assert timedelta(minutes=9) < due - datetime.now(UTC) <= timedelta(minutes=10)


def test_flag_queues_a_table_decision(client: TestClient) -> None:
    for _ in range(40):
        v = client.post("/api/hands", json={}).json()
        if v["status"] == "your_turn":
            break
    v = client.post(
        f"/api/hands/{v['id']}/act",
        json={"index": 0, "decision": 0},
    ).json()
    before = client.get("/api/review/stats").json()["total"]
    client.post(f"/api/hands/{v['id']}/decisions/0/flag", json={"flagged": True})
    after = client.get("/api/review/stats").json()
    assert after["total"] == before + (0 if v["grades"][0]["verdict"] == "mistake" else 1)
    r = client.get("/api/review/next").json()
    assert r["item"]["reason"] == "flagged" and r["question"]["kind"] == "review"


def test_answer_for_a_different_spot_is_refused(client: TestClient) -> None:
    """A stale page must not grade one spot with an answer meant for another."""
    for _ in range(60):
        q = client.get("/api/train/preflop/question").json()
        last = len(q["legal"]) - 1
        g = client.post("/api/train/answer", json={"token": q["token"], "index": last}).json()
        if g["verdict"] == "mistake" and client.get("/api/review/stats").json()["total"] >= 2:
            break
    r = client.get("/api/review/next").json()
    other = client.get("/api/train/preflop/question").json()["token"]
    bad = client.post(f"/api/review/{r['item']['id']}/answer", json={"token": other, "index": 0})
    assert bad.status_code == 409
    item = client.get("/api/review/next").json()["item"]
    assert item["id"] == r["item"]["id"] and item["lapses"] == 0  # nothing was recorded
