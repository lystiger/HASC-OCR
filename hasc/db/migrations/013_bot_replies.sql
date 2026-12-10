-- foreign_keys: off
-- Bot replies (decision 012, bot-replies spec r4). The inbox gains `receipt_key` (the reply window a photo belongs
-- to) and the status `other_sheet` (a báo cáo ngày or báo cáo hạt, kept and not filed). SQLite cannot widen a CHECK
-- in place, so the inbox is rebuilt keeping every id and its AUTOINCREMENT counter. gate_calls points at the inbox:
-- the runner turns foreign keys off for a file that starts with the line above and checks them again before commit.
CREATE TABLE zalo_inbox_new (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    chat_id TEXT NOT NULL,
    chat_type TEXT NOT NULL,
    message_id TEXT NOT NULL,
    sender_id TEXT,
    sender_name TEXT,
    staging INTEGER NOT NULL,
    command INTEGER NOT NULL,
    sent_at TEXT,
    received_at TEXT NOT NULL,
    photo_url TEXT,
    status TEXT NOT NULL CHECK (status IN ('received', 'delivered', 'duplicate', 'rejected', 'failed',
                                           'filed', 'waiting', 'not_form', 'staging_checked', 'other_sheet')),
    attempts INTEGER NOT NULL DEFAULT 0,
    redeliveries INTEGER NOT NULL DEFAULT 0,
    last_error TEXT,
    path TEXT,
    sha256 TEXT,
    size_bytes INTEGER,
    delivered_at TEXT,
    gate_reply TEXT,
    gate_attempts INTEGER NOT NULL DEFAULT 0,
    reason TEXT,
    outcome TEXT,  -- new / resend / back / waiting / not_form / other_sheet; for staging, what would have happened
    production_date TEXT,
    shift INTEGER,
    page_no INTEGER,
    sheet_id INTEGER REFERENCES sheets(id) ON DELETE SET NULL,
    photo_id INTEGER REFERENCES photos(id) ON DELETE SET NULL,
    gated_at TEXT,
    receipt_key TEXT,  -- NULL: not in a reply window yet; 'reply:receipt:<first inbox id>': its window; 'pre-release': never replied to
    UNIQUE (chat_id, message_id)
);

-- Every row that exists now was received before replies existed: it never gets a receipt, a C4 text or a B8 text.
INSERT INTO zalo_inbox_new (id, chat_id, chat_type, message_id, sender_id, sender_name, staging, command, sent_at,
                            received_at, photo_url, status, attempts, redeliveries, last_error, path, sha256,
                            size_bytes, delivered_at, gate_reply, gate_attempts, reason, outcome, production_date,
                            shift, page_no, sheet_id, photo_id, gated_at, receipt_key)
SELECT id, chat_id, chat_type, message_id, sender_id, sender_name, staging, command, sent_at,
       received_at, photo_url, status, attempts, redeliveries, last_error, path, sha256,
       size_bytes, delivered_at, gate_reply, gate_attempts, reason, outcome, production_date,
       shift, page_no, sheet_id, photo_id, gated_at, 'pre-release'
FROM zalo_inbox;

DELETE FROM sqlite_sequence WHERE name = 'zalo_inbox_new';
UPDATE sqlite_sequence SET name = 'zalo_inbox_new' WHERE name = 'zalo_inbox';

DROP TABLE zalo_inbox;
ALTER TABLE zalo_inbox_new RENAME TO zalo_inbox;

CREATE INDEX idx_zalo_inbox_received_at ON zalo_inbox(received_at);
CREATE INDEX idx_zalo_inbox_sha256 ON zalo_inbox(sha256);
CREATE INDEX idx_zalo_inbox_status ON zalo_inbox(status);
CREATE INDEX idx_zalo_inbox_open_window ON zalo_inbox(chat_id, id) WHERE receipt_key IS NULL;
