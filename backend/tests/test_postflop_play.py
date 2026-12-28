"""End to end: solve a real (deliberately tiny, loosely converged) spot and play postflop.

Needs the solver binary; skipped otherwise. Checks plumbing, not strategy quality.
"""

from __future__ import annotations

import threading
from collections.abc import Iterator
from pathlib import Path

import pytest

from gto.bots import bot_action
from gto.db import connect
from gto.engine import legal_actions
from gto.game import hero_act, is_over, rebuild, start
from gto.game.postflop import NeedsSolve, PostflopOracle, grade_postflop
from gto.settings import ScenarioSettings
from gto.solver.client import solver_bin

pytestmark = pytest.mark.skipif(not solver_bin().exists(), reason="solver binary not built")

TINY = ScenarioSettings.model_validate(
    {
        "bet_menu": {
            "flop": {"bet": ["50%"], "raise": ["a"]},
            "turn": {"bet": ["75%"], "raise": ["a"]},
            "river": {"bet": ["75%"], "raise": ["a"]},
        }
    }
)


@pytest.fixture
def oracle(tmp_path: Path) -> Iterator[PostflopOracle]:
    from gto.solver.library import SolutionLibrary

    lib = SolutionLibrary(connect(tmp_path / "t.sqlite"), threading.Lock(), tmp_path / "sol")
    yield PostflopOracle(lib, target_pct=25.0)
    lib.close()


def _hand_reaching_flop(oracle: PostflopOracle) -> tuple[int, list]:  # type: ignore[type-arg]
    """Find a seed where the hero, playing the chart preflop, sees a flop."""
    for seed in range(400):
        try:
            s = start(TINY, seed, oracle)
        except NeedsSolve:
            continue  # bots alone reached a flop without the hero
        acts = []
        while not is_over(s, oracle) and s.street == "preflop":
            a = bot_action(s)  # the hero follows the chart preflop, so it stays in range
            acts.append(a)
            try:
                s = hero_act(s, a, oracle)
            except NeedsSolve:
                return seed, acts
    raise AssertionError("no seed reached a flop with the hero")


def test_solve_and_play_postflop(oracle: PostflopOracle) -> None:
    seed, acts = _hand_reaching_flop(oracle)
    with pytest.raises(NeedsSolve) as exc:
        rebuild(TINY, seed, acts, oracle)
    spot = exc.value.spot
    progress: list[float] = []
    oracle.library.solve(spot, lambda m: progress.append(m["exploitability_pct"]), max_iters=40)
    assert progress and oracle.library.lookup(spot) is not None

    s = rebuild(TINY, seed, acts, oracle)  # now bots can play postflop
    grades = []
    while not is_over(s, oracle):
        assert s.to_act == s.hero and s.street != "preflop"
        legal = legal_actions(s)
        a = legal[len(legal) // 2]
        g = grade_postflop(oracle, s, a)
        assert g.evs_bb is not None
        best = legal[max(range(len(legal)), key=lambda i: g.evs_bb[i])]  # type: ignore[index]
        gb = grade_postflop(oracle, s, best)
        assert gb.ev_loss_bb == 0 and gb.verdict == "best"  # DESIGN 13: best action loses 0
        assert g.freqs is not None and abs(sum(g.freqs) - 1) < 1e-3
        assert g.ev_loss_bb is not None and g.ev_loss_bb >= 0
        assert g.notice and g.takeaway and g.verdict_text
        assert g.chart and g.hand_class in g.chart  # range view includes the hero's class
        assert all(abs(sum(m) - 1) < 1e-3 for m in g.chart.values())
        assert all(0 < r <= 1 for r in g.chart_reach.values())
        assert abs(sum(float(b["share"]) for b in g.buckets) - 1) < 1e-6  # type: ignore[arg-type]
        assert g.hero_bucket in {b["name"] for b in g.buckets}
        assert g.opp_chart_reach and g.opp_position in ("UTG", "HJ", "CO", "BTN", "SB", "BB")
        assert abs(sum(float(b["share"]) for b in g.opp_buckets) - 1) < 1e-6  # type: ignore[arg-type]
        assert "Range check" in g.notice
        grades.append(g)
        acts.append(a)
        s = hero_act(s, a, oracle)
    assert s.is_terminal
    assert rebuild(TINY, seed, acts, oracle) == s  # deterministic replay incl. postflop bots
