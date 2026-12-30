"""Hand history and the leak report."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from gto.analytics import categorize
from gto.api.app import create_app


@pytest.fixture
def client(tmp_path: Path) -> Iterator[TestClient]:
    with TestClient(create_app(tmp_path / "t.sqlite", solver=False)) as c:
        yield c


def _pre(
    verdict: str, actions: list[str], freqs: list[float], chosen: int, raises: int, pos: str = "BB"
) -> dict:  # type: ignore[type-arg]
    return {
        "kind": "preflop",
        "verdict": verdict,
        "actions": actions,
        "freqs": freqs,
        "chosen": chosen,
        "position": pos,
        "meta": {"position": pos, "raises": raises},
    }


def test_categorize_preflop_directions() -> None:
    acts = ["Fold", "Call", "3-bet to 14bb", "All-in"]
    c = categorize(_pre("mistake", acts, [0, 1, 0, 0], 0, 1))
    assert c and c.category == "BB vs open" and c.direction == "folds hands the chart plays"
    assert c.drill == {"tab": "preflop", "position": "BB", "situation": "vs_open"}
    c = categorize(_pre("mistake", acts, [1, 0, 0, 0], 1, 1))
    assert c and c.direction == "plays hands the chart folds"
    c = categorize(_pre("mistake", acts, [0, 0, 1, 0], 1, 1))
    assert c and c.direction == "calls where the chart raises"
    assert (
        categorize(_pre("best", ["Fold", "Open to 2bb"], [0, 1], 1, 0, "UTG")).category
        == "UTG open"
    )  # type: ignore[union-attr]
    assert categorize({"verdict": "forced"}) is None


def test_categorize_squeeze_and_cold_spots() -> None:
    acts = ["Fold", "Call", "Raise", "All-in"]
    g = _pre("mistake", acts, [1, 0, 0, 0], 1, 1, "SB") | {"chart_line": "HJ raise 2bb, BTN call"}
    c = categorize(g)
    assert c and c.category == "SB vs open + call" and c.drill["situation"] == "squeeze"
    g = _pre("mistake", acts, [1, 0, 0, 0], 1, 2, "BB") | {
        "chart_line": "UTG raise 2bb, HJ raise 6bb"
    }
    c = categorize(g)
    assert c and c.category == "BB cold vs 3-bet" and c.drill["situation"] == "cold_3bet"
    g = _pre("mistake", acts, [1, 0, 0, 0], 1, 2, "UTG") | {
        "chart_line": "UTG raise 2bb, HJ raise 6bb"
    }
    c = categorize(g)
    assert c and c.category == "UTG vs 3-bet"


def test_categorize_postflop() -> None:
    g = {
        "kind": "postflop",
        "street": "turn",
        "position": "BB",
        "verdict": "mistake",
        "actions": ["Fold", "Call 6bb", "Raise to 18bb"],
        "evs_bb": [0.0, 1.5, 0.2],
        "chosen": 0,
        "ev_loss_bb": 1.5,
        "meta": {"spot_label": "BB vs BTN: BTN raise 2.5bb, BB call", "facing_bb": 6.0},
    }
    c = categorize(g)
    assert c and c.category == "Turn, facing a bet, single-raised pot, OOP"
    assert c.direction == "folds too much" and c.ev_loss == 1.5
    assert c.drill == {"tab": "postflop", "matchup": "BB vs BTN"}


def test_history_and_leaks_flow(client: TestClient) -> None:
    played = 0
    for _ in range(40):
        v = client.post("/api/hands", json={}).json()
        while v["status"] == "your_turn":
            v = client.post(
                f"/api/hands/{v['id']}/act",
                json={"index": len(v["legal"]) - 1, "decision": v["decisions"]},
            ).json()
        played += 1
    h = client.get("/api/history/hands?limit=10").json()
    assert h["total"] == played and len(h["items"]) == 10
    item = h["items"][0]
    assert item["status"] == "finished" and item["hero_cards"] and item["result_text"]
    q = client.get("/api/train/preflop/question").json()
    client.post("/api/train/answer", json={"token": q["token"], "index": 0})
    r = client.get("/api/history/leaks").json()
    s = r["summary"]
    assert s["preflop_decisions"] >= 1 and 0 <= s["preflop_accuracy"] <= 1
    assert all(row["kind"] == "preflop" for row in r["preflop"])
    assert sum(row["n"] for row in r["preflop"]) == s["preflop_decisions"]
    drills_only = client.get("/api/history/leaks?source=drills").json()["summary"]
    assert drills_only["preflop_decisions"] == 1
    assert client.get("/api/history/leaks?source=nope").status_code == 422
