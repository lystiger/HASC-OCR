"""The working daily report as it was before clean mode (v2.1.1, `1923b76`), frozen as data.

`SCENARIOS` fills a database through the fixtures of `tests/test_daily_report.py`; `dump` turns the worksheet into plain
data (values, number formats, bold, fill, borders, row heights, column widths, merged cells, page setup). The file
`tests/golden/daily_report_1923b76.json` was made by running `python -m tests.daily_golden` on a checkout of 1923b76, so
a test can say `clean=False` still writes the same sheet without keeping a second copy of the builder.
"""
import json
import sys

from hasc.excel import build_daily_report
from hasc.db import mark_photo_invalid, upsert_cell, get_rows_for_sheet
from tests import test_daily_report as daily


def seed_plus_website_day(t):
    t.seed()
    sheet, photo = t.sheet("T3", 2, t.an, page_no=3)
    t.roll(sheet, photo, 7, "Delta", "PE", 30, 700, 1000, machine="T 6")
    t.roll(sheet, photo, 9, "Delta", "PE", 30, 700, 1000, machine="XX")


def unreadable_and_invalid(t):
    t.seed()
    t1 = t.conn.execute("SELECT id FROM sheets WHERE machine = 'T1' AND shift = 1").fetchone()["id"]
    t1_photo = t.conn.execute("SELECT id FROM photos WHERE sheet_id = ?", (t1,)).fetchone()["id"]
    t.roll(t1, t1_photo, "8?6", "Alpha", "GT", 40, 500, 1500)
    t.roll(t1, t1_photo, None, "Alpha", "GT", 40, 500, 1500)
    upsert_cell(t.conn, get_rows_for_sheet(t.conn, t1)[-1]["id"], "net_kg", None, source_photo_id=t1_photo, flag="unreadable")
    t.roll(t1, t1_photo, 999, "Alpha", "GT", 40, 500, 1500, invalid=True)
    bad, bad_photo = t.sheet("M2", 1, t.an)
    t.roll(bad, bad_photo, 500, "Delta", "GT", 20, 300)
    mark_photo_invalid(t.conn, bad_photo, t.an)


def machines_written(t):
    sheet, photo = t.sheet("T1", 1, t.an, status="in_review")
    t.roll(sheet, photo, 10, "Alpha", "GT", 40, 500, 1500, machine="T6")
    t.roll(sheet, photo, 20, None, None, None, None, None)
    t.roll(sheet, photo, 30, "Beta", "PE", 30, 600, 1200, machine="T1")
    t.roll(sheet, photo, 5, "Beta", "PE", 30, 600, 1200, machine="X9")


def zalo_sheets(t):
    t.seed()
    zalo, photo = t.sheet("", 1, None)
    t.roll(zalo, photo, 100, "Alpha", "GT", 40, 500, 1500, machine="T1")
    t.roll(zalo, photo, 70, "Beta", "PE", 30, 600, 1200, machine="T6")
    t.roll(zalo, photo, 5, "Gamma", "PE", 30, 600, 1200)
    late, late_photo = t.sheet("", 2, None, status="needs_review", page_no=2)
    t.roll(late, late_photo, 12, "Alpha", "GT", 40, 500, 1500, machine="T1")


def empty_day(t):
    pass


SCENARIOS = {
    "seed": lambda t: t.seed(),
    "seed_plus_website_day": seed_plus_website_day,
    "unreadable_and_invalid": unreadable_and_invalid,
    "machines_written": machines_written,
    "zalo_sheets": zalo_sheets,
    "empty_day": empty_day,
}


def dump(ws) -> dict:
    cells = []
    for row in ws.iter_rows():
        for c in row:
            fill = c.fill.start_color.rgb if c.fill.fill_type else None
            border = [getattr(c.border, side).style for side in ("left", "right", "top", "bottom")]
            if c.value is not None or fill or any(border):
                cells.append([c.coordinate, c.value, c.number_format, bool(c.font.bold), fill, border,
                              c.alignment.horizontal, c.alignment.wrap_text])
    return {
        "title": ws.title,
        "cells": cells,
        "row_heights": {str(k): v.height for k, v in sorted(ws.row_dimensions.items()) if v.height},
        "column_widths": {k: v.width for k, v in sorted(ws.column_dimensions.items())},
        "merged": sorted(str(r) for r in ws.merged_cells.ranges),
        "page": [ws.page_setup.orientation, ws.page_setup.paperSize, ws.page_setup.fitToWidth, ws.page_setup.fitToHeight,
                 ws.sheet_properties.pageSetUpPr.fitToPage, ws.print_options.horizontalCentered, ws.sheet_view.showGridLines,
                 [ws.page_margins.left, ws.page_margins.right, ws.page_margins.top, ws.page_margins.bottom]],
    }


class Fixture(daily.DailyReport):
    def runTest(self):
        pass


def dump_scenario(name: str, **options) -> dict:
    test = Fixture()
    test.setUp()
    try:
        SCENARIOS[name](test)
        return dump(build_daily_report(test.conn, daily.DAY, **options).active)
    finally:
        test.doCleanups()


if __name__ == "__main__":
    json.dump({name: dump_scenario(name) for name in SCENARIOS}, sys.stdout, ensure_ascii=False, indent=1, sort_keys=True)
