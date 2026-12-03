-- Zalo QR self-join (Decision 007, zalo-qr-join-spec.md): approved private-chat senders stored
-- permanently in SQLite until an admin revokes them. The active join code lives in app_settings
-- under key 'zalo_join_code' (empty or absent means self-join is off).
CREATE TABLE IF NOT EXISTS zalo_senders (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    sender_id TEXT NOT NULL UNIQUE,
    display_name TEXT,
    active INTEGER NOT NULL DEFAULT 1,
    joined_at TEXT NOT NULL,
    last_photo_at TEXT,
    revoked_at TEXT,
    revoked_by INTEGER REFERENCES users(id) ON DELETE SET NULL
);
CREATE INDEX IF NOT EXISTS idx_zalo_senders_active ON zalo_senders(active, sender_id);
