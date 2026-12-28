-- Where a solved spot came from (settings, seed, preflop actions), so Stage 6 drills can
-- rebuild a real hand state at any of its decision points.
ALTER TABLE spots ADD COLUMN origin_json TEXT;
