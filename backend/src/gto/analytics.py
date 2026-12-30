"""Leak report: group graded decisions into spot categories and rank where you lose.

Works from the grade dicts stored with every table decision (``decisions.solver_json``) and
every Train answer (``drill_attempts.params_json``). Each decision gets a category (the spot
type), and each mistake a direction (e.g. 'folded too much'). Preflop is ranked by mistakes
(charts carry no EV); postflop by EV lost in bb.
"""

from __future__ import annotations

import json
import re
import sqlite3
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any

PREFLOP_KIND = {0: "open", 1: "vs open", 2: "vs 3-bet"}
GOOD = {"best", "in_mix"}
UNGRADED = {"forced", "off_chart", "off_range"}
MIN_SAMPLE = 3


def _raises_from_line(line: str) -> int:
    return len(re.findall(r"\b(raise|allin)\b", line or ""))


def _pot_type(spot_label: str) -> str:
    line = spot_label.split(":", 1)[1] if ":" in spot_label else spot_label
    n = _raises_from_line(line)
    return {1: "single-raised pot", 2: "3-bet pot"}.get(n, "4-bet+ pot" if n >= 3 else "limped pot")


@dataclass
class Categorized:
    kind: str  # "preflop" | "postflop"
    category: str
    drill: dict[str, str]
    """Train filters that practise this category."""
    good: bool
    mistake: bool
    direction: str | None
    ev_loss: float | None


def categorize(g: dict[str, Any]) -> Categorized | None:
    """None for ungraded decisions (forced folds, off-chart/off-range hands)."""
    verdict = g.get("verdict")
    if verdict in UNGRADED or verdict is None:
        return None
    actions = [a.lower() for a in g.get("actions") or []]
    chosen = g.get("chosen", 0)
    name = actions[chosen] if 0 <= chosen < len(actions) else ""
    good = verdict in GOOD
    meta = g.get("meta") or {}
    if g.get("kind", "preflop") == "preflop" and "street" not in g:
        pos = meta.get("position") or g.get("position", "?")
        raises = meta.get("raises")
        if raises is None:
            raises = _raises_from_line(g.get("chart_line", ""))
        kind = PREFLOP_KIND.get(int(raises), "vs 4-bet+")
        line = g.get("chart_line") or ""
        acted = any(part.startswith(f"{pos} ") for part in line.split(", "))
        if int(raises) == 1 and " call" in line:
            kind = "vs open + call"  # squeeze spots
        elif int(raises) == 2 and line and not acted:
            kind = "cold vs 3-bet"
        freqs = g.get("freqs") or []
        best = max(range(len(freqs)), key=lambda i: freqs[i]) if freqs else None
        direction = None
        if not good and best is not None:
            best_name = actions[best]
            if name == "fold":
                direction = "folds hands the chart plays"
            elif best_name == "fold":
                direction = "plays hands the chart folds"
            elif name.startswith("call") and not best_name.startswith("call"):
                direction = "calls where the chart raises"
            else:
                direction = "raises where the chart calls"
        situation = {
            "open": "rfi",
            "vs open": "vs_open",
            "vs open + call": "squeeze",
            "vs 3-bet": "vs_3bet",
            "cold vs 3-bet": "cold_3bet",
        }.get(kind, "vs_4bet")
        return Categorized(
            kind="preflop",
            category=f"{pos} {kind}",
            drill={"tab": "preflop", "position": str(pos), "situation": situation},
            good=good,
            mistake=not good,
            direction=direction,
            ev_loss=None,
        )

    street = g.get("street") or meta.get("street") or "?"
    label = str(meta.get("spot_label") or "")
    matchup = label.split(":")[0] if label else ""
    oop = matchup.split(" vs ")[0] if " vs " in matchup else None
    pos = g.get("position") or meta.get("position")
    where = "IP" if oop and pos != oop else "OOP"
    if "-way)" in matchup:  # multiway: "BB, HJ, BTN (3-way)", first to act first
        seats = matchup.split(" (")[0].split(", ")
        where = "OOP" if pos == seats[0] else "IP" if pos == seats[-1] else "middle"
        where = f"multiway {where}"
    facing = (meta.get("facing_bb") or 0) > 0
    role = "facing a bet" if facing else "checked to / first in"
    evs = g.get("evs_bb") or []
    best = max(range(len(evs)), key=lambda i: evs[i]) if evs else None
    loss = g.get("ev_loss_bb")
    mistake = verdict in ("mistake", "blunder")
    direction = None
    if verdict not in GOOD and best is not None:
        best_name = actions[best]
        if facing:
            if name == "fold":
                direction = "folds too much"
            elif best_name == "fold":
                direction = "calls/raises too much"
            elif name.startswith("call"):
                direction = "calls where the solver raises"
            else:
                direction = "raises where the solver calls"
        else:
            if name == "check":
                direction = "checks where the solver bets"
            elif best_name == "check":
                direction = "bets where the solver checks"
            else:
                direction = "picks the wrong bet size"
    return Categorized(
        kind="postflop",
        category=f"{street.capitalize()}, {role}, {_pot_type(label)}, {where}",
        drill={"tab": "postflop", "matchup": matchup},
        good=verdict in GOOD,
        mistake=mistake,
        direction=direction,
        ev_loss=float(loss) if loss is not None else None,
    )


@dataclass
class Bucket:
    kind: str
    category: str
    drill: dict[str, str]
    n: int = 0
    good: int = 0
    mistakes: int = 0
    ev_loss: float = 0.0
    directions: dict[str, int] = field(default_factory=lambda: defaultdict(int))

    def to_json(self) -> dict[str, Any]:
        top = max(self.directions.items(), key=lambda kv: kv[1]) if self.directions else None
        return {
            "kind": self.kind,
            "category": self.category,
            "drill": self.drill,
            "n": self.n,
            "accuracy": self.good / self.n if self.n else None,
            "mistakes": self.mistakes,
            "ev_loss_bb": round(self.ev_loss, 3),
            "avg_ev_loss_bb": round(self.ev_loss / self.n, 3)
            if self.kind == "postflop" and self.n
            else None,
            "tendency": {"text": top[0], "count": top[1]} if top else None,
            "tendencies": [
                {"text": t, "count": n}
                for t, n in sorted(self.directions.items(), key=lambda kv: -kv[1])
            ],
            "enough_data": self.n >= MIN_SAMPLE,
        }


def _grades(conn: sqlite3.Connection, source: str, since: str | None) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    if source in ("all", "table"):
        q = "SELECT d.solver_json FROM decisions d JOIN hands h ON h.id = d.hand_id"
        args: tuple[Any, ...] = ()
        if since:
            q += " WHERE h.started_at >= ?"
            args = (since,)
        out += [json.loads(r[0]) for r in conn.execute(q, args)]
    if source in ("all", "drills"):
        q = "SELECT params_json FROM drill_attempts WHERE type LIKE 'train_%'"
        args = ()
        if since:
            q += " AND created_at >= ?"
            args = (since,)
        for (p,) in conn.execute(q, args):
            g = json.loads(p).get("grade")
            if g:
                out.append(g)
    return out


def leak_report(
    conn: sqlite3.Connection, source: str = "all", since: str | None = None
) -> dict[str, Any]:
    buckets: dict[tuple[str, str], Bucket] = {}
    totals = {"preflop": [0, 0], "postflop": [0, 0]}
    post_loss = 0.0
    ungraded = 0
    for g in _grades(conn, source, since):
        c = categorize(g)
        if c is None:
            ungraded += 1
            continue
        b = buckets.setdefault((c.kind, c.category), Bucket(c.kind, c.category, c.drill))
        b.n += 1
        b.good += c.good
        b.mistakes += c.mistake
        if c.ev_loss is not None:
            b.ev_loss += c.ev_loss
            post_loss += c.ev_loss
        if c.direction:
            b.directions[c.direction] += 1
        totals[c.kind][0] += 1
        totals[c.kind][1] += c.good

    def rank_pre(b: Bucket) -> tuple[bool, float, int]:
        return (b.n >= MIN_SAMPLE, b.mistakes / b.n, b.mistakes)

    def rank_post(b: Bucket) -> tuple[bool, float]:
        return (b.n >= MIN_SAMPLE, b.ev_loss)

    pre_rows = sorted(
        (b for b in buckets.values() if b.kind == "preflop"), key=rank_pre, reverse=True
    )
    post_rows = sorted(
        (b for b in buckets.values() if b.kind == "postflop"), key=rank_post, reverse=True
    )
    top = [b for b in post_rows if b.n >= MIN_SAMPLE and b.ev_loss > 0][:3] + [
        b for b in pre_rows if b.n >= MIN_SAMPLE and b.mistakes > 0
    ][:3]
    n_post = totals["postflop"][0]
    return {
        "source": source,
        "summary": {
            "preflop_decisions": totals["preflop"][0],
            "preflop_accuracy": totals["preflop"][1] / totals["preflop"][0]
            if totals["preflop"][0]
            else None,
            "postflop_decisions": n_post,
            "postflop_accuracy": totals["postflop"][1] / n_post if n_post else None,
            "postflop_ev_loss_bb": round(post_loss, 3),
            "postflop_avg_ev_loss_bb": round(post_loss / n_post, 3) if n_post else None,
            "ungraded": ungraded,
        },
        "top_leaks": [b.to_json() for b in top],
        "preflop": [b.to_json() for b in pre_rows],
        "postflop": [b.to_json() for b in post_rows],
        "min_sample": MIN_SAMPLE,
    }
