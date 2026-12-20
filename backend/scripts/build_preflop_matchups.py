"""Precompute exact preflop all-in equities for the hand-equity drill.

Run from backend/:  uv run python scripts/build_preflop_matchups.py
Writes src/gto/drills/data/preflop_matchups.json. Takes a few minutes (exact enumeration).
Equity is invariant under suit permutation and the drill applies a random one, so each
entry stands for every suit-isomorphic variant.
"""

from __future__ import annotations

import json
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from gto.cards import parse_cards
from gto.evaluator import equity_vs_hand

MATCHUPS: list[tuple[str, str, str]] = [
    # (hero, villain, category)
    ("QhQc", "AsKd", "pair vs two overcards"),
    ("QhQc", "AsKs", "pair vs two overcards (suited)"),
    ("2c2d", "AhKs", "small pair vs two overcards"),
    ("7c7d", "AsKs", "pair vs two overcards (suited)"),
    ("JhJd", "AcQc", "pair vs two overcards (suited)"),
    ("TsTd", "AhJc", "pair vs two overcards"),
    ("9s9d", "Ah5c", "pair vs one overcard"),
    ("JsJd", "Ah2c", "pair vs one overcard"),
    ("AhAd", "KsQs", "pair vs two undercards (suited)"),
    ("KhKd", "7s6s", "pair vs suited connector"),
    ("AhAd", "8s7s", "aces vs suited connector"),
    ("JhJd", "Ts9s", "pair vs suited connector below"),
    ("8h8d", "7c6c", "pair vs suited connector below"),
    ("AsAh", "KsKh", "overpair vs underpair"),
    ("KdKc", "2h2s", "big pair vs small pair"),
    ("8s8d", "7h7c", "pair vs slightly smaller pair"),
    ("AsKd", "AhQc", "domination (kicker)"),
    ("AsKs", "AdJd", "domination, both suited"),
    ("KsQd", "KhJc", "domination (kicker)"),
    ("AhTd", "Th9c", "domination (shared ten)"),
    ("AhKd", "Kc2c", "domination (shared king)"),
    ("AhKd", "7c6c", "two overs vs suited connector"),
    ("AsKd", "JhTh", "two overs vs suited connector"),
    ("AsQd", "KhJc", "high card vs two middles"),
    ("Ah2d", "KsQc", "ace-rag vs two broadways"),
    ("AhKh", "AdKs", "same hand, one suited"),
    ("AhKd", "AsKc", "identical hands"),
    ("5s4s", "AhKd", "suited connector vs AK"),
    ("6c6d", "5h4h", "pair vs suited connector below"),
    ("TsTd", "Ah9h", "pair vs overcard + undercard suited"),
    ("KsJs", "QhTh", "suited broadway vs suited broadway"),
    ("AhQh", "JsJc", "AQs vs jacks"),
    ("9h8h", "Ac2c", "suited connector vs suited ace"),
    ("AhJd", "KsKc", "ace-jack vs kings"),
    ("QsJs", "AhAc", "suited connector vs aces"),
    ("7h2d", "AsAd", "worst hand vs aces"),
]


def compute(entry: tuple[str, str, str]) -> dict[str, object]:
    hero, villain, cat = entry
    h, v = parse_cards([hero[:2], hero[2:]]), parse_cards([villain[:2], villain[2:]])
    eq = equity_vs_hand(h, v, (), allow_slow=True)
    return {
        "hero": [hero[:2], hero[2:]],
        "villain": [villain[:2], villain[2:]],
        "category": cat,
        "equity": round(eq, 6),
    }


def main() -> None:
    with ProcessPoolExecutor() as pool:
        rows = list(pool.map(compute, MATCHUPS))
    out = Path(__file__).resolve().parents[1] / "src/gto/drills/data/preflop_matchups.json"
    out.write_text(
        json.dumps(
            {
                "note": "Exact preflop all-in equity (win + tie/2), full 5-card enumeration.",
                "generator": "scripts/build_preflop_matchups.py",
                "matchups": rows,
            },
            indent=1,
        )
        + "\n"
    )
    print(f"wrote {len(rows)} matchups to {out}")


if __name__ == "__main__":
    main()
