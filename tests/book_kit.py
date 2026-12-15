"""Fixtures for the clean daily report and the book tests: sheets on any day, rolls, weight checks."""
from datetime import date

from hasc.db import create_photo, create_row, create_sheet, create_user, get_connection, mark_photo_invalid, upsert_cell
from tests import test_daily_report as daily

FORM = daily.FORM


class Days:
    """Sheets on any day, for the book. Each sheet has one photo and rolls of one product."""

    def open_database(self, path):
        self.conn = get_connection(path)
        self.addCleanup(self.conn.close)
        self.an = create_user(self.conn, "an", "hash", "operator")
        self.photos = 0

    def sheet(self, day, status="reviewed", machine="T1", shift=1, page_no=1, invalid_photo=False):
        sheet_id = create_sheet(self.conn, form=FORM, machine=machine, production_date=day.isoformat(), shift=shift,
                                page_no=page_no, status=status)
        self.photos += 1
        photo_id = create_photo(self.conn, sheet_id=sheet_id, path=f"p{self.photos}.jpg", sha256=f"sha{self.photos}",
                                uploaded_by=self.an)
        if invalid_photo:
            mark_photo_invalid(self.conn, photo_id, self.an)
        return sheet_id, photo_id

    def roll(self, sheet_id, photo_id, net, customer="Alpha", length=1500):
        position = self.conn.execute("SELECT COUNT(*) FROM rows WHERE sheet_id = ?", (sheet_id,)).fetchone()[0] + 1
        row_id = create_row(self.conn, sheet_id, str(position), position)
        for field, value in {"customer": customer, "film_type": "GT", "thickness_mic": 40, "width_mm": 500,
                             "length_mm": length, "net_kg": net}.items():
            upsert_cell(self.conn, row_id, field, str(value), source_photo_id=photo_id)
        return row_id

    def check(self, row_id, status):
        sheet_id = self.conn.execute("SELECT sheet_id FROM rows WHERE id = ?", (row_id,)).fetchone()[0]
        self.conn.execute(
            "INSERT INTO weight_checks (row_id, sheet_id, checked_at, check_version, fingerprint, inputs, status, shadow_status) "
            "VALUES (?, ?, '2026-12-01T00:00:00Z', 1, ?, '{}', ?, 'ok')",
            (row_id, sheet_id, f"f{self.conn.execute('SELECT COUNT(*) FROM weight_checks').fetchone()[0]}", status))
        self.conn.commit()

    def reviewed_day(self, day, net=10.0):
        sheet_id, photo_id = self.sheet(day)
        self.roll(sheet_id, photo_id, net)
        return sheet_id


def lines_of(ws):
    return [[ws.cell(r, c).value for c in range(1, 11)] for r in range(1, ws.max_row + 1)]


def alpha(ws):
    return next(row for row in lines_of(ws) if row[1] == "Alpha")
