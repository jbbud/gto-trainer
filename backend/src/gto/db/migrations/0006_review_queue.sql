-- Spaced repetition of missed and flagged spots.
CREATE TABLE review_items (
    id               INTEGER PRIMARY KEY,
    token            TEXT NOT NULL UNIQUE,   -- question token (gto.train) that rebuilds the spot
    source           TEXT NOT NULL,          -- 'decision' (table) | 'train'
    source_id        INTEGER,                -- decisions.id or drill_attempts.id
    reason           TEXT NOT NULL,          -- 'mistake' | 'flagged'
    street           TEXT,
    situation        TEXT,
    hand_json        TEXT,
    spot_key         TEXT,                   -- solved spot it needs (kept out of cache eviction)
    note             TEXT,                   -- what went wrong the first time
    created_at       TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    due_at           TEXT NOT NULL,
    interval_days    REAL NOT NULL DEFAULT 0,
    ease             REAL NOT NULL DEFAULT 2.5,
    reps             INTEGER NOT NULL DEFAULT 0,
    lapses           INTEGER NOT NULL DEFAULT 0,
    last_result      TEXT,
    last_reviewed_at TEXT,
    active           INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX review_items_due ON review_items(active, due_at);
