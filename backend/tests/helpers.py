from __future__ import annotations

from typing import Any

from gto.engine import Action, GameState, apply_action, legal_actions
from gto.settings import POSITIONS, ScenarioSettings

UTG, HJ, CO, BTN, SB, BB = range(6)


def _merge(base: dict[str, Any], patch: dict[str, Any]) -> dict[str, Any]:
    out = dict(base)
    for k, v in patch.items():
        out[k] = _merge(out[k], v) if isinstance(v, dict) and isinstance(out.get(k), dict) else v
    return out


def settings(**patch: Any) -> ScenarioSettings:
    """Generic bet-menu settings (no chart, engine size rules postflop) unless patched."""
    return ScenarioSettings.model_validate(
        _merge(
            {
                "bet_menu": {
                    "preflop": {"chart": None},
                    "postflop": "menu",
                    "allin_threshold_pct": None,
                }
            },
            patch,
        )
    )


def fold() -> Action:
    return Action("fold")


def check() -> Action:
    return Action("check")


def act(state: GameState, kind: str, label: str | None = None) -> GameState:
    """Apply the unique legal action of ``kind`` (and ``label`` for bets/raises)."""
    matches = [
        a for a in legal_actions(state) if a.type == kind and (label is None or a.label == label)
    ]
    if len(matches) != 1:
        who = POSITIONS[state.to_act] if state.to_act is not None else None
        raise AssertionError(f"{who}: wanted {kind}/{label}, legal={legal_actions(state)}")
    return apply_action(state, matches[0])


def summary(state: GameState) -> list[tuple[str, int | None, str | None]]:
    return [(a.type, a.to, a.label) for a in legal_actions(state)]
