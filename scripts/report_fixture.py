"""Made-up December 2026 data and the report downloads built from it (v2.1.5 acceptance 1).

    PYTHONPATH=. python scripts/report_fixture.py [--out evidence/v2.1.5/renders]

Writes the daily bản in and tất cả of 15/12/2026 and the month book (bản in and tất cả) as .xlsx. The data is invented:
made-up customers, weights and users; nothing from a real database. Open them in Excel or LibreOffice, or run
`scripts/report_preview.py` for a quick look without either.
"""
import argparse
from datetime import date
from pathlib import Path
import tempfile

from hasc.db import create_photo, create_row, create_sheet, create_user, get_connection, upsert_cell
from hasc.excel import build_daily_report
from hasc.excel.book import build_book, month_of

FORM = "BMMT01-2022/HASC"
ZALO_MACHINE = ""
CUSTOMERS = ("Bao bì An Phát", "Vạn Thành", "Sao Mai", "Hải Long", "Minh Anh")


class Fixture:
    def __init__(self, path):
        self.conn = get_connection(path)
        self.leads = {1: create_user(self.conn, "lan", "x", "operator"), 2: create_user(self.conn, "hoa", "x", "operator")}
        self.photos = 0

    def sheet(self, day, machine, shift, status="reviewed", layout="form_a", page_no=1):
        sheet = create_sheet(self.conn, form=FORM, machine=machine, production_date=day.isoformat(), shift=shift,
                             page_no=page_no, status=status)
        self.conn.execute("UPDATE sheets SET layout = ? WHERE id = ?", (layout, sheet))
        self.photos += 1
        photo = create_photo(self.conn, sheet_id=sheet, path=f"p{self.photos}.jpg", sha256=f"s{self.photos}",
                             uploaded_by=self.leads[shift])
        return sheet, photo

    def rolls(self, sheet, photo, customer, film, thickness, width, length, nets, machine=None, over=()):
        for index, net in enumerate(nets):
            position = self.conn.execute("SELECT COUNT(*) FROM rows WHERE sheet_id = ?", (sheet,)).fetchone()[0] + 1
            row = create_row(self.conn, sheet, str(position), position)
            cells = {"machine": machine if index == 0 else None, "customer": customer if index == 0 else None,
                     "film_type": film if index == 0 else None, "thickness_mic": thickness if index == 0 else None,
                     "width_mm": width if index == 0 else None, "length_mm": length if index == 0 else None, "net_kg": net}
            for field, value in cells.items():
                if value is not None:
                    upsert_cell(self.conn, row, field, str(value), source_photo_id=photo)
            if index in over:
                self.conn.execute(
                    "INSERT INTO weight_checks (row_id, sheet_id, checked_at, check_version, fingerprint, inputs, status, "
                    "shadow_status) VALUES (?, ?, '2026-12-15T00:00:00Z', 1, ?, '{}', 'over_limit', 'ok')",
                    (row, sheet, f"f{row}"))

    def day(self, day, shift_one, shift_two, waiting=False):
        for shift, plan in ((1, shift_one), (2, shift_two)):
            for page, (machine, customer, film, thickness, width, length, nets, layout) in enumerate(plan, start=1):
                sheet, photo = self.sheet(day, machine, shift, layout=layout, page_no=page)
                self.rolls(sheet, photo, customer, film, thickness, width, length, nets,
                           over=(1,) if machine == "T1" and shift == 1 and day.day == 15 else ())
        if waiting:
            sheet, photo = self.sheet(day, "T6", 2, status="needs_review", page_no=9)
            self.rolls(sheet, photo, CUSTOMERS[2], "HD GT", 52, 520, 3190, (77.2, 78.6, 78.1))
        self.conn.commit()


def build_fixture(fx):
    a, b, c, d, e = CUSTOMERS
    for day, bump in ((14, 0), (15, 1), (16, 2)):
        shift_one = [
            ("T1", a, "HD GT", 52, 520, 3190, (77.2 + bump, 78.6, 79.1, 77.9), "form_a"),
            ("T1", b, "QM", 60, 555, 2970, (88.6, 89.8 + bump), "form_a"),
            ("T2", c, "HD GT", 52, 520, 3190, (70.0, 78.6 + bump), "form_a"),
            ("T6", d, "CT1", 40, 500, 1500, (86.4, 86.6, 86.0), "form_a"),
            ("M1", e, "TX", 30, 400, 0, (20.1 + bump, 19.8), "back"),
        ]
        shift_two = [
            ("T1", a, "HD GT", 52, 520, 3190, (78.0, 77.5 + bump), "form_a"),
            ("T3", b, "QM", 60, 555, 2970, (89.1, 88.4, 90.2), "form_a"),
            ("M2", d, "CT1", 40, 500, 1500, (86.0 + bump, 85.5), "form_a"),
        ]
        fx.day(date(2026, 12, day), shift_one, shift_two, waiting=day == 15)
    zalo, photo = fx.sheet(date(2026, 12, 15), ZALO_MACHINE, 2, page_no=3)
    fx.rolls(zalo, photo, c, "HD GT", 52, 520, 3190, (66.6, 67.0), machine="T1")
    fx.rolls(zalo, photo, e, "QM", 60, 555, 2970, (50.5,), machine="X9")
    fx.rolls(zalo, photo, a, "QM", 60, 555, 2970, (44.0,))
    fx.day(date(2026, 12, 17), [("T1", b, "QM", 60, 555, 2970, (88.0,), "form_a")], [])
    fx.conn.execute("UPDATE sheets SET status = 'needs_review' WHERE production_date = '2026-12-17'")
    fx.conn.commit()


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", default="evidence/v2.1.5/renders")
    args = parser.parse_args()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        fx = Fixture(Path(tmp) / "hasc.db")
        try:
            build_fixture(fx)
            day = date(2026, 12, 15)
            build_daily_report(fx.conn, day, clean=True).save(out / "daily-ban-in.xlsx")
            build_daily_report(fx.conn, day, clean=False).save(out / "daily-tat-ca.xlsx")
            month = month_of(2026, 12)
            build_book(fx.conn, month.first, month.last, clean=True).save(out / "month-ban-in.xlsx")
            build_book(fx.conn, month.first, month.last, clean=False).save(out / "month-tat-ca.xlsx")
        finally:
            fx.conn.close()
    print(f"wrote {sorted(p.name for p in out.glob('*.xlsx'))} in {out}")


if __name__ == "__main__":
    main()
