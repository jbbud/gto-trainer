"""Stage 6 drills: preflop range quiz, single-spot postflop drills, flagged-decision replay.

Every question is a real ``GameState`` at a hero decision, so grading reuses the table's
graders (chart frequency preflop, solver EV loss postflop) and their coaching. A question is
identified by a small token (base64 JSON) from which the server rebuilds the state to grade
the answer; the answer itself is never sent to the client before it is given.

- Preflop quiz: replay the chart to a decision node, give the actor a combo of a sampled class
  (biased toward mixed hands, the ones that are hard to memorize).
- Postflop spots: rebuild the hand a solved spot came from, walk down the solver tree sampling
  actions from the range's own frequencies, stop at a decision, and give the actor a combo
  sampled from their reach-weighted range at that node.
- Flagged replay: the saved state of a flagged decision.
"""

from __future__ import annotations

import base64
import functools
import json
import sqlite3
from dataclasses import asdict, replace
from typing import Any, Literal

from gto.bots import sample_index
from gto.cards import Card, card_str, make_card, parse_card, rank_of, suit_of
from gto.charts import ALL_CLASSES, ChartNode, class_combo_count, load_chart_set
from gto.engine import Action, GameState, apply_action, legal_actions, new_hand, state_from_json
from gto.engine.serialize import action_from_json
from gto.game.postflop import PostflopOracle, action_text, grade_postflop
from gto.game.preflop_grade import grade_preflop
from gto.rng import HashRng, check_seed, rng_for
from gto.settings import POSITIONS, ScenarioSettings
from gto.solver.spot import spot_for

Kind = Literal["preflop", "postflop", "flagged", "review"]
QUIZ_VERSION = 1
SITUATIONS = {
    "rfi": (0, 0),
    "vs_open": (1, 1),
    "squeeze": (1, 1),  # facing an open and a call: the computed squeeze spots
    "vs_3bet": (2, 2),  # you are in the pot and face a 3-bet (or a squeeze)
    "cold_3bet": (2, 2),  # an open and a 3-bet before you have acted: the computed cold spots
    "vs_4bet": (3, 99),
}


class TrainError(ValueError):
    pass


def encode_token(obj: dict[str, Any]) -> str:
    raw = json.dumps(obj, separators=(",", ":"), sort_keys=True).encode()
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def decode_token(token: str) -> dict[str, Any]:
    try:
        pad = "=" * (-len(token) % 4)
        obj = json.loads(base64.urlsafe_b64decode(token + pad))
    except (ValueError, json.JSONDecodeError) as e:
        raise TrainError("bad question token") from e
    if not isinstance(obj, dict):
        raise TrainError("bad question token")
    return obj


def _with_hero_hand(state: GameState, cards: tuple[Card, Card]) -> GameState:
    """Make the player to act the hero and give them ``cards``."""
    p = state.to_act
    assert p is not None
    hole = list(state.hole)
    hole[p] = cards
    return replace(state, hero=p, hole=tuple(hole))


def _combo_of(cls: str, rng: HashRng, dead: set[Card]) -> tuple[Card, Card]:
    from gto.cards import RANKS

    r1, r2 = RANKS.index(cls[0]), RANKS.index(cls[1])
    combos = []
    for s1 in range(4):
        for s2 in range(4):
            a, b = make_card(r1, s1), make_card(r2, s2)
            if a == b or a in dead or b in dead:
                continue
            if r1 == r2 and s1 >= s2:
                continue
            if len(cls) == 3 and (cls[2] == "s") != (s1 == s2):
                continue
            combos.append((a, b))
    if not combos:
        raise TrainError(f"no live combo of {cls}")
    return combos[rng.randbelow(len(combos))]


# --- preflop quiz --------------------------------------------------------------------------


@functools.lru_cache(maxsize=4)
def _quiz_weights(cid: str) -> dict[tuple[int, ...], float]:
    """Selection weight per chart node. The chart's own nodes weigh 1 each (uniform, as the quiz
    always was). Computed overlay nodes weigh by how often they actually come up, on the same
    scale: reach frequency / the mean frequency of the chart's own nodes. So their share of
    questions matches their share of real decisions instead of their (large) node count."""
    cs = load_chart_set(cid)
    freq: dict[tuple[int, ...], float] = {}
    for h in cs.nodes:
        reach: dict[str, dict[str, float]] = {}  # seat -> class -> reach along the line
        for k in range(len(h)):
            n = cs.node(h[:k])
            if n is None:
                continue
            r = reach.setdefault(n.actor, {c: 1.0 for c in ALL_CLASSES})
            for c in ALL_CLASSES:
                f = n.strategy.get(c)
                r[c] *= f[h[k]] if f is not None else 0.0
        p = 1.0
        for r in reach.values():
            p *= sum(class_combo_count(c) * x for c, x in r.items()) / 1326
        freq[h] = p
    base = [freq[h] for h, n in cs.nodes.items() if not n.computed]
    mean = sum(base) / len(base)
    return {h: 1.0 if not n.computed else freq[h] / mean for h, n in cs.nodes.items()}


def _acted(n: ChartNode) -> bool:
    """Whether the actor already put money in voluntarily on this line."""
    return any(part.startswith(f"{n.actor} ") for part in n.line.split(", "))


def _replay_chart(settings: ScenarioSettings, history: list[int]) -> GameState:
    s = new_hand(settings, 0)
    for i in history:
        s = apply_action(s, legal_actions(s)[i])
    return s


def preflop_question(
    seed: int, position: str | None = None, situation: str | None = None
) -> tuple[GameState, str]:
    check_seed(seed)
    settings = ScenarioSettings()
    cid = settings.bet_menu.preflop.chart
    assert cid is not None
    nodes = [
        n
        for n in load_chart_set(cid).nodes.values()
        if (position is None or n.actor == position)
        and (situation is None or SITUATIONS[situation][0] <= n.raises <= SITUATIONS[situation][1])
        and (situation != "squeeze" or "call" in n.line)
        and (situation != "vs_open" or "call" not in n.line)
        and (situation != "vs_3bet" or _acted(n))
        and (situation != "cold_3bet" or not _acted(n))
        and len(n.actions) > 1
        and n.reach
    ]
    if not nodes:
        raise TrainError("no chart decisions match that filter")
    rng = rng_for(seed, "train-preflop", QUIZ_VERSION)
    qw = _quiz_weights(cid)
    total_w = sum(qw[n.history] for n in nodes)
    node = nodes[sample_index([qw[n.history] / total_w for n in nodes], rng.random())]
    classes = [c for c in ALL_CLASSES if c in node.strategy]
    weights = []
    for c in classes:
        mixed = 1.0 - max(node.strategy[c])  # 0 for pure hands, up to ~0.67 for 3-way mixes
        weights.append(class_combo_count(c) * node.reach[c] * (0.3 + 3.0 * mixed))
    total = sum(weights)
    cls = classes[sample_index([w / total for w in weights], rng.random())]
    cards = _combo_of(cls, rng, set())
    token = encode_token(
        {"k": "preflop", "h": list(node.history), "c": [card_str(c) for c in cards]}
    )
    return preflop_state(decode_token(token)), token


def preflop_state(tok: dict[str, Any]) -> GameState:
    s = _replay_chart(ScenarioSettings(), [int(i) for i in tok["h"]])
    c = tok["c"]
    return _with_hero_hand(s, (parse_card(c[0]), parse_card(c[1])))


# --- postflop spots ------------------------------------------------------------------------


def drillable_spots(conn: sqlite3.Connection, matchup: str | None = None) -> list[sqlite3.Row]:
    rows = conn.execute(
        "SELECT key, label, origin_json FROM spots WHERE origin_json IS NOT NULL ORDER BY key"
    ).fetchall()
    if matchup:
        rows = [r for r in rows if (r["label"] or "").split(":")[0] == matchup]
    return rows


def _spot_of(row: sqlite3.Row, target_pct: float) -> Any:
    return spot_for(_origin_state(json.loads(row["origin_json"])), target_pct)


def _origin_state(origin: dict[str, Any]) -> GameState:
    settings = ScenarioSettings.model_validate(origin["settings"])
    s = new_hand(settings, int(origin["seed"]))
    for a in origin["preflop"]:
        s = apply_action(s, action_from_json(a))
    if s.street != "flop" or s.is_terminal:
        raise TrainError("spot origin does not reach the flop")
    return s


def postflop_question(
    seed: int, oracle: PostflopOracle, conn: sqlite3.Connection, matchup: str | None = None
) -> tuple[GameState, str]:
    check_seed(seed)
    rows = drillable_spots(conn, matchup)
    rows = [
        r
        for r in rows
        if oracle.library.lookup(_spot_of(r, oracle.target_pct), touch=False) is not None
    ]
    if not rows:
        raise TrainError("no solved spots yet: play hands or prepare spots first")
    rng = rng_for(seed, "train-postflop", QUIZ_VERSION)
    row = rows[rng.randbelow(len(rows))]
    s = _origin_state(json.loads(row["origin_json"]))
    depth = rng.randbelow(4)  # decisions to play before asking: 0..3
    path: list[int] = []
    for _ in range(depth):
        h = oracle.at(s)
        mix = _range_mix(h.node.weights, h.node.strategy, len(h.node.actions))
        i = sample_index(mix, rng.random())
        nxt = apply_action(s, legal_actions(s)[i])
        if nxt.is_terminal or nxt.to_act is None:
            break  # do not end the hand; ask here instead
        s, path = nxt, [*path, i]
    h = oracle.at(s)
    w = h.node.weights
    tot = sum(w)
    if tot <= 0:
        raise TrainError("empty range at this node")
    j = sample_index([x / tot for x in w], rng.random())
    inv = [0, 0, 0, 0]
    for real, canon in enumerate(h.spot.perm):
        inv[canon] = real
    a, b = h.node.hands[j]
    cards = (make_card(rank_of(a), inv[suit_of(a)]), make_card(rank_of(b), inv[suit_of(b)]))
    token = encode_token(
        {"k": "postflop", "o": row["key"], "p": path, "c": [card_str(c) for c in cards]}
    )
    return postflop_state(decode_token(token), conn), token


def _range_mix(weights: list[float], strategy: list[float], k: int) -> list[float]:
    n = len(weights)
    tot = sum(weights) or 1.0
    return [sum(weights[h] * strategy[a * n + h] for h in range(n)) / tot for a in range(k)]


def postflop_state(tok: dict[str, Any], conn: sqlite3.Connection) -> GameState:
    row = conn.execute("SELECT origin_json FROM spots WHERE key = ?", (tok["o"],)).fetchone()
    if row is None or row["origin_json"] is None:
        raise TrainError("that solved spot is no longer in the library")
    s = _origin_state(json.loads(row["origin_json"]))
    for i in tok["p"]:
        s = apply_action(s, legal_actions(s)[int(i)])
    c = tok["c"]
    return _with_hero_hand(s, (parse_card(c[0]), parse_card(c[1])))


# --- flagged replay ------------------------------------------------------------------------


def flagged_list(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT d.id, d.hand_id, d.idx, d.street, d.ev_loss, d.solver_json, h.started_at "
        "FROM decisions d JOIN hands h ON h.id = d.hand_id WHERE d.flagged = 1 "
        "ORDER BY d.id DESC"
    ).fetchall()
    out = []
    for r in rows:
        g = json.loads(r["solver_json"])
        out.append(
            {
                "decision_id": r["id"],
                "hand_id": r["hand_id"],
                "idx": r["idx"],
                "street": r["street"],
                "situation": g.get("situation"),
                "hand": g.get("hand"),
                "verdict": g.get("verdict"),
                "ev_loss_bb": r["ev_loss"],
                "when": r["started_at"],
            }
        )
    return out


def flagged_question(conn: sqlite3.Connection, decision_id: int) -> tuple[GameState, str]:
    token = encode_token({"k": "flagged", "d": decision_id})
    return flagged_state(decode_token(token), conn), token


def flagged_state(tok: dict[str, Any], conn: sqlite3.Connection) -> GameState:
    row = conn.execute("SELECT state_json FROM decisions WHERE id = ?", (int(tok["d"]),)).fetchone()
    if row is None:
        raise TrainError("no such decision")
    return state_from_json(json.loads(row["state_json"]))


# --- shared view and grading ---------------------------------------------------------------


def state_for(token: str, conn: sqlite3.Connection) -> tuple[Kind, GameState]:
    tok = decode_token(token)
    kind = tok.get("k")
    if kind == "preflop":
        return "preflop", preflop_state(tok)
    if kind == "postflop":
        return "postflop", postflop_state(tok, conn)
    if kind == "flagged":
        return "flagged", flagged_state(tok, conn)
    raise TrainError("bad question token")


def _act_text(state: GameState, a: Action) -> str:
    from gto.api.hands import action_text as pre_text

    return pre_text(a) if state.street == "preflop" else action_text(a)


def question_view(kind: Kind, state: GameState, token: str) -> dict[str, Any]:
    p = state.to_act
    assert p is not None and p == state.hero
    log = [
        {
            "street": r.street,
            "position": POSITIONS[r.player],
            "text": _act_text(state, r.action),
            "is_hero": r.player == p,
        }
        for r in state.history
        if not (r.street == "preflop" and r.action.type == "fold")
    ]
    to_call = state.current_bet - state.street_committed[p]
    return {
        "kind": kind,
        "token": token,
        "street": state.street,
        "position": POSITIONS[p],
        "hand": [card_str(c) for c in state.hole[p]],
        "board": [card_str(c) for c in state.board],
        "pot_bb": state.pot / 100,
        "to_call_bb": to_call / 100,
        "stack_bb": state.stacks[p] / 100,
        "log": log,
        "legal": [
            {"index": i, "text": _act_text(state, a), "type": a.type}
            for i, a in enumerate(legal_actions(state))
        ],
    }


GOOD = {"best", "in_mix"}


def grade_answer(
    state: GameState,
    index: int,
    oracle: PostflopOracle | None,
    accept_pct: float = 10.0,
    within_mix_pct: float = 10.0,
) -> dict[str, Any]:
    legal = legal_actions(state)
    if not 0 <= index < len(legal):
        raise TrainError("no such action")
    action = legal[index]
    g: dict[str, Any]
    if state.street == "preflop":
        pg = grade_preflop(state, action, accept_pct)
        g = asdict(pg) | {"kind": "preflop", "ev_loss_bb": None}
        scores = pg.freqs
    else:
        if oracle is None:
            raise TrainError("postflop grading needs the solver")
        qg = grade_postflop(oracle, state, action, within_mix_pct)
        g = asdict(qg) | {"kind": "postflop"}
        scores = qg.evs_bb
    best = None if scores is None else max(range(len(scores)), key=lambda i: scores[i])
    g["correct"] = g["verdict"] in GOOD
    g["best_index"] = best
    return g
