-- LRU cache bookkeeping for solved spots (Stage 3 lookahead + 10 GB cap).
ALTER TABLE spots ADD COLUMN last_used TEXT;
UPDATE spots SET last_used = solved_at;
