"""API flow with the solver: solving state, SSE progress, postflop grades, flags.

Uses a tiny tree and a loose accuracy target so a real solve takes seconds.
"""

from __future__ import annotations

import json
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from gto.api.app import create_app
from gto.solver.client import solver_bin
from tests.test_postflop_play import TINY

pytestmark = pytest.mark.skipif(not solver_bin().exists(), reason="solver binary not built")


@pytest.fixture
def client(tmp_path: Path) -> Iterator[TestClient]:
    app = create_app(tmp_path / "t.sqlite", default_settings=TINY, target_pct=25.0)
    with TestClient(app) as c:
        yield c


def _act(c: TestClient, v: dict[str, Any], index: int) -> dict[str, Any]:
    r = c.post(f"/api/hands/{v['id']}/act", json={"index": index, "decision": v["decisions"]})
    assert r.status_code == 200, r.text
    return r.json()


def _wait_solved(c: TestClient, v: dict[str, Any]) -> dict[str, Any]:
    key = v["solve"]["key"]
    with c.stream("GET", f"/api/solves/{key}/events") as r:
        events = [json.loads(line[6:]) for line in r.iter_lines() if line.startswith("data: ")]
    assert events and events[-1]["status"] == "done", events
    for _ in range(50):
        v = c.get(f"/api/hands/{v['id']}").json()
        if v["status"] != "solving":
            return v
        time.sleep(0.1)
    raise AssertionError("still solving")


def test_solve_then_play_postflop(client: TestClient) -> None:
    for _ in range(60):
        v = client.post("/api/hands", json={}).json()
        # take the most aggressive non-all-in option, else call/check, to reach flops often
        while v["status"] == "your_turn" and v["street"] == "preflop":
            legal = v["legal"]
            pick = next((a for a in legal if a["type"] == "call"), legal[-1])
            v = _act(client, v, pick["index"])
        if v["status"] == "solving" or (v["status"] == "your_turn" and v["street"] != "preflop"):
            break
    else:
        raise AssertionError("never reached a flop")

    if v["status"] == "solving":
        assert v["legal"] == [] and v["solve"]["status"] in ("queued", "running", "done")
        v = _wait_solved(client, v)
    assert len(v["board"]) >= 3
    while v["status"] == "your_turn":
        assert v["street"] != "preflop"
        v = _act(client, v, len(v["legal"]) // 2)
        g = v["grades"][-1]
        assert g["kind"] == "postflop" and g["notice"] and g["verdict_text"]
        assert g["verdict"] == "off_range" or g["ev_loss_bb"] >= 0
    assert v["status"] == "finished" and v["result"]["text"]
    assert v["ev_loss_bb"] >= 0

    r = client.post(f"/api/hands/{v['id']}/decisions/0/flag", json={"flagged": True})
    assert r.status_code == 200
    again = client.get(f"/api/hands/{v['id']}").json()
    assert again["grades"][0]["flagged"] is True
    assert again["log"] == v["log"]  # rebuilt identically, postflop bots included
