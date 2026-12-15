-- Basic tour (v2.1.1, R3): when an account finished or skipped the first-login tour, UTC ISO text.
-- Empty for every existing account, so each one sees the tour once after the update.
ALTER TABLE users ADD COLUMN tour_seen_at TEXT;
