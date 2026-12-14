-- Weight check (decision 013 part 2, spec r5, slice 1). Two new tables, nothing existing is touched.
-- weight_checks is the defect record: one row per check of one roll row. A row's current check is its newest
-- (highest id); an older one stays as history. `fingerprint` is the hash of `inputs`, the one record every decision
-- reads (K13), so a recheck with the same fingerprint writes nothing. The live columns are what Hồ sơ shows; the
-- shadow columns hold the deterministic target (plan kg per metre x Dài, else a formula row), computed beside it and
-- read by nothing in slice 1 (K7).
CREATE TABLE weight_formulas (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    match_product TEXT NOT NULL DEFAULT '',   -- a product word, folded; empty matches every roll
    match_customer TEXT NOT NULL DEFAULT '',  -- the customer's standard name (alias map); empty matches every customer
    match_machine TEXT NOT NULL DEFAULT '',   -- machine codes, comma separated; empty matches every machine
    shape TEXT NOT NULL CHECK (shape IN ('flat', 'tube', 'bag')),
    density REAL NOT NULL CHECK (density BETWEEN 0.5 AND 2.0),
    minus_one INTEGER NOT NULL DEFAULT 0 CHECK (minus_one IN (0, 1)),
    multiplier REAL NOT NULL DEFAULT 1.0 CHECK (multiplier > 0),
    tolerance_pct REAL,                       -- NULL: the default tolerance
    priority INTEGER NOT NULL DEFAULT 100,    -- lower wins among equally specific rows
    effective_from TEXT,                      -- UTC; NULL: always
    active INTEGER NOT NULL DEFAULT 1 CHECK (active IN (0, 1)),
    version INTEGER NOT NULL DEFAULT 1  -- who changed a row and when, with its old values, comes with the editing UI (slice 3)
);

-- K7 seed rows. Q1: 0.92 without the minus one for standard film. T2,3 needs Hông, which form A does not carry, so
-- it is seeded inactive.
INSERT INTO weight_formulas (name, match_product, match_customer, match_machine, shape, density, minus_one, priority, active)
VALUES ('Màng chuẩn', '', '', '', 'flat', 0.92, 0, 1000, 1),
       ('Song Sao', '', 'Song Sao', '', 'flat', 0.93, 0, 100, 1),
       ('T2,3', '', '', 'T2,T3', 'bag', 0.925, 1, 100, 0);

CREATE TABLE weight_checks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    row_id INTEGER NOT NULL REFERENCES rows(id) ON DELETE CASCADE,
    sheet_id INTEGER NOT NULL REFERENCES sheets(id) ON DELETE CASCADE,
    checked_at TEXT NOT NULL,
    check_version INTEGER NOT NULL,
    fingerprint TEXT NOT NULL,
    inputs TEXT NOT NULL,  -- the K13 record as JSON
    -- what was read
    photo_id INTEGER REFERENCES photos(id) ON DELETE SET NULL,
    photo_time TEXT,  -- UTC
    customer TEXT,
    product_word TEXT,
    machine TEXT,
    thickness REAL,
    width REAL,
    length REAL,
    net_kg REAL,
    -- live result (W1, W5)
    status TEXT NOT NULL CHECK (status IN ('ok', 'over_limit', 'no_rule', 'incomplete')),
    reason TEXT,  -- no_rule: plan_conflict / no_plan; incomplete: the field name or no_photo_time
    target_kg REAL,
    source TEXT,  -- plan:<line id>[,<line id>...]
    plan_file_id INTEGER REFERENCES plan_files(id) ON DELETE SET NULL,
    plan_line_ids TEXT,  -- JSON list of the lines used
    plan_product_codes TEXT,
    tolerance_pct REAL,
    tolerance_floor_kg REAL,
    tolerance_source TEXT NOT NULL DEFAULT 'default',
    diff_kg REAL,
    diff_pct REAL,
    -- shadow result (W1s, K7)
    shadow_target REAL,
    shadow_source TEXT,  -- plan_rate:<line ids> or formula:<row id>
    shadow_status TEXT NOT NULL CHECK (shadow_status IN ('ok', 'over_limit', 'no_rule', 'incomplete', 'error')),
    shadow_reason TEXT
);
CREATE INDEX idx_weight_checks_row ON weight_checks (row_id, id);
CREATE INDEX idx_weight_checks_sheet ON weight_checks (sheet_id);
