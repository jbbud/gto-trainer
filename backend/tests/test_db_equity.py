import json
from importlib import resources

from gto.cards import parse_cards
from gto.db import connect, get_settings, migrate, put_settings
from gto.evaluator import equity_vs_hand
from gto.settings import ScenarioSettings


def test_migrations_create_schema_and_are_idempotent() -> None:
    conn = connect(":memory:")
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"settings", "hands", "decisions", "drill_attempts", "spots"} <= tables
    v = conn.execute("PRAGMA user_version").fetchone()[0]
    assert v >= 1 and migrate(conn) == v


def test_settings_store_roundtrip(tmp_path) -> None:  # type: ignore[no-untyped-def]
    path = tmp_path / "x.sqlite"
    s = ScenarioSettings.model_validate(
        {"table": {"stack": 12_345}, "bet_menu": {"preflop": {"chart": None}}}
    )
    put_settings(connect(path), s)
    put_settings(connect(path), s)  # idempotent
    assert get_settings(connect(path), s.hash_bytes()) == s
    assert get_settings(connect(path), b"\x00" * 8) is None


def test_equity_symmetry_and_river() -> None:
    a, b = parse_cards(["Ah", "Kh"]), parse_cards(["Qs", "Qd"])
    board = parse_cards(["2h", "7h", "Tc"])
    e = equity_vs_hand(a, b, board)
    assert abs(e + equity_vs_hand(b, a, board) - 1) < 1e-12
    # Flush draw + 2 overcards vs overpair on the flop: ~ 54%
    assert 0.50 < e < 0.58
    river = parse_cards(["2h", "7h", "Tc", "3s", "4d"])
    assert equity_vs_hand(a, b, river) == 0.0
    assert equity_vs_hand(a, parse_cards(["Ad", "Kd"]), river) == 0.5


def test_preflop_table_entry_is_exact() -> None:
    data = json.loads(
        resources.files("gto.drills.data").joinpath("preflop_matchups.json").read_text()
    )
    row = next(m for m in data["matchups"] if m["hero"] == ["8s", "8d"])
    exact = equity_vs_hand(
        parse_cards(row["hero"]), parse_cards(row["villain"]), (), allow_slow=True
    )
    assert abs(exact - row["equity"]) < 1e-6


def test_equity_multiway_exact() -> None:
    from gto.evaluator import equity_multiway

    aa, kk, qq = parse_cards(["As", "Ad"]), parse_cards(["Ks", "Kd"]), parse_cards(["Qs", "Qd"])
    eq = equity_multiway([aa, kk, qq], parse_cards(["2c", "7h", "9c"]))
    assert abs(sum(eq) - 1) < 1e-12 and eq[0] > eq[1] > eq[2] > 0
    # river: decided; a three-way chop splits evenly
    assert equity_multiway([aa, kk, qq], parse_cards(["2c", "7h", "9c", "3h", "4d"])) == [1, 0, 0]
    board = parse_cards(["Ah", "Kh", "Qh", "Jh", "Th"])
    assert equity_multiway([aa, kk, qq], board) == [1 / 3] * 3
