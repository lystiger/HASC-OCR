-- Health watchdog (decision 011, traces-watchdog-spec R6-R12).
CREATE TABLE IF NOT EXISTS health_checks (
    name TEXT PRIMARY KEY,
    state TEXT NOT NULL CHECK (state IN ('ok', 'broken')),
    since TEXT NOT NULL,
    reason TEXT NOT NULL DEFAULT '',
    last_alert_at TEXT  -- when the last broken message or reminder was due, a skipped one included
);

-- One row per message; the unique key means a message is queued once and never sent twice.
CREATE TABLE IF NOT EXISTS notifications (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    key TEXT NOT NULL UNIQUE,
    chat_id TEXT NOT NULL,
    text TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('queued', 'sending', 'waiting', 'sent', 'failed', 'expired', 'skipped')),
    attempts INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,  -- never sent at or after this time
    last_try_at TEXT,
    sent_at TEXT,
    last_error TEXT
);
CREATE INDEX IF NOT EXISTS idx_notifications_status ON notifications(status);

CREATE TABLE IF NOT EXISTS watchdog_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    at TEXT NOT NULL,
    finished_at TEXT NOT NULL,
    retention_day TEXT  -- the Vietnam date, when this run left no old raw reply behind
);
