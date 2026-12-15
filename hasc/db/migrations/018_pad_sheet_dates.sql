-- v2.1.2 (TEST r2 F07, r3 F08-F10): before v2.1.2, POST /api/photos stored a production day as typed, so "2026-12-2"
-- could sit beside "2026-12-02". Every date filter, the daily report and the book compare the stored text, so such a
-- sheet fell out of its own day. Uploads now store YYYY-MM-DD; this pads the sheets already stored.
-- Only a day of the form YYYY-M-D (month and day one or two digits) is changed. A sheet whose padded key (form,
-- machine, day, shift, page) is already taken by another sheet is left as it is: merging two sheets is the office's call.
UPDATE sheets
SET production_date = (
    SELECT substr(s, 1, 5) || printf('%02d', m) || '-' || printf('%02d', d)
    FROM (SELECT sheets.production_date AS s,
                 CAST(substr(sheets.production_date, 6, instr(substr(sheets.production_date, 6), '-') - 1) AS INTEGER) AS m,
                 CAST(substr(sheets.production_date, 6 + instr(substr(sheets.production_date, 6), '-')) AS INTEGER) AS d)
)
WHERE length(production_date) BETWEEN 8 AND 9
  AND (production_date GLOB '[0-9][0-9][0-9][0-9]-[0-9]-[0-9]'
       OR production_date GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9]'
       OR production_date GLOB '[0-9][0-9][0-9][0-9]-[0-9]-[0-9][0-9]')
  AND NOT EXISTS (
    SELECT 1 FROM sheets AS twin
    WHERE twin.id != sheets.id AND twin.form = sheets.form AND twin.machine = sheets.machine
      AND twin.shift = sheets.shift AND twin.page_no = sheets.page_no
      AND twin.production_date = (
        SELECT substr(s, 1, 5) || printf('%02d', m) || '-' || printf('%02d', d)
        FROM (SELECT sheets.production_date AS s,
                     CAST(substr(sheets.production_date, 6, instr(substr(sheets.production_date, 6), '-') - 1) AS INTEGER) AS m,
                     CAST(substr(sheets.production_date, 6 + instr(substr(sheets.production_date, 6), '-')) AS INTEGER) AS d)
      )
  );
