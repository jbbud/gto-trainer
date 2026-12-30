"""End to end: a 3-way pot solved by the multiway solver (deliberately short solve) and played
to the end, with grading, bots and replay. Needs the multiway solver binary; skipped otherwise.
Checks plumbing, not strategy quality."""

from __future__ import annotations

import threading
from collections.abc import Iterator
from pathlib import Path

import pytest

from gto.bots import bot_action
from gto.db import connect
from gto.engine import legal_actions
from gto.engine.postflop_tree import is_multiway
from gto.game import hero_act, is_over, rebuild, start
from gto.game.opponent import opponent_range
from gto.game.postflop import NeedsSolve, PostflopOracle, grade_postflop
from gto.settings import ScenarioSettings
from gto.solver.client import mw_solver_bin

pytestmark = pytest.mark.skipif(not mw_solver_bin().exists(), reason="mw solver not built")

BB = ScenarioSettings.model_validate({"hero": {"position": "BB"}})


@pytest.fixture
def oracle(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[PostflopOracle]:
    from gto.solver import spot
    from gto.solver.library import SolutionLibrary

    monkeypatch.setattr(spot, "MW_ITERS", 300)
    lib = SolutionLibrary(connect(tmp_path / "t.sqlite"), threading.Lock(), tmp_path / "sol")
    yield PostflopOracle(lib)
    lib.close()


def _multiway_hand(oracle: PostflopOracle, settings: ScenarioSettings) -> tuple[int, list]:  # type: ignore[type-arg]
    """A seed where the hero (BB, following the chart) sees a 3-way flop."""
    for seed in range(40_000):
        try:
            s = start(settings, seed, oracle)
        except NeedsSolve:
            continue
        acts = []
        while not is_over(s, oracle) and s.street == "preflop":
            a = bot_action(s)
            acts.append(a)
            try:
                s = hero_act(s, a, oracle)
            except NeedsSolve as e:
                if e.spot.multiway:
                    return seed, acts
                break
    raise AssertionError("no 3-way flop found")


def test_multiway_pot_is_solved_and_played(oracle: PostflopOracle) -> None:
    seed, acts = _multiway_hand(oracle, BB)
    with pytest.raises(NeedsSolve) as exc:
        rebuild(BB, seed, acts, oracle)
    spot = exc.value.spot
    assert spot.multiway and len(spot.seats) == 3 and spot.seats[0] == 5  # BB acts first
    progress: list[int] = []
    oracle.library.solve(spot, lambda m: progress.append(m["iter"]))
    assert progress and oracle.library.lookup(spot) is not None

    s = rebuild(BB, seed, acts, oracle)
    assert s.street != "preflop" and is_multiway(s)
    graded = 0
    while not is_over(s, oracle):
        assert s.to_act == s.hero
        legal = legal_actions(s)
        a = legal[0] if legal[0].type == "check" else legal[min(1, len(legal) - 1)]
        g = grade_postflop(oracle, s, a)
        assert g.verdict in ("best", "in_mix", "small", "mistake", "blunder", "off_range")
        if g.verdict != "off_range":
            assert g.evs_bb is not None and g.freqs is not None
            assert abs(sum(g.freqs) - 1) < 1e-3
            assert g.opponents and all(o["chart_reach"] for o in g.opponents)
        opp = opponent_range(s, oracle)
        assert opp is not None and "opponents" in opp
        graded += 1
        acts.append(a)
        s = hero_act(s, a, oracle)
    assert graded >= 1
    assert rebuild(BB, seed, acts, oracle) == s  # bots (river re-solves included) replay exactly


def test_heads_up_knob_keeps_multiway_pots_at_the_flop(oracle: PostflopOracle) -> None:
    hu = BB.model_copy(
        update={"scenario": BB.scenario.model_copy(update={"heads_up_postflop": True})}
    )
    seed, acts = _multiway_hand(oracle, BB)
    s = rebuild(hu, seed, acts, oracle)  # no NeedsSolve: the hand ends at the flop
    assert s.street == "flop" and is_over(s, oracle)
