"""Made-up data for the weight check tests (decision 013 part 2, slice 1). No real customer, plan or photo appears.

`WeightDb` gives a file-backed database, a fake clock and builders: `plan` stores an imported plan file with its lines
(written straight into plan_files and plan_lines, as the import would leave them), `sheet` stores a form A sheet whose
rows were read from one photo that came from Zalo (send time) or the website (upload time).
"""
import itertools
import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from hasc import weight_runner
from hasc.db import create_photo, create_sheet, get_connection

UTC = timezone.utc
NOW = datetime(2026, 12, 14, 9, 0, tzinfo=UTC)
PLAN_TIME = datetime(2026, 12, 10, 3, 0, tzinfo=UTC)
SENT = datetime(2026, 12, 13, 2, 0, tzinfo=UTC)
ROW = {"customer": "ACME", "film_type": "PE trong", "thickness_mic": "45", "width_mm": "1200", "length_mm": "1000",
       "net_kg": "49.7", "roll_code": None, "gross_kg": "52.0"}
_counter = itertools.count(1)


def plan_came_later(check):
    """True when the stored check used a plan received after the photo time (v2.1.3 R2.2)."""
    return bool((json.loads(check["inputs"]).get("plan") or {}).get("later"))


class WeightDb(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.db_path = self.root / "hasc.db"
        self.conn = self.connect()

    def connect(self, **kw):
        conn = get_connection(self.db_path, **kw)
        self.addCleanup(conn.close)
        return conn

    # --- plans -----------------------------------------------------------------------------------------------
    def plan(self, *lines, plan_time=PLAN_TIME, status="imported", name=None):
        """An imported plan file with `lines` (dicts for `line`). Returns (file id, [line ids])."""
        n = next(_counter)
        file_id = self.conn.execute(
            "INSERT INTO plan_files (sha256, content, display_name, source, received_at, plan_time, plan_time_source, "
            "status) VALUES (?, x'00', ?, 'web', ?, ?, 'saved', ?)",
            (f"sha{n}", name or f"KHSX {n}.xlsx", plan_time.isoformat(), plan_time.isoformat(), status)).lastrowid
        ids = []
        for offset, line in enumerate(lines):
            ids.append(self.line(file_id, 12 + offset, **line))
        self.conn.commit()
        return file_id, ids

    def line(self, file_id, row, customer="ACME", thickness=45, width=1200, kl=49.7, metres=1005, code="CT101",
             sheet="KHSX 12.26", check="ok"):
        """One plan line. check='ok' gives it the printed KL/cuộn as its effective target; 'ask' leaves it with none
        until someone keeps or corrects it (R8)."""
        return self.conn.execute(
            "INSERT INTO plan_lines (file_id, sheet, row, layout, machine, customer, customer_key, thickness, width, "
            "kl, metres, code, check_status, check_rule) VALUES (?, ?, ?, 'standard', 'T1', ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (file_id, sheet, row, customer, customer.casefold(), thickness, width, kl, metres, code, check,
             1 if check == "ok" else 9)).lastrowid

    # --- sheets ----------------------------------------------------------------------------------------------
    def sheet(self, *rows, layout="form_a", photo="zalo", sent=SENT, uploaded=None, machine="T1", shift=1, page_no=1):
        """A sheet read from one photo. A row is a dict over ROW: a value may be (value, flag), or None for no cell.
        `photo` is 'zalo' (time = send time) or 'web' (time = upload time). Returns (sheet id, [row ids])."""
        sheet_id = create_sheet(self.conn, form="BMMT01-2022/HASC", machine=machine, production_date="2026-12-13",
                                shift=shift, page_no=page_no, status="needs_review")
        self.conn.execute("UPDATE sheets SET layout = ? WHERE id = ?", (layout, sheet_id))
        uploaded = uploaded or sent + timedelta(minutes=10)
        photo_id = create_photo(self.conn, sheet_id=sheet_id, path="p.jpg", sha256=f"h{next(_counter)}",
                                uploaded_at=uploaded.isoformat())
        if photo == "zalo":
            self.conn.execute(
                "INSERT INTO zalo_inbox (chat_id, chat_type, message_id, staging, command, sent_at, received_at, status, "
                "photo_id, sheet_id) VALUES ('c', 'GROUP', ?, 0, 0, ?, ?, 'filed', ?, ?)",
                (f"m{next(_counter)}", sent.isoformat(), (sent + timedelta(minutes=1)).isoformat(), photo_id, sheet_id))
        row_ids = [self.row(sheet_id, position, photo_id, spec) for position, spec in enumerate(rows)]
        self.conn.commit()
        return sheet_id, row_ids

    def row(self, sheet_id, position, photo_id, spec):
        spec = {**ROW, **spec}
        photo_for = spec.pop("photo_for", {})  # field -> photo id, for cells that came from another photo
        if spec.pop("no_photo", False):  # cells with no photo behind them, as a person typed them
            photo_id = None
        row_id = self.conn.execute("INSERT INTO rows (sheet_id, row_key, position) VALUES (?, ?, ?)",
                                   (sheet_id, spec["roll_code"] or str(position + 1), position)).lastrowid
        for field, value in spec.items():
            if value is None:
                continue
            value, flag = value if isinstance(value, tuple) else (value, "none")
            self.conn.execute(
                "INSERT INTO cells (row_id, field, value, source, source_photo_id, flag) VALUES (?, ?, ?, 'ai', ?, ?)",
                (row_id, field, value, photo_for.get(field, photo_id), flag))
        return row_id

    def set_cell(self, row_id, field, value, flag="none"):
        self.conn.execute("INSERT INTO cells (row_id, field, value, source, flag) VALUES (?, ?, ?, 'person', ?) "
                          "ON CONFLICT(row_id, field) DO UPDATE SET value = excluded.value, flag = excluded.flag",
                          (row_id, field, value, flag))
        self.conn.commit()

    # --- checks ----------------------------------------------------------------------------------------------
    def check(self, sheet_id, now=NOW, conn=None):
        return weight_runner.check_sheet(conn or self.conn, sheet_id, now, aliases={})

    def drain(self, now=NOW, conn=None):
        return weight_runner.drain(conn or self.conn, now, aliases={})

    def queued(self):
        return [r[0] for r in self.conn.execute("SELECT sheet_id FROM weight_recheck ORDER BY sheet_id")]

    def checks(self, row_id):
        return self.conn.execute("SELECT * FROM weight_checks WHERE row_id = ? ORDER BY id", (row_id,)).fetchall()

    def current(self, row_id):
        found = self.checks(row_id)
        return found[-1] if found else None

    def count_checks(self):
        return self.conn.execute("SELECT COUNT(*) FROM weight_checks").fetchone()[0]
