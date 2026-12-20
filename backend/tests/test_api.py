from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from gto.api.app import create_app
from gto.drills import generate


@pytest.fixture
def client(tmp_path: Path) -> Iterator[TestClient]:
    with TestClient(create_app(tmp_path / "t.sqlite", solver=False)) as c:
        yield c


def test_catalog(client: TestClient) -> None:
    r = client.get("/api/drills").json()
    assert {d["type"] for d in r["drills"]} >= {"pot_odds", "combos", "hand_equity"}
    assert r["modes"] == ["timed", "estimation", "untimed"]
    assert all(d["when_used"] for d in r["drills"])


def test_question_hides_answer_and_answer_grades(client: TestClient) -> None:
    q = client.post("/api/drills/question", json={"type": "pot_odds", "mode": "untimed"}).json()
    assert "answer" not in q and "explanation" not in q
    assert q["difficulty"] == 1 and q["time_limit_ms"] is None
    truth = generate("pot_odds", q["difficulty"], int(q["seed"])).answer

    body = {k: q[k] for k in ("type", "difficulty", "seed")} | {"mode": "untimed", "time_ms": 3000}
    good = client.post("/api/drills/answer", json=body | {"answer": truth}).json()
    assert good["correct"] and good["correct_answer"] == pytest.approx(truth)
    assert good["notice"] and good["takeaway"]
    bad = client.post("/api/drills/answer", json=body | {"answer": truth + 10}).json()
    assert not bad["correct"] and bad["error"] == pytest.approx(10)

    stats = client.get("/api/drills/stats").json()
    assert stats == [
        {
            "type": "pot_odds",
            "mode": "untimed",
            "attempts": 2,
            "correct": 1,
            "accuracy": 0.5,
            "avg_time_ms": 3000.0,
            "difficulty": 1,
        }
    ]


def test_adaptive_promotion(client: TestClient) -> None:
    for _ in range(5):
        q = client.post("/api/drills/question", json={"type": "mdf", "mode": "timed"}).json()
        assert q["time_limit_ms"] == q["target_ms"]
        truth = generate("mdf", q["difficulty"], int(q["seed"])).answer
        r = client.post(
            "/api/drills/answer",
            json={
                "type": "mdf",
                "difficulty": q["difficulty"],
                "seed": q["seed"],
                "mode": "timed",
                "answer": truth,
                "time_ms": 1000,
            },
        ).json()
    assert r["next_difficulty"] == 2
    q = client.post("/api/drills/question", json={"type": "mdf", "mode": "timed"}).json()
    assert q["difficulty"] == 2
    # other modes adapt independently
    q = client.post("/api/drills/question", json={"type": "mdf", "mode": "untimed"}).json()
    assert q["difficulty"] == 1


def test_timed_out_is_wrong(client: TestClient) -> None:
    q = client.post("/api/drills/question", json={"type": "spr", "mode": "timed"}).json()
    truth = generate("spr", 1, int(q["seed"])).answer
    r = client.post(
        "/api/drills/answer",
        json={
            "type": "spr",
            "difficulty": 1,
            "seed": q["seed"],
            "mode": "timed",
            "answer": truth,
            "time_ms": q["target_ms"] + 1,
        },
    ).json()
    assert r["timed_out"] and not r["correct"]


def test_pinned_difficulty_and_validation(client: TestClient) -> None:
    q = client.post(
        "/api/drills/question", json={"type": "combos", "mode": "estimation", "difficulty": 4}
    ).json()
    assert q["difficulty"] == 4
    assert (
        client.post("/api/drills/question", json={"type": "nope", "mode": "timed"}).status_code
        == 404
    )
    assert (
        client.post(
            "/api/drills/question", json={"type": "spr", "mode": "timed", "difficulty": 9}
        ).status_code
        == 422
    )
    r = client.post(
        "/api/drills/answer",
        json={
            "type": "spr",
            "difficulty": 1,
            "seed": "-5",
            "mode": "timed",
            "answer": 1,
            "time_ms": 1,
        },
    )
    assert r.status_code == 422
