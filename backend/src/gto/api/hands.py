"""Hands API: play hero vs bots, preflop from charts and postflop from solved spots.

A hand is stored as its seed, settings, and the hero's actions (one ``decisions`` row each,
with the state before the decision, the grade, and the EV loss). Bots are deterministic, so
the current state is rebuilt from those rows on every request. When play reaches a flop spot
that is not solved yet, the view reports ``status: "solving"`` and the solve is queued; the
client follows progress on ``/api/solves/{key}/events`` and reloads the hand when it is done.
"""

from __future__ import annotations

import json
import sqlite3
import threading
from collections.abc import Iterator
from dataclasses import asdict
from typing import Annotated, Any

from fastapi import APIRouter, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field, ValidationError

from gto.cards import card_str
from gto.charts import CHART_SETS
from gto.db import get_settings, put_settings
from gto.engine import Action, GameState, legal_actions, state_to_json
from gto.engine.serialize import action_from_json, action_to_json
from gto.evaluator import equity_multiway, equity_vs_hand, equity_vs_hand_sampled, hand_type
from gto.game import hero_act, is_over, rebuild, start
from gto.game.lookahead import DealQueue, find_seed
from gto.game.opponent import opponent_range
from gto.game.postflop import NeedsSolve, PostflopOracle, grade_postflop
from gto.game.postflop import action_text as postflop_action_text
from gto.game.preflop_grade import grade_preflop
from gto.handcode import HandCodeError, encode_for, resolve_code
from gto.review import enqueue_decision
from gto.rng import rng_for
from gto.settings import POSITIONS, ScenarioSettings
from gto.solver.manager import SolveManager, SolveStatus


class NewHandRequest(BaseModel):
    code: str | None = None
    """Replay a hand code; omit for a fresh random hand."""
    seat: str | None = None
    """Your seat (UTG..BB); omit for a random seat."""
    line: str | None = None
    """Preflop spot: "open" or "vs_open:<SEAT>" (needs a seat); omit for any."""


class ActRequest(BaseModel):
    index: Annotated[int, Field(ge=0)]
    """Index into the view's ``legal`` list."""
    decision: Annotated[int, Field(ge=0)]
    """How many hero decisions the client has seen (guards against double submits)."""
    accept_threshold_pct: Annotated[float, Field(ge=0, le=100)] = 10.0
    """Preflop: chart frequency at or above which an action is acceptable."""
    within_mix_pct: Annotated[float, Field(ge=0, le=100)] = 10.0
    """Postflop: solver frequency at or above which a non-best action is 'in the mix'."""


class FlagRequest(BaseModel):
    flagged: bool


def bb(chips: int) -> float:
    return chips / 100


def _fmt_bb(chips: int) -> str:
    return f"{chips / 100:g} bb"


def action_text(a: Action) -> str:
    if a.type in ("fold", "check"):
        return a.type.capitalize()
    assert a.to is not None
    if a.label is not None and a.label.startswith("allin"):
        return f"{'Call all-in' if a.type == 'call' else 'All-in'} {_fmt_bb(a.to)}"
    if a.type == "call":
        return f"Call {_fmt_bb(a.to)}"
    return f"{'Bet' if a.type == 'bet' else 'Raise to'} {_fmt_bb(a.to)}"


def _result(state: GameState, oracle: PostflopOracle | None) -> dict[str, Any] | None:
    if not is_over(state, oracle):
        return None
    hero = state.hero
    live = [i for i in range(6) if not state.folded[i]]
    out: dict[str, Any] = {"hero_folded": state.folded[hero]}
    if state.folded[hero] and not state.is_terminal:
        lost = state.committed[hero]
        out["kind"] = "fold"
        out["hero_net_bb"] = -bb(lost)
        out["text"] = f"You folded. Result: {-lost / 100:+g} bb."
        return out
    if state.is_terminal and state.result is not None:
        net = state.final_stacks[hero] - state.starting_stacks[hero]
        out["hero_net_bb"] = bb(net)
        out["kind"] = "showdown" if state.result.showdown else "fold"
        if state.result.showdown:
            out["hands"] = {POSITIONS[i]: hand_type(state.result.strengths[i] or 0) for i in live}
            allin_pre = not any(r.street != "preflop" for r in state.history)
            if hero in live and len(live) == 2 and allin_pre:
                villain = live[0] if live[1] == hero else live[1]
                pre = equity_vs_hand_sampled(
                    state.hole[hero],
                    state.hole[villain],
                    (),
                    20_000,
                    rng_for(state.seed, "allin-eq"),
                )
                out["allin_equity"] = pre
                out["text"] = (
                    f"All-in before the flop: you had about {pre * 100:.0f}% against the "
                    f"{POSITIONS[villain]}'s hand. Result: {net / 100:+g} bb."
                )
            else:
                mine = out["hands"].get(POSITIONS[hero], "")
                out["text"] = (
                    f"Showdown ({mine.lower() or 'you folded'}). Result: {net / 100:+g} bb."
                )
        else:
            winner = live[0]
            out["text"] = (
                f"Everyone folded to you. Result: {net / 100:+g} bb."
                if winner == hero
                else f"The {POSITIONS[winner]} wins the pot uncontested. Result: {net / 100:+g} bb."
            )
    else:
        out["kind"] = "flop"
        if hero in live and len(live) > 2:
            others = [i for i in live if i != hero]
            eqs = equity_multiway([state.hole[i] for i in live], state.board)
            mine = eqs[live.index(hero)]
            out["flop_equity"] = mine
            vs = ", ".join(f"{POSITIONS[i]} {eqs[live.index(i)] * 100:.0f}%" for i in others)
            out["text"] = (
                f"{len(live)}-way pot: the hand stops at the flop (the postflop solver is "
                f"heads-up only; multiway play comes later). On this flop you have "
                f"{mine * 100:.0f}% against the actual hands ({vs})."
            )
        elif hero in live:
            villain = live[0] if live[1] == hero else live[1]
            eq = equity_vs_hand(state.hole[hero], state.hole[villain], state.board)
            out["flop_equity"] = eq
            out["villain"] = POSITIONS[villain]
            out["text"] = (
                f"The hand stops at the flop (no postflop solver configured). On this flop you "
                f"have {eq * 100:.0f}% against the {POSITIONS[villain]}'s actual hand."
            )
        else:
            names = " and ".join(POSITIONS[i] for i in live)
            out["text"] = f"You folded; the {names} see the flop."
    return out


def _legal_text(state: GameState, a: Action) -> str:
    return action_text(a) if state.street == "preflop" else postflop_action_text(a)


def build_view(
    hand_id: int,
    code: str,
    state: GameState,
    grades: list[dict[str, Any]],
    found: bool,
    oracle: PostflopOracle | None,
    solve: SolveStatus | None = None,
) -> dict[str, Any]:
    over = is_over(state, oracle)
    hero = state.hero
    seats = []
    for i, pos in enumerate(POSITIONS):
        show = i == hero or (over and not state.folded[i])
        seats.append(
            {
                "position": pos,
                "is_hero": i == hero,
                "stack_bb": bb(state.stacks[i]),
                "bet_bb": bb(state.street_committed[i]),
                "folded": state.folded[i],
                "all_in": state.stacks[i] == 0 and not state.folded[i],
                "cards": [card_str(c) for c in state.hole[i]] if show else None,
                "to_act": state.to_act == i and not over and solve is None,
            }
        )
    log = [
        {
            "street": r.street,
            "position": POSITIONS[r.player],
            "text": action_text(r.action)
            if r.street == "preflop"
            else postflop_action_text(r.action),
            "is_hero": r.player == hero,
        }
        for r in state.history
    ]
    legal = (
        []
        if over or solve is not None or state.to_act != hero
        else [
            {"index": k, "text": _legal_text(state, a), "type": a.type}
            for k, a in enumerate(legal_actions(state))
        ]
    )
    chart = state.settings.bet_menu.preflop.chart
    losses = [g["ev_loss_bb"] for g in grades if g.get("ev_loss_bb") is not None]
    return {
        "id": hand_id,
        "code": code,
        "seed": str(state.seed),
        "settings_found": found,
        "hero": POSITIONS[hero],
        "status": "solving" if solve is not None else ("finished" if over else "your_turn"),
        "street": state.street,
        "pot_bb": bb(state.pot),
        "board": [card_str(c) for c in state.board],
        "seats": seats,
        "legal": legal,
        "log": log,
        "decisions": len(grades),
        "grades": grades,
        "ev_loss_bb": round(sum(losses), 3),
        "result": _result(state, oracle),
        "solve": solve.to_json() if solve is not None else None,
        "attribution": CHART_SETS[chart].attribution if chart else None,
    }


def summary_from_view(view: dict[str, Any]) -> dict[str, Any]:
    """What the history list needs, without replaying the hand."""
    hero = next(seat for seat in view["seats"] if seat["is_hero"])
    grades = view["grades"]
    result = view.get("result") or {}
    return {
        "status": view["status"],
        "hero": view["hero"],
        "hero_cards": hero["cards"],
        "board": view["board"],
        "result_text": result.get("text"),
        "net_bb": result.get("hero_net_bb"),
        "ev_loss_bb": view["ev_loss_bb"],
        "decisions": len(grades),
        "mistakes": sum(1 for g in grades if g.get("verdict") in ("mistake", "blunder")),
        "flagged": sum(1 for g in grades if g.get("flagged")),
        "postflop": any(g.get("kind") == "postflop" for g in grades),
    }


def store_summary(conn: sqlite3.Connection, lock: threading.Lock, view: dict[str, Any]) -> None:
    summ = summary_from_view(view)
    with lock, conn:
        conn.execute(
            "UPDATE hands SET summary_json = ?, finished_at = CASE WHEN ? THEN "
            "COALESCE(finished_at, strftime('%Y-%m-%dT%H:%M:%fZ','now')) ELSE NULL END "
            "WHERE id = ?",
            (json.dumps(summ), view["status"] == "finished", view["id"]),
        )


def hands_router(
    conn: sqlite3.Connection,
    lock: threading.Lock,
    oracle: PostflopOracle | None,
    manager: SolveManager | None,
    default_settings: ScenarioSettings | None = None,
) -> APIRouter:
    router = APIRouter(prefix="/api")
    deal_queue = DealQueue(oracle, manager) if oracle is not None and manager is not None else None

    def load(hand_id: int) -> tuple[str, ScenarioSettings, int, list[Action], list[dict[str, Any]]]:
        row = conn.execute("SELECT * FROM hands WHERE id = ?", (hand_id,)).fetchone()
        if row is None:
            raise HTTPException(404, "no such hand")
        settings = ScenarioSettings.model_validate_json(row["settings_json"])
        rows = conn.execute(
            "SELECT idx, action, solver_json, flagged FROM decisions WHERE hand_id = ? "
            "ORDER BY idx",
            (hand_id,),
        ).fetchall()
        actions = [action_from_json(json.loads(r["action"])) for r in rows]
        grades = [
            json.loads(r["solver_json"]) | {"flagged": bool(r["flagged"]), "idx": r["idx"]}
            for r in rows
        ]
        return row["code"], settings, int(row["seed"]), actions, grades

    def play(
        settings: ScenarioSettings, seed: int, actions: list[Action], submit: bool = True
    ) -> tuple[GameState, SolveStatus | None]:
        try:
            return rebuild(settings, seed, actions, oracle), None
        except NeedsSolve as e:
            assert e.state is not None and manager is not None
            if not submit:  # read-only callers (history backfill) must not start solves
                return e.state, None
            return e.state, manager.submit(e.spot)

    @router.post("/hands")
    def new_hand_(req: NewHandRequest) -> dict[str, Any]:
        found = True
        if req.code:
            try:
                rc = resolve_code(req.code, lambda h: get_settings(conn, h))
            except HandCodeError as e:
                raise HTTPException(422, str(e)) from e
            seed, settings, found = rc.seed, rc.settings, rc.settings_found
        else:
            base = default_settings or ScenarioSettings()
            try:
                settings = ScenarioSettings.model_validate(
                    base.to_json_obj()
                    | {
                        "hero": {"position": req.seat or "random"},
                        "scenario": base.to_json_obj()["scenario"] | {"action_line": req.line},
                    }
                )
            except ValidationError as e:
                msg = e.errors()[0]["msg"].removeprefix("Value error, ")
                raise HTTPException(422, msg) from e
            seed = deal_queue.next_seed(settings) if deal_queue is not None else find_seed(settings)
        code = encode_for(seed, settings)
        with lock, conn:
            put_settings(conn, settings)
            cur = conn.execute(
                "INSERT INTO hands (seed, code, settings_hash, settings_json) VALUES (?, ?, ?, ?)",
                (str(seed), code, settings.hash_hex(), settings.canonical_json()),
            )
            hand_id = int(cur.lastrowid or 0)
        try:
            state, solve = start(settings, seed, oracle), None
        except NeedsSolve as e:
            assert e.state is not None and manager is not None
            state, solve = e.state, manager.submit(e.spot)
        view = build_view(hand_id, code, state, [], found, oracle, solve)
        store_summary(conn, lock, view)
        return view

    @router.get("/hands/{hand_id}")
    def get_hand(hand_id: int) -> dict[str, Any]:
        with lock:
            code, settings, seed, actions, grades = load(hand_id)
        state, solve = play(settings, seed, actions)
        return build_view(hand_id, code, state, grades, True, oracle, solve)

    @router.post("/hands/{hand_id}/act")
    def act(hand_id: int, req: ActRequest) -> dict[str, Any]:
        with lock:
            code, settings, seed, actions, grades = load(hand_id)
        state, solve = play(settings, seed, actions)
        if solve is not None:
            raise HTTPException(409, "this spot is still being solved")
        if is_over(state, oracle):
            raise HTTPException(409, "hand is over")
        if req.decision != len(actions):
            raise HTTPException(409, "stale decision (already answered)")
        legal = legal_actions(state)
        if req.index >= len(legal):
            raise HTTPException(422, "no such action")
        action = legal[req.index]
        if state.street == "preflop":
            grade = asdict(grade_preflop(state, action, req.accept_threshold_pct))
            grade |= {"kind": "preflop", "ev_loss_bb": None}
        else:
            assert oracle is not None
            grade = asdict(grade_postflop(oracle, state, action, req.within_mix_pct))
            grade |= {"kind": "postflop"}
        with lock, conn:
            cur = conn.execute(
                "INSERT INTO decisions (hand_id, idx, street, state_json, action, solver_json, "
                "ev_loss) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    hand_id,
                    len(actions),
                    state.street,
                    json.dumps(state_to_json(state)),
                    json.dumps(action_to_json(action)),
                    json.dumps(grade),
                    grade.get("ev_loss_bb"),
                ),
            )
            enqueue_decision(conn, int(cur.lastrowid or 0), grade)
        try:
            state, solve = hero_act(state, action, oracle), None
        except NeedsSolve as e:
            assert e.state is not None and manager is not None
            state, solve = e.state, manager.submit(e.spot)
        grade |= {"flagged": False, "idx": len(actions)}
        view = build_view(hand_id, code, state, [*grades, grade], True, oracle, solve)
        store_summary(conn, lock, view)
        return view

    @router.post("/hands/{hand_id}/decisions/{idx}/flag")
    def flag(hand_id: int, idx: int, req: FlagRequest) -> dict[str, Any]:
        with lock, conn:
            cur = conn.execute(
                "UPDATE decisions SET flagged = ? WHERE hand_id = ? AND idx = ?",
                (int(req.flagged), hand_id, idx),
            )
        if cur.rowcount == 0:
            raise HTTPException(404, "no such decision")
        if req.flagged:
            with lock, conn:
                row = conn.execute(
                    "SELECT id, solver_json FROM decisions WHERE hand_id = ? AND idx = ?",
                    (hand_id, idx),
                ).fetchone()
                enqueue_decision(conn, row["id"], json.loads(row["solver_json"]), flagged=True)
        return {"hand_id": hand_id, "idx": idx, "flagged": req.flagged}

    @router.get("/solves")
    def solves() -> dict[str, Any]:
        if manager is None:
            return {"enabled": False, "active": []}
        return {"enabled": True, "active": [s.to_json() for s in manager.snapshot()]}

    @router.get("/solves/{key}")
    def solve_status(key: str) -> dict[str, Any]:
        st = manager.status(key) if manager is not None else None
        if st is None:
            raise HTTPException(404, "unknown solve")
        return st.to_json()

    @router.get("/solves/{key}/events")
    def solve_events(key: str) -> StreamingResponse:
        if manager is None or manager.status(key) is None:
            raise HTTPException(404, "unknown solve")
        assert manager is not None
        mgr = manager

        def stream() -> Iterator[str]:
            last: SolveStatus | None = None
            while True:
                st = mgr.wait_change(key, last, timeout=15.0)
                if st is None:
                    return
                if st != last:
                    yield f"data: {json.dumps(st.to_json())}\n\n"
                    last = st
                else:
                    yield ": keep-alive\n\n"
                if st.status in ("done", "error"):
                    return

        return StreamingResponse(
            stream(), media_type="text/event-stream", headers={"Cache-Control": "no-cache"}
        )

    @router.get("/hands/{hand_id}/opponent-range")
    def hand_opponent_range(hand_id: int) -> dict[str, Any]:
        """Study mode: the opponent's range at your current decision (null if none)."""
        with lock:
            _, settings, seed, actions, _ = load(hand_id)
        state, solve = play(settings, seed, actions, submit=False)
        if solve is not None or is_over(state, oracle) or state.to_act != state.hero:
            return {"range": None}
        try:
            return {"range": opponent_range(state, oracle)}
        except NeedsSolve:
            return {"range": None}

    def view_readonly(hand_id: int) -> dict[str, Any]:
        with lock:
            code, settings, seed, actions, grades = load(hand_id)
        state, _ = play(settings, seed, actions, submit=False)
        return build_view(hand_id, code, state, grades, True, oracle, None)

    router.view_for = view_readonly  # type: ignore[attr-defined]
    return router
