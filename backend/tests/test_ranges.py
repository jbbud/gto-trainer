"""Hand-strength groups used by the postflop range view."""

from __future__ import annotations

import pytest

from gto.cards import parse_cards
from gto.game.ranges import BUCKETS, bucket_of

STRONG, TOP, WEAK, DRAW, AIR = BUCKETS


@pytest.mark.parametrize(
    "hole,board,group",
    [
        ("KsQd", "Kh7d2c", TOP),  # top pair
        ("AcAd", "Kh7d2c", TOP),  # overpair
        ("7s8s", "Kh7d2c", WEAK),  # middle pair
        ("3s3d", "Kh7d2c", WEAK),  # underpair
        ("2d2s", "Kh7d2c", STRONG),  # set
        ("Kd7c", "Kh7d2c", STRONG),  # two pair, both cards
        ("Kd9c", "KhKs2c", STRONG),  # trips
        ("9c8c", "Kh7d6c", DRAW),  # open-ender
        ("AhTh", "Kh7h2c", DRAW),  # flush draw
        ("QhJh", "Kh7d2c", AIR),  # backdoors only
        ("9s8d", "Kh7d2c", AIR),
    ],
)
def test_buckets(hole: str, board: str, group: str) -> None:
    h = parse_cards([hole[:2], hole[2:]])
    b = parse_cards([board[i : i + 2] for i in range(0, len(board), 2)])
    assert bucket_of((h[0], h[1]), b) == group


def test_board_straight_on_river_is_not_strong() -> None:
    h = parse_cards(["2c", "3d"])
    b = parse_cards(["9h", "Ts", "Jd", "Qc", "Kh"])  # the board is a straight
    assert bucket_of((h[0], h[1]), b) == AIR
