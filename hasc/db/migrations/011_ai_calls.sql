-- AI traces (decision 011, traces-watchdog-spec R1-R5): one row per paid attempt of the turn check, a read
-- (incl. second read and fallback) and the Zalo gate. Written before the request leaves ('interrupted', NULL
-- tokens and cost = unknown, not zero) and completed when it returns. raw_reply is the model's message text,
-- blanked after 90 days; it holds no image and no prompt text.
CREATE TABLE IF NOT EXISTS ai_calls (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    at TEXT NOT NULL,
    kind TEXT NOT NULL,  -- turn / read / read_second / gate
    model TEXT,
    prompt_hash TEXT,  -- first 12 hex of the sha256 of the prompt text sent
    photo_id INTEGER REFERENCES photos(id) ON DELETE SET NULL,
    read_job_id INTEGER REFERENCES read_jobs(id) ON DELETE SET NULL,
    gate_call_id INTEGER REFERENCES gate_calls(id) ON DELETE SET NULL,
    attempt INTEGER NOT NULL DEFAULT 1,
    latency_ms INTEGER,
    prompt_tokens INTEGER,
    completion_tokens INTEGER,
    cost_usd REAL,
    outcome TEXT NOT NULL CHECK (outcome IN ('ok', 'invalid_reply', 'transport_error', 'timeout', 'interrupted')),
    error TEXT,
    raw_reply TEXT
);
CREATE INDEX IF NOT EXISTS idx_ai_calls_at ON ai_calls(at);
CREATE INDEX IF NOT EXISTS idx_ai_calls_photo ON ai_calls(photo_id);
