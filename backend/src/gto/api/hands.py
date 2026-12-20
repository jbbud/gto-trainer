"""Hands API: play hero vs bots (Stage 2: preflop with charts, stopping at the flop).

A hand is stored as its seed, settings, and the hero's actions (one ``decisions`` row each,
with the state before the decision and the chart grade). Bots are deterministic, so the
current state is rebuilt from those rows on every request.
"""

from __future__ import annotations

import json
import sqlite3
import threading
from dataclasses import asdict
from typing import Annotated, Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from gto.cards import card_str
from gto.charts import CHART_SETS
from gto.db import get_settings, put_settings
from gto.engine import Action, GameState, legal_actions, state_to_json
from gto.engine.serialize import action_from_json, action_to_json
from gto.evaluator import equity_vs_hand, equity_vs_hand_sampled, hand_type
from gto.game import hero_act, is_over, rebuild, start
from gto.game.preflop_grade import grade_preflop
from gto.handcode import HandCodeError, encode_for, resolve_code
from gto.rng import new_seed, rng_for
from gto.settings import POSITIONS, ScenarioSettings


class NewHandRequest(BaseModel):
    code: str | None = None
    """Replay a hand code; omit for a fresh random hand."""


class ActRequest(BaseModel):
    index: Annotated[int, Field(ge=0)]
    """Index into the view's ``legal`` list."""
    decision: Annotated[int, Field(ge=0)]
    """How many hero decisions the client has seen (guards against double submits)."""
    accept_threshold_pct: Annotated[float, Field(ge=0, le=100)] = 10.0


def bb(chips: int) -> float:
    return chips / 100


def _fmt_bb(chips: int) -> str:
    return f"{chips / 100:g} bb"


def action_text(a: Action) -> str:
    if a.type == "fold":
        return "Fold"
    if a.type == "check":
        return "Check"
    assert a.to is not None
    if a.label == "allin":
        return f"{'Call all-in' if a.type == 'call' else 'All-in'} {_fmt_bb(a.to)}"
    if a.type == "call":
        return f"Call {_fmt_bb(a.to)}"
    return f"{'Bet' if a.type == 'bet' else 'Raise to'} {_fmt_bb(a.to)}"


def _result(state: GameState) -> dict[str, Any] | None:
    if not is_over(state):
        return None
    hero = state.hero
    live = [i for i in range(6) if not state.folded[i]]
    out: dict[str, Any] = {"hero_folded": state.folded[hero]}
    if state.is_terminal and state.result is not None:
        net = state.final_stacks[hero] - state.starting_stacks[hero]
        out["hero_net_bb"] = bb(net)
        out["kind"] = "showdown" if state.result.showdown else "fold"
        if state.result.showdown:
            out["hands"] = {POSITIONS[i]: hand_type(state.result.strengths[i] or 0) for i in live}
            if hero in live and len(live) == 2:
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
                out["text"] = f"All-in before the flop. Result: {net / 100:+g} bb."
        else:
            winner = live[0]
            out["text"] = (
                "Everyone folded to you."
                if winner == hero
                else f"The {POSITIONS[winner]} wins the blinds/pot uncontested."
            )
    else:
        out["kind"] = "flop"
        if hero in live:
            villain = live[0] if live[1] == hero else live[1]
            eq = equity_vs_hand(state.hole[hero], state.hole[villain], state.board)
            out["flop_equity"] = eq
            out["villain"] = POSITIONS[villain]
            out["text"] = (
                f"The hand stops at the flop for now (postflop play arrives with the solver in "
                f"Stage 3). On this flop you have {eq * 100:.0f}% against the "
                f"{POSITIONS[villain]}'s actual hand, in a {_fmt_bb(state.pot)} pot."
            )
        else:
            out["text"] = (
                f"You folded; the {POSITIONS[live[0]]} and {POSITIONS[live[1]]} see the flop."
            )
    return out


def build_view(
    hand_id: int, code: str, state: GameState, grades: list[dict[str, Any]], found: bool
) -> dict[str, Any]:
    over = is_over(state)
    hero = state.hero
    seats = []
    for i, pos in enumerate(POSITIONS):
        show = i == hero or (over and not state.folded[i])
        seats.append(
            {
                "position": pos,
                "is_hero": i == hero,
                "stack_bb": bb(state.stacks[i]),
                "bet_bb": bb(state.street_committed[i]) if state.street == "preflop" else 0,
                "folded": state.folded[i],
                "all_in": state.stacks[i] == 0 and not state.folded[i],
                "cards": [card_str(c) for c in state.hole[i]] if show else None,
                "to_act": state.to_act == i and not over,
            }
        )
    log = [
        {
            "street": r.street,
            "position": POSITIONS[r.player],
            "text": action_text(r.action),
            "is_hero": r.player == hero,
        }
        for r in state.history
    ]
    legal = (
        []
        if over
        else [
            {"index": k, "text": action_text(a), "type": a.type}
            for k, a in enumerate(legal_actions(state))
        ]
    )
    chart = state.settings.bet_menu.preflop.chart
    return {
        "id": hand_id,
        "code": code,
        "seed": str(state.seed),
        "settings_found": found,
        "hero": POSITIONS[hero],
        "status": "finished" if over else "your_turn",
        "pot_bb": bb(state.pot),
        "board": [card_str(c) for c in state.board] if over else [],
        "seats": seats,
        "legal": legal,
        "log": log,
        "decisions": len(grades),
        "grades": grades,
        "result": _result(state),
        "attribution": CHART_SETS[chart].attribution if chart else None,
    }


def hands_router(conn: sqlite3.Connection, lock: threading.Lock) -> APIRouter:
    router = APIRouter(prefix="/api/hands")

    def load(hand_id: int) -> tuple[str, ScenarioSettings, int, list[Action], list[dict[str, Any]]]:
        row = conn.execute("SELECT * FROM hands WHERE id = ?", (hand_id,)).fetchone()
        if row is None:
            raise HTTPException(404, "no such hand")
        settings = ScenarioSettings.model_validate_json(row["settings_json"])
        rows = conn.execute(
            "SELECT action, solver_json FROM decisions WHERE hand_id = ? ORDER BY idx", (hand_id,)
        ).fetchall()
        actions = [action_from_json(json.loads(r["action"])) for r in rows]
        grades = [json.loads(r["solver_json"]) for r in rows]
        return row["code"], settings, int(row["seed"]), actions, grades

    @router.post("")
    def new_hand_(req: NewHandRequest) -> dict[str, Any]:
        found = True
        if req.code:
            try:
                rc = resolve_code(req.code, lambda h: get_settings(conn, h))
            except HandCodeError as e:
                raise HTTPException(422, str(e)) from e
            seed, settings, found = rc.seed, rc.settings, rc.settings_found
        else:
            seed, settings = new_seed(), ScenarioSettings()
        code = encode_for(seed, settings)
        with lock, conn:
            put_settings(conn, settings)
            cur = conn.execute(
                "INSERT INTO hands (seed, code, settings_hash, settings_json) VALUES (?, ?, ?, ?)",
                (str(seed), code, settings.hash_hex(), settings.canonical_json()),
            )
            hand_id = int(cur.lastrowid or 0)
        return build_view(hand_id, code, start(settings, seed), [], found)

    @router.get("/{hand_id}")
    def get_hand(hand_id: int) -> dict[str, Any]:
        with lock:
            code, settings, seed, actions, grades = load(hand_id)
        return build_view(hand_id, code, rebuild(settings, seed, actions), grades, True)

    @router.post("/{hand_id}/act")
    def act(hand_id: int, req: ActRequest) -> dict[str, Any]:
        with lock:
            code, settings, seed, actions, grades = load(hand_id)
            state = rebuild(settings, seed, actions)
            if is_over(state):
                raise HTTPException(409, "hand is over")
            if req.decision != len(actions):
                raise HTTPException(409, "stale decision (already answered)")
            legal = legal_actions(state)
            if req.index >= len(legal):
                raise HTTPException(422, "no such action")
            action = legal[req.index]
            grade = asdict(grade_preflop(state, action, req.accept_threshold_pct))
            with conn:
                conn.execute(
                    "INSERT INTO decisions (hand_id, idx, street, state_json, action, solver_json)"
                    " VALUES (?, ?, ?, ?, ?, ?)",
                    (
                        hand_id,
                        len(actions),
                        state.street,
                        json.dumps(state_to_json(state)),
                        json.dumps(action_to_json(action)),
                        json.dumps(grade),
                    ),
                )
            state = hero_act(state, action)
        return build_view(hand_id, code, state, [*grades, grade], True)

    return router
