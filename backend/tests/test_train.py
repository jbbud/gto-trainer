"""Stage 6 drills through the API: preflop quiz, flagged replay, postflop spots."""

from __future__ import annotations

import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from gto.api.app import create_app
from gto.solver.client import solver_bin
from tests.test_postflop_play import TINY


@pytest.fixture
def client(tmp_path: Path) -> Iterator[TestClient]:
    with TestClient(create_app(tmp_path / "t.sqlite", solver=False)) as c:
        yield c


def test_preflop_quiz_flow(client: TestClient) -> None:
    for _ in range(10):
        q = client.get("/api/train/preflop/question").json()
        assert q["kind"] == "preflop" and q["street"] == "preflop" and len(q["hand"]) == 2
        assert "answer" not in q and len(q["legal"]) >= 2
        g = client.post("/api/train/answer", json={"token": q["token"], "index": 0}).json()
        assert g["verdict"] in ("best", "in_mix", "mistake") and g["notice"]
        assert g["correct"] == (g["verdict"] in ("best", "in_mix"))
        assert g["best_index"] is not None and g["freqs"][g["best_index"]] == max(g["freqs"])
    q = client.get("/api/train/preflop/question?position=BB&situation=vs_open").json()
    assert q["position"] == "BB" and q["to_call_bb"] > 0
    stats = client.get("/api/train/stats").json()
    assert stats[0]["kind"] == "preflop" and stats[0]["attempts"] == 10
    assert client.get("/api/train/preflop/question?situation=nope").status_code == 422
    assert (
        client.post("/api/train/answer", json={"token": "garbage", "index": 0}).status_code == 422
    )


def test_flagged_replay(client: TestClient) -> None:
    for _ in range(40):
        v = client.post("/api/hands", json={}).json()
        if v["status"] == "your_turn":
            break
    before = v
    v = client.post(f"/api/hands/{v['id']}/act", json={"index": 0, "decision": 0}).json()
    assert (
        client.post(f"/api/hands/{v['id']}/decisions/0/flag", json={"flagged": True}).status_code
        == 200
    )
    lst = client.get("/api/train/flagged").json()
    assert len(lst) == 1 and lst[0]["hand_id"] == v["id"]
    q = client.get(f"/api/train/flagged/{lst[0]['decision_id']}/question").json()
    hero = next(s for s in before["seats"] if s["is_hero"])
    assert q["hand"] == hero["cards"] and [a["text"] for a in q["legal"]] == [
        a["text"] for a in before["legal"]
    ]
    g = client.post("/api/train/answer", json={"token": q["token"], "index": 0}).json()
    assert g["train_kind"] == "flagged" and g["verdict_text"]


@pytest.mark.skipif(not solver_bin().exists(), reason="solver binary not built")
def test_postflop_spot_drills(tmp_path: Path) -> None:
    app = create_app(tmp_path / "t.sqlite", default_settings=TINY, target_pct=25.0)
    with TestClient(app) as c:
        assert c.get("/api/train/postflop/question").status_code == 422  # nothing solved yet
        r = c.post("/api/train/postflop/prepare", json={"count": 1}).json()
        assert r["queued"] == 1
        for _ in range(600):
            if not c.get("/api/solves").json()["active"]:
                break
            time.sleep(0.2)
        m = c.get("/api/train/postflop/matchups").json()
        assert m["matchups"] and m["matchups"][0]["spots"] == 1
        seen: set[str] = set()
        for _ in range(8):
            q: dict[str, Any] = c.get("/api/train/postflop/question").json()
            assert q["kind"] == "postflop" and len(q["board"]) >= 3
            assert not set(q["hand"]) & set(q["board"])
            seen.add(q["street"])
            o = c.get("/api/train/opponent-range", params={"token": q["token"]}).json()["range"]
            assert o["buckets"] and o["chart_reach"] and "Range check" in o["comparison"]
            g = c.post("/api/train/answer", json={"token": q["token"], "index": 0}).json()
            assert g["kind"] == "postflop" and g["freqs"] is not None  # hand is in range
            assert g["ev_loss_bb"] >= 0 and g["evs_bb"][g["best_index"]] == max(g["evs_bb"])
        assert "flop" in seen


def test_quiz_mix_of_computed_spots_matches_real_play() -> None:
    from gto.charts import DEFAULT_CHART, load_chart_set
    from gto.train import _quiz_weights

    w = _quiz_weights(DEFAULT_CHART)
    nodes = [n for n in load_chart_set(DEFAULT_CHART).nodes.values() if len(n.actions) > 1]
    share = sum(w[n.history] for n in nodes if n.computed) / sum(w[n.history] for n in nodes)
    # computed spots are ~7% of real preflop decisions (bot simulation), not 93% of the nodes
    assert 0.04 < share < 0.12
    assert all(w[n.history] == 1.0 for n in nodes if not n.computed)
