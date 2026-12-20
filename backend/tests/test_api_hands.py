from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from gto.api.app import create_app


@pytest.fixture
def client(tmp_path: Path) -> Iterator[TestClient]:
    with TestClient(create_app(tmp_path / "t.sqlite", solver=False)) as c:
        yield c


def _play_out(client: TestClient, view: dict[str, Any], pick: int = 0) -> dict[str, Any]:
    while view["status"] == "your_turn":
        for seat in view["seats"]:
            if not seat["is_hero"]:
                assert seat["cards"] is None, "bot cards must stay hidden during the hand"
        idx = min(pick, len(view["legal"]) - 1)
        view = client.post(
            f"/api/hands/{view['id']}/act", json={"index": idx, "decision": view["decisions"]}
        ).json()
    return view


def test_play_hands_to_the_end(client: TestClient) -> None:
    finished = 0
    for _ in range(15):
        v = client.post("/api/hands", json={}).json()
        assert v["attribution"] and "Leakproof" in v["attribution"]
        v = _play_out(client, v, pick=1)
        assert v["status"] == "finished" and v["result"]["text"]
        assert len(v["grades"]) == v["decisions"]
        for g in v["grades"]:
            assert g["notice"] and g["takeaway"] and g["verdict_text"]
        finished += 1
        assert client.get(f"/api/hands/{v['id']}").json() == v  # rebuilt from the DB
    assert finished == 15


def test_code_replays_same_deal_and_bots(client: TestClient) -> None:
    a = client.post("/api/hands", json={}).json()
    b = client.post("/api/hands", json={"code": a["code"]}).json()
    assert b["code"] == a["code"] and b["seed"] == a["seed"] and b["hero"] == a["hero"]
    assert b["log"] == a["log"] and b["seats"] == a["seats"]
    a_end, b_end = _play_out(client, a), _play_out(client, b)
    assert [s["cards"] for s in a_end["seats"]] == [s["cards"] for s in b_end["seats"]]
    assert a_end["log"] == b_end["log"] and a_end["board"] == b_end["board"]


def test_stale_and_bad_requests(client: TestClient) -> None:
    for _ in range(30):
        v = client.post("/api/hands", json={}).json()
        if v["status"] == "your_turn":
            break
    r = client.post(f"/api/hands/{v['id']}/act", json={"index": 0, "decision": 0})
    assert r.status_code == 200
    again = client.post(f"/api/hands/{v['id']}/act", json={"index": 0, "decision": 0})
    assert again.status_code == 409
    assert client.post("/api/hands", json={"code": "NOT-A-CODE"}).status_code == 422
    assert client.get("/api/hands/99999").status_code == 404
