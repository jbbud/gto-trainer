-- Initial schema: every table from DESIGN.md section 11 plus `settings`, so later stages
-- start from a stable shape. Seeds are TEXT because they are unsigned 64-bit and SQLite
-- INTEGER is signed 64-bit.

CREATE TABLE settings (
    hash        TEXT PRIMARY KEY,          -- ScenarioSettings.hash_hex()
    json        TEXT NOT NULL,             -- canonical JSON
    created_at  TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

CREATE TABLE hands (
    id             INTEGER PRIMARY KEY,
    seed           TEXT NOT NULL,
    code           TEXT NOT NULL,
    settings_hash  TEXT NOT NULL REFERENCES settings(hash),
    settings_json  TEXT NOT NULL,
    started_at     TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);
CREATE INDEX hands_code ON hands(code);

CREATE TABLE decisions (
    id          INTEGER PRIMARY KEY,
    hand_id     INTEGER NOT NULL REFERENCES hands(id) ON DELETE CASCADE,
    idx         INTEGER NOT NULL,
    street      TEXT NOT NULL,
    state_json  TEXT NOT NULL,
    action      TEXT NOT NULL,
    solver_json TEXT,
    ev_loss     REAL,
    flagged     INTEGER NOT NULL DEFAULT 0,
    UNIQUE (hand_id, idx)
);
CREATE INDEX decisions_flagged ON decisions(flagged) WHERE flagged = 1;

CREATE TABLE drill_attempts (
    id             INTEGER PRIMARY KEY,
    type           TEXT NOT NULL,
    mode           TEXT NOT NULL CHECK (mode IN ('timed', 'estimation', 'untimed')),
    difficulty     INTEGER NOT NULL,
    seed           TEXT NOT NULL,
    params_json    TEXT NOT NULL,          -- question as shown (prompt, facts, cards)
    answer         REAL,                   -- user's answer; NULL if timed out unanswered
    correct_answer REAL NOT NULL,
    error          REAL,                   -- answer - correct_answer
    allowed_error  REAL NOT NULL,
    correct        INTEGER NOT NULL,
    time_ms        INTEGER NOT NULL,
    time_limit_ms  INTEGER,                -- speed target; a hard limit only in timed mode
    created_at     TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);
CREATE INDEX drill_attempts_type_mode ON drill_attempts(type, mode, id);

CREATE TABLE spots (
    key            TEXT PRIMARY KEY,
    path           TEXT NOT NULL,
    solved_at      TEXT NOT NULL,
    exploitability REAL
);
