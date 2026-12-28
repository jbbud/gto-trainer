-- Hand history (Stage 6/7): a summary stored when a hand finishes, so the history list does
-- not have to replay every hand.
ALTER TABLE hands ADD COLUMN finished_at TEXT;
ALTER TABLE hands ADD COLUMN summary_json TEXT;
