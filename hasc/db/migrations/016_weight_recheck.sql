-- Weight check recheck queue (decision 013 part 2, spec r5 K14 b as amended). A save of a sheet (browser review or
-- Excel upload) writes its row here in the same transaction as the save; the worker, which holds the customer alias
-- map, checks the sheet and deletes the row once the check committed. A row left behind is retried on the next pass,
-- whatever the sheet's age. `generation` goes up by one with each save, so the drain deletes a row only if no save
-- re-queued the sheet while it checked; a timestamp could repeat (TEST r2 F4).
CREATE TABLE weight_recheck (
    sheet_id INTEGER PRIMARY KEY REFERENCES sheets(id) ON DELETE CASCADE,
    requested_at TEXT NOT NULL,
    generation INTEGER NOT NULL DEFAULT 1
);
