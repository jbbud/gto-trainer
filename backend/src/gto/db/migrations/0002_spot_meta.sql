-- Solution library metadata (Stage 3). `spots` came from DESIGN.md section 11.
ALTER TABLE spots ADD COLUMN label TEXT;
ALTER TABLE spots ADD COLUMN spec_json TEXT;
ALTER TABLE spots ADD COLUMN seconds REAL;
ALTER TABLE spots ADD COLUMN bytes INTEGER;
ALTER TABLE spots ADD COLUMN iterations INTEGER;
