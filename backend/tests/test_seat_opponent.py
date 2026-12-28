"""Seat/spot selection at the table and the opponent's range (preflop)."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from gto.api.app import create_app


@pytest.fixture
def client(tmp_path: Path) -> Iterator[TestClient]:
    with TestClient(create_app(tmp_path / "t.sqlite", solver=False)) as c:
        yield c


def test_seat_and_spot_selection(client: TestClient) -> None:
    for _ in range(5):
        v = client.post("/api/hands", json={"seat": "BB", "line": "vs_open:BTN"}).json()
        assert v["hero"] == "BB" and v["status"] == "your_turn"
        voluntary = [entry for entry in v["log"] if entry["text"] != "Fold"]
        assert [(e["position"], e["text"]) for e in voluntary] == [("BTN", "Raise to 2.5 bb")]
    v = client.post("/api/hands", json={"seat": "CO", "line": "open"}).json()
    assert v["hero"] == "CO" and all(e["text"] == "Fold" for e in v["log"])
    v = client.post("/api/hands", json={"seat": "SB"}).json()
    assert v["hero"] == "SB"
    for bad in (
        {"line": "open"},
        {"seat": "BB", "line": "open"},
        {"seat": "UTG", "line": "vs_open:BTN"},
        {"seat": "BB", "line": "vs_open:BB"},
        {"seat": "XX"},
    ):
        r = client.post("/api/hands", json=bad)
        assert r.status_code == 422, bad
        assert "Value error" not in r.json()["detail"]
    # the code of a filtered hand replays the same deal and line
    a = client.post("/api/hands", json={"seat": "BB", "line": "vs_open:CO"}).json()
    b = client.post("/api/hands", json={"code": a["code"]}).json()
    assert a["log"] == b["log"] and a["hero"] == b["hero"] == "BB"


def test_raiser_range_preflop(client: TestClient) -> None:
    v = client.post("/api/hands", json={"seat": "BB", "line": "vs_open:BTN"}).json()
    r = client.get(f"/api/hands/{v['id']}/opponent-range").json()["range"]
    assert r["street"] == "preflop" and r["position"] == "BTN"
    assert 0.40 < r["width"] < 0.46 and r["chart"]["AA"] == 1  # the BTN opens ~43%
    g = client.post(f"/api/hands/{v['id']}/act", json={"index": 0, "decision": 0}).json()["grades"][
        0
    ]
    assert g["opp_position"] == "BTN" and abs(g["opp_width"] - r["width"]) < 1e-9
    v = client.post("/api/hands", json={"seat": "BTN", "line": "open"}).json()
    assert client.get(f"/api/hands/{v['id']}/opponent-range").json()["range"] is None
