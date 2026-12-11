-- KHSX import (decision 013 part 1, spec r3 R1). Three new tables, nothing existing is touched.
-- plan_files keeps the PDF bytes, so the file and its row commit together. The display name is shown only: it is
-- never a path and never chooses a layout. plan_lines is written in one transaction with the status change to
-- 'imported' (R2). plan_line_edits is append-only: one row per Keep or correction.
CREATE TABLE plan_files (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    sha256 TEXT NOT NULL UNIQUE,
    content BLOB NOT NULL,
    display_name TEXT NOT NULL,
    source TEXT NOT NULL CHECK (source IN ('web', 'folder')),
    uploaded_by INTEGER REFERENCES users(id) ON DELETE SET NULL,  -- NULL for source 'folder'
    received_at TEXT NOT NULL,
    plan_time TEXT,  -- UTC; set when imported
    plan_time_source TEXT CHECK (plan_time_source IN ('header', 'file_name', 'received')),
    status TEXT NOT NULL CHECK (status IN ('received', 'importing', 'imported', 'failed', 'withdrawn')),
    withdrawn_from TEXT CHECK (withdrawn_from IN ('received', 'importing', 'imported', 'failed')),
    error TEXT,
    pages INTEGER,
    lines_standard INTEGER,
    lines_song_sao INTEGER,
    lines_bag INTEGER,
    lines_unparsed INTEGER,
    lines_ok INTEGER,
    lines_ask INTEGER,
    lines_none INTEGER,
    lines_skipped INTEGER,
    import_seconds REAL,
    withdrawn_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
    withdrawn_at TEXT
);
CREATE INDEX idx_plan_files_status ON plan_files (status, id);

CREATE TABLE plan_lines (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    file_id INTEGER NOT NULL REFERENCES plan_files(id) ON DELETE CASCADE,
    page INTEGER NOT NULL,
    position INTEGER NOT NULL,
    layout TEXT NOT NULL CHECK (layout IN ('standard', 'song_sao', 'bag', 'unparsed')),
    machine TEXT NOT NULL,
    customer TEXT,
    customer_key TEXT,
    order_date TEXT,
    product TEXT,
    code TEXT,
    core TEXT,
    thickness_text TEXT, thickness REAL,
    width_text TEXT, width REAL,
    per_core_text TEXT, per_core REAL,
    metres_text TEXT, metres REAL,
    rolls_text TEXT, rolls REAL,
    total_metres_text TEXT, total_metres REAL,
    kl_text TEXT, kl REAL,
    total_kl_text TEXT, total_kl REAL,
    note TEXT,
    raw_text TEXT NOT NULL,
    check_status TEXT NOT NULL CHECK (check_status IN ('ok', 'ask', 'none')),
    check_rule INTEGER NOT NULL,
    check_reason TEXT,
    total_kl_off INTEGER NOT NULL DEFAULT 0 CHECK (total_kl_off IN (0, 1)),
    version INTEGER NOT NULL DEFAULT 1,
    UNIQUE (file_id, page, position)
);
CREATE INDEX idx_plan_lines_key ON plan_lines (customer_key, thickness, width);

CREATE TABLE plan_line_edits (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    line_id INTEGER NOT NULL REFERENCES plan_lines(id) ON DELETE CASCADE,
    action TEXT NOT NULL CHECK (action IN ('keep', 'correct')),
    value REAL,  -- the corrected KL/cuộn; NULL for keep (the target is then the printed value)
    old_target REAL,  -- the effective target before this edit; NULL when there was none
    user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    at TEXT NOT NULL
);
CREATE INDEX idx_plan_line_edits_line ON plan_line_edits (line_id, id);
