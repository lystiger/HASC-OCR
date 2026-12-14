-- Weight check recheck queue (decision 013 part 2, spec r5 K14 b as amended). A save of a sheet (browser review or
-- Excel upload) writes its row here in the same transaction as the save; the worker, which holds the customer alias
-- map, checks the sheet and deletes the row once the check committed. A row left behind is retried on the next pass,
-- whatever the sheet's age. Every save replaces the sheet's row with a new `id`, which AUTOINCREMENT never reuses, so
-- the drain deletes a row only if no save re-queued the sheet while it checked (a timestamp can repeat, TEST r2 F4; a
-- per-sheet counter restarts after a delete, TEST r3 F7).
CREATE TABLE weight_recheck (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    sheet_id INTEGER NOT NULL UNIQUE REFERENCES sheets(id) ON DELETE CASCADE,
    requested_at TEXT NOT NULL
);
