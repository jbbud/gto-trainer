"""Versioned JSON for game states and actions.

The snapshot is self-contained (it embeds the full ScenarioSettings) so a stored decision
point can be reloaded as a drill without anything else. The seed is written as a decimal
string because JSON numbers lose precision above 2^53 in JavaScript.

``state_from_json`` verifies a snapshot by replaying its action history from the seed and
checking the result is identical. A snapshot therefore cannot be internally inconsistent,
and a change to the deal derivation is caught on load instead of silently diverging.
"""

from __future__ import annotations

from typing import Any

from gto.cards import card_str, cards_str, parse_card, parse_cards
from gto.engine.rules import replay
from gto.engine.state import (
    ACTION_TYPES,
    STREETS,
    Action,
    ActionRecord,
    GameState,
    HandResult,
    PotResult,
)
from gto.settings import POSITIONS, ScenarioSettings, settings_hash_of

STATE_FORMAT_VERSION = 1


class StateFormatError(ValueError):
    pass


def _pos(i: int | None) -> str | None:
    return None if i is None else POSITIONS[i]


def _idx(name: str | None) -> int | None:
    if name is None:
        return None
    if name not in POSITIONS:
        raise StateFormatError(f"unknown position {name!r}")
    return POSITIONS.index(name)


def action_to_json(a: Action) -> dict[str, Any]:
    return {"type": a.type, "to": a.to, "label": a.label}


def action_from_json(obj: dict[str, Any]) -> Action:
    if obj.get("type") not in ACTION_TYPES:
        raise StateFormatError(f"bad action type {obj.get('type')!r}")
    return Action(obj["type"], obj.get("to"), obj.get("label"))


def _result_to_json(r: HandResult) -> dict[str, Any]:
    return {
        "showdown": r.showdown,
        "payouts": list(r.payouts),
        "strengths": list(r.strengths),
        "pots": [
            {
                "amount": p.amount,
                "eligible": [POSITIONS[i] for i in p.eligible],
                "winners": [POSITIONS[i] for i in p.winners],
                "shares": list(p.shares),
            }
            for p in r.pots
        ],
    }


def _result_from_json(obj: dict[str, Any]) -> HandResult:
    return HandResult(
        pots=tuple(
            PotResult(
                amount=p["amount"],
                eligible=tuple(POSITIONS.index(x) for x in p["eligible"]),
                winners=tuple(POSITIONS.index(x) for x in p["winners"]),
                shares=tuple(p["shares"]),
            )
            for p in obj["pots"]
        ),
        payouts=tuple(obj["payouts"]),
        showdown=obj["showdown"],
        strengths=tuple(obj["strengths"]),
    )


def state_to_json(s: GameState) -> dict[str, Any]:
    return {
        "format_version": STATE_FORMAT_VERSION,
        "seed": str(s.seed),
        "deck_attempt": s.deck_attempt,
        "settings_hash": s.settings.hash_hex(),
        "settings": s.settings.to_json_obj(),
        "hero": POSITIONS[s.hero],
        "street": s.street,
        "board": cards_str(s.board),
        "players": [
            {
                "position": POSITIONS[i],
                "hole": [card_str(c) for c in s.hole[i]],
                "starting_stack": s.starting_stacks[i],
                "stack": s.stacks[i],
                "committed": s.committed[i],
                "street_committed": s.street_committed[i],
                "folded": s.folded[i],
                "last_faced": s.last_faced[i],
            }
            for i in range(len(POSITIONS))
        ],
        "current_bet": s.current_bet,
        "min_raise": s.min_raise,
        "raises": s.raises,
        "last_aggressor": _pos(s.last_aggressor),
        "to_act": _pos(s.to_act),
        "history": [
            {
                "street": r.street,
                "player": POSITIONS[r.player],
                **action_to_json(r.action),
                "all_in": r.all_in,
            }
            for r in s.history
        ],
        "result": None if s.result is None else _result_to_json(s.result),
    }


def _parse_snapshot(obj: dict[str, Any]) -> GameState:
    """Structural parse only (no consistency check)."""
    players = obj["players"]
    if [p["position"] for p in players] != list(POSITIONS):
        raise StateFormatError("players must be listed in position order")
    if obj["street"] not in STREETS:
        raise StateFormatError(f"bad street {obj['street']!r}")
    hero = _idx(obj["hero"])
    assert hero is not None
    return GameState(
        settings=ScenarioSettings.from_json_obj(obj["settings"]),
        seed=int(obj["seed"]),
        deck_attempt=obj["deck_attempt"],
        hero=hero,
        starting_stacks=tuple(p["starting_stack"] for p in players),
        hole=tuple((parse_card(p["hole"][0]), parse_card(p["hole"][1])) for p in players),
        board=parse_cards(obj["board"]),
        street=obj["street"],
        stacks=tuple(p["stack"] for p in players),
        committed=tuple(p["committed"] for p in players),
        street_committed=tuple(p["street_committed"] for p in players),
        folded=tuple(p["folded"] for p in players),
        last_faced=tuple(p["last_faced"] for p in players),
        current_bet=obj["current_bet"],
        min_raise=obj["min_raise"],
        raises=obj["raises"],
        last_aggressor=_idx(obj["last_aggressor"]),
        to_act=_idx(obj["to_act"]),
        history=tuple(
            ActionRecord(
                street=h["street"],
                player=POSITIONS.index(h["player"]),
                action=action_from_json(h),
                all_in=h["all_in"],
            )
            for h in obj["history"]
        ),
        result=None if obj["result"] is None else _result_from_json(obj["result"]),
    )


def state_from_json(obj: dict[str, Any], *, verify: bool = True) -> GameState:
    if obj.get("format_version") != STATE_FORMAT_VERSION:
        raise StateFormatError(f"unsupported state format {obj.get('format_version')!r}")
    try:
        parsed = _parse_snapshot(obj)
    except (KeyError, TypeError, IndexError) as e:
        raise StateFormatError(f"malformed state: {e!r}") from e
    # Verify against the settings as stored (older snapshots predate newer settings fields).
    if settings_hash_of(obj["settings"]).hex() != obj.get("settings_hash"):
        raise StateFormatError("settings_hash does not match embedded settings")
    if not verify:
        return parsed
    rebuilt = replay(
        parsed.settings,
        parsed.seed,
        (r.action for r in parsed.history),
        stacks=parsed.starting_stacks,
        deck_attempt=parsed.deck_attempt,
    )
    if rebuilt != parsed:
        raise StateFormatError("snapshot does not match a replay of its own history")
    return rebuilt
