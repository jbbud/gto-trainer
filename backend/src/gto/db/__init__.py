"""SQLite access: connection, migrations, and small typed helpers.

Migrations are numbered ``NNNN_name.sql`` files in ``migrations/``. ``PRAGMA user_version``
records the last applied number; ``connect`` applies any newer files in order, each in its
own transaction. Never edit an applied migration: add a new file.
"""

from __future__ import annotations

import os
import re
import sqlite3
from importlib import resources
from pathlib import Path

from gto.settings import ScenarioSettings

DEFAULT_DB_PATH = Path(__file__).resolve().parents[4] / "data" / "gto.sqlite"  # repo-root data/
_MIGRATION_RE = re.compile(r"^(\d{4})_[a-z0-9_]+\.sql$")


def db_path_from_env() -> Path:
    return Path(os.environ.get("GTO_DB_PATH", str(DEFAULT_DB_PATH)))


def _migrations() -> list[tuple[int, str]]:
    out = []
    for entry in resources.files("gto.db.migrations").iterdir():
        m = _MIGRATION_RE.match(entry.name)
        if m:
            out.append((int(m.group(1)), entry.read_text(encoding="utf-8")))
    out.sort()
    nums = [n for n, _ in out]
    if nums != list(range(1, len(nums) + 1)):
        raise RuntimeError(f"migrations must be numbered 1..N without gaps, got {nums}")
    return out


def migrate(conn: sqlite3.Connection) -> int:
    current = conn.execute("PRAGMA user_version").fetchone()[0]
    for num, sql in _migrations():
        if num <= current:
            continue
        conn.executescript(f"BEGIN;\n{sql}\nPRAGMA user_version = {num};\nCOMMIT;")
        current = num
    return int(current)


def connect(path: Path | str) -> sqlite3.Connection:
    """Open (creating if needed) and migrate. Use ':memory:' for tests."""
    if str(path) != ":memory:":
        Path(path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    if str(path) != ":memory:":
        conn.execute("PRAGMA journal_mode = WAL")
    migrate(conn)
    return conn


# --- settings ------------------------------------------------------------------------------


def put_settings(conn: sqlite3.Connection, s: ScenarioSettings) -> str:
    h = s.hash_hex()
    with conn:
        conn.execute(
            "INSERT OR IGNORE INTO settings (hash, json) VALUES (?, ?)", (h, s.canonical_json())
        )
    return h


def get_settings(conn: sqlite3.Connection, hash_bytes: bytes) -> ScenarioSettings | None:
    """Lookup by the 8-byte hash a hand code carries (pass to ``handcode.resolve_code``)."""
    row = conn.execute("SELECT json FROM settings WHERE hash = ?", (hash_bytes.hex(),)).fetchone()
    if row is None:
        return None
    return ScenarioSettings.model_validate_json(row["json"])
