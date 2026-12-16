"""Clean daily report and the book builder (spec v2.1.2, decision 010): acceptance 1-5 and 7."""
from datetime import date, timedelta
import io
import json
from pathlib import Path
import tempfile
import unittest

from openpyxl import load_workbook
from openpyxl.utils.cell import coordinate_from_string
from pypdf import PdfReader

from hasc.excel import build_daily_report, daily_report_filename
from hasc.db import create_photo, create_sheet
from hasc.excel.book import EmptyPeriod, build_book, month_of, unconfirmed_count, week_of
from hasc.excel.daily_report import NO_ROLLS, OVER_LIMIT_NOTE, PENDING_NOTE, UNCONFIRMED_WARNING
from tests import daily_golden
from tests import test_daily_report as daily
from tests.book_kit import FORM, Days, alpha, lines_of

WARNING = UNCONFIRMED_WARNING.format
GOLDEN = Path(__file__).parent / "golden" / "daily_report_1923b76.json"
REPO = Path(__file__).resolve().parents[1]


class A1FrozenOutput(unittest.TestCase):
    @staticmethod
    def frozen_lines(sheet):
        """(shift, machine, customer, film, code, kg, rolls, note) of every line in the frozen 1923b76 dump, and its three
        bottom totals (film kg, rolls, bag kg)."""
        cells = {tuple(coordinate_from_string(c[0])[::-1]): c[1] for c in sheet["cells"]}
        rows = sorted({row for row, _ in cells})
        shift, lines, totals = None, [], {}
        for row in rows:
            first = cells.get((row, "A"))
            if str(first).startswith("Ca sản xuất: "):
                shift = int(first[-1])
            elif str(first).startswith("TỔNG"):
                totals[first] = cells.get((row, "E")) if "SỐ CUỘN" not in first else cells.get((row, "G"))
            elif shift and cells.get((row, "E")) is not None and cells.get((row, "A")) != "Máy":
                lines.append((shift, first, cells.get((row, "B")), cells.get((row, "C")), cells.get((row, "D")),
                              cells[(row, "E")], cells.get((row, "G")), cells.get((row, "I"))))
        return lines, totals

    @staticmethod
    def now_lines(ws):
        lines, shift = [], None
        for row in range(1, ws.max_row + 1):
            first = ws.cell(row, 1).value
            if str(first).startswith("Ca sản xuất: "):
                shift = int(first[-1])
            elif shift and first not in ("Máy", "Tổng cộng", NO_ROLLS) and ws.cell(row, 5).value is not None:
                lines.append((shift, first, *(None if ws.cell(row, c).value in ("—", "") else ws.cell(row, c).value
                                              for c in (2, 3, 4, 5, 7, 9))))
        return lines

    def test_a1_clean_false_still_counts_every_line_and_total_of_1923b76_for_every_fixture_day(self):
        # v2.1.5 changes the look of the working daily on purpose, never what is counted: every line (machine,
        # customer, film, code, kg, rolls, note) and the three old bottom totals of the frozen dump are still there.
        frozen = json.loads(GOLDEN.read_text(encoding="utf-8"))
        self.assertEqual(set(frozen), set(daily_golden.SCENARIOS))
        for name in daily_golden.SCENARIOS:
            with self.subTest(name):
                old_lines, old_totals = self.frozen_lines(frozen[name])
                test = daily_golden.Fixture()
                test.setUp()
                try:
                    daily_golden.SCENARIOS[name](test)
                    ws = build_daily_report(test.conn, daily.DAY, clean=False).active
                finally:
                    test.doCleanups()
                self.assertEqual(self.now_lines(ws), [tuple(None if v == "" else v for v in line) for line in old_lines])
                cards = {ws.cell(5, c).value: ws.cell(6, c).value for c in range(1, ws.max_column + 1) if ws.cell(5, c).value}
                self.assertEqual(cards["Cuộn màng (kg)"], old_totals["TỔNG KHỐI CUỘN MÀNG (KG)"])
                self.assertEqual(cards["Số cuộn"], old_totals["TỔNG SỐ CUỘN"])
                self.assertEqual(cards.get("Túi (kg)", 0), old_totals["TỔNG SẢN LƯỢNG TÚI (KG)"])

    def test_a1_the_frozen_days_do_carry_the_notes_clean_mode_removes(self):
        notes = {c[1] for name, sheet in json.loads(GOLDEN.read_text(encoding="utf-8")).items() for c in sheet["cells"]}
        self.assertIn(PENDING_NOTE, notes)

    def test_a1_the_filename_gains_sach_only_when_clean(self):
        day = date(2026, 12, 1)
        self.assertEqual(daily_report_filename(day), "HASC_BaoCaoNgay_2026-12-01.xlsx")
        self.assertEqual(daily_report_filename(day, clean=True), "HASC_BaoCaoNgay_2026-12-01-ban-in.xlsx")


class A2CleanDaily(unittest.TestCase):
    def setUp(self):
        daily.DailyReport.setUp(self)

    sheet = daily.DailyReport.sheet
    roll = daily.DailyReport.roll
    block = daily.DailyReport.block
    cards = daily.DailyReport.cards

    def build(self, clean=True):
        path = self.root / "report.xlsx"
        build_daily_report(self.conn, daily.DAY, clean=clean).save(path)
        return load_workbook(path)["Báo cáo"]

    def seed_two_reviewed_one_not(self):
        first, photo = self.sheet("T1", 1, self.an)
        self.roll(first, photo, 86.4, "Alpha", "GT", 40, 500, 1500)
        self.roll(first, photo, 86.6, "Alpha", "GT", 40, 500, 1500)
        second, photo2 = self.sheet("T6", 2, self.binh)
        self.roll(second, photo2, 100, "Alpha", "GT", 40, 500, 1500)
        self.roll(second, photo2, 25, "Beta", "PE", 30, 600, 1200)
        waiting, photo3 = self.sheet("T1", 1, self.binh, status="needs_review", page_no=2)
        self.roll(waiting, photo3, 999, "Alpha", "GT", 40, 500, 1500)
        self.roll(waiting, photo3, 50, "Gamma", "TX", 30, 400, 1000)

    def test_a2_only_the_two_reviewed_sheets_are_counted_and_totals_match_a_hand_sum(self):
        self.seed_two_reviewed_one_not()
        ws = self.build()
        # Form A kg: 86.4 + 86.6 + 100 + 25 = 298; rolls 4. The needs_review sheet adds 999 and 50 in the working report.
        cards = self.cards(ws)
        self.assertAlmostEqual(cards["Cuộn màng (kg)"], 298)
        self.assertEqual(cards["Số cuộn"], 4)
        self.assertNotIn("Túi (kg)", cards, "no bag kg: the card is not shown")
        self.assertEqual(sorted(row[1] for row in lines_of(ws) if row[1] in ("Alpha", "Beta", "Gamma")), ["Alpha", "Alpha", "Beta"])
        self.assertEqual(self.block(ws, 1)[2][4], 173)
        working = self.build(clean=False)
        self.assertAlmostEqual(self.cards(working)["Cuộn màng (kg)"], 1347)

    def test_a2_no_line_says_chua_xac_nhan_in_clean_mode_and_the_working_report_still_does(self):
        self.seed_two_reviewed_one_not()
        self.assertNotIn(PENDING_NOTE, [cell for row in lines_of(self.build()) for cell in row])
        self.assertIn(PENDING_NOTE, [cell for row in lines_of(self.build(clean=False)) for cell in row])

    def test_a2_shift_leaders_come_from_the_reviewed_sheets_only(self):
        self.seed_two_reviewed_one_not()
        ws = self.build()
        self.assertEqual(self.block(ws, 1)[0][3], "Trưởng ca: an")
        self.assertEqual(self.block(self.build(clean=False), 1)[0][3], "Trưởng ca: an, binh")

    def test_a2_the_unreadable_weight_and_unclear_machine_notes_stay(self):
        sheet, photo = self.sheet("T1", 1, self.an)
        self.roll(sheet, photo, 86.4, "Alpha", "GT", 40, 500, 1500)
        self.roll(sheet, photo, "8?6", "Alpha", "GT", 40, 500, 1500, machine="X9")
        note = alpha(self.build())[8]
        self.assertIn("Có khối lượng chưa đọc được, chưa cộng", note)
        self.assertIn("Máy ghi không rõ: X9", note)
        self.assertNotIn(PENDING_NOTE, note)

    def test_a2_a_day_with_no_reviewed_sheet_prints_every_section_and_zero_totals(self):
        sheet, photo = self.sheet("T1", 1, self.an, status="in_review")
        self.roll(sheet, photo, 40, "Alpha", "GT", 40, 500, 1500)
        ws = self.build()
        self.assertEqual((self.cards(ws)["Cuộn màng (kg)"], self.cards(ws)["Số cuộn"]), (0, 0))
        self.assertEqual(self.block(ws, 1)[2][0], "T1", "bản in still lists every machine")


class A3OverLimitNote(Days, unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.open_database(Path(tmp.name) / "hasc.db")
        self.day = date(2026, 12, 1)

    def clean_alpha(self):
        return alpha(build_daily_report(self.conn, self.day, clean=True).active)

    def test_a3_two_rows_whose_current_check_is_over_limit_say_2_cuon_lech_can(self):
        sheet, photo = self.sheet(self.day)
        older_ok = self.roll(sheet, photo, 86)
        self.roll(sheet, photo, 86)
        third = self.roll(sheet, photo, 86)
        self.check(older_ok, "ok")
        self.check(older_ok, "over_limit")
        self.check(third, "over_limit")
        self.check(self.conn.execute("SELECT id FROM rows WHERE position = 2").fetchone()[0], "ok")
        self.assertEqual(self.clean_alpha()[8], OVER_LIMIT_NOTE.format(2))
        self.assertEqual(OVER_LIMIT_NOTE.format(2), "2 cuộn lệch cân")

    def test_a3_a_row_checked_over_limit_and_then_ok_is_not_counted(self):
        sheet, photo = self.sheet(self.day)
        row = self.roll(sheet, photo, 86)
        self.check(row, "over_limit")
        self.check(row, "ok")
        self.assertIsNone(self.clean_alpha()[8])

    def test_a3_a_row_checked_ok_and_then_over_limit_is_counted_once(self):
        sheet, photo = self.sheet(self.day)
        row = self.roll(sheet, photo, 86)
        self.check(row, "ok")
        self.check(row, "over_limit")
        self.assertEqual(self.clean_alpha()[8], "1 cuộn lệch cân")

    def test_a3_the_other_check_statuses_say_nothing(self):
        sheet, photo = self.sheet(self.day)
        for status in ("no_rule", "incomplete"):
            self.check(self.roll(sheet, photo, 86), status)
        self.assertIsNone(self.clean_alpha()[8])

    def test_a3_the_note_joins_the_others_with_a_semicolon_and_counts_per_line(self):
        sheet, photo = self.sheet(self.day)
        self.check(self.roll(sheet, photo, 86), "over_limit")
        self.roll(sheet, photo, "8?6")
        self.check(self.roll(sheet, photo, 50, customer="Beta"), "over_limit")
        self.assertEqual(self.clean_alpha()[8], "Có khối lượng chưa đọc được, chưa cộng; 1 cuộn lệch cân")
        beta = next(row for row in lines_of(build_daily_report(self.conn, self.day, clean=True).active) if row[1] == "Beta")
        self.assertEqual(beta[8], "1 cuộn lệch cân")

    def test_a3_the_working_report_never_shows_the_weight_note(self):
        sheet, photo = self.sheet(self.day)
        self.check(self.roll(sheet, photo, 86), "over_limit")
        self.assertIsNone(alpha(build_daily_report(self.conn, self.day).active)[8])

    def test_a3_an_invalid_row_is_not_counted(self):
        sheet, photo = self.sheet(self.day)
        self.roll(sheet, photo, 86)
        bad = self.roll(sheet, photo, 86)
        self.conn.execute("UPDATE rows SET invalid = 1 WHERE id = ?", (bad,))
        self.check(bad, "over_limit")
        self.assertIsNone(self.clean_alpha()[8])


class A4A5Book(Days, unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.open_database(Path(tmp.name) / "hasc.db")

    def book(self, first, last):
        buf = io.BytesIO()
        build_book(self.conn, first, last).save(buf)
        return load_workbook(io.BytesIO(buf.getvalue()))

    def warning_of(self, ws):
        return ws["A4"].value

    def test_a4_three_reviewed_days_and_one_unconfirmed_day_give_three_sheets_in_date_order(self):
        for day in (date(2026, 12, 17), date(2026, 12, 3), date(2026, 12, 9)):
            self.reviewed_day(day)
        for page in (1, 2):  # the 4th day has only unconfirmed sheets: two of them
            sheet, photo = self.sheet(date(2026, 12, 12), status="needs_review", page_no=page)
            self.roll(sheet, photo, 70)
        wb = self.book(date(2026, 12, 1), date(2026, 12, 31))
        self.assertEqual(wb.sheetnames, ["Tổng hợp", "03-12", "09-12", "17-12"])
        for ws in wb:
            self.assertEqual(self.warning_of(ws), "2 biểu mẫu chưa xác nhận trên hệ thống, hãy xác nhận trước khi in\n"
                                                  "Ngày chưa có báo cáo đã xác nhận: 12/12")
        self.assertEqual(wb["09-12"]["A2"].value, "BÁO CÁO SẢN XUẤT NGÀY 09/12/2026")
        self.assertEqual(wb["03-12"]["A2"].value, "BÁO CÁO SẢN XUẤT NGÀY 03/12/2026")
        self.assertEqual(wb["Tổng hợp"]["A4"].value, wb["03-12"]["A4"].value, "the summary carries the same warning")

    def test_a4_d10_days_with_sheets_but_none_confirmed_are_listed_in_date_order(self):
        self.reviewed_day(date(2026, 12, 3))
        self.sheet(date(2026, 12, 20), status="needs_review")
        create_sheet(self.conn, form=FORM, machine="T1", production_date="2026-12-05", shift=1, page_no=1,
                     status="received")  # no photo yet: still waiting (F04)
        self.sheet(date(2026, 12, 10), status="failed")
        self.sheet(date(2026, 12, 10), status="needs_review", page_no=2)  # two on one day: listed once
        ws = self.book(date(2026, 12, 1), date(2026, 12, 31))["03-12"]
        self.assertEqual(ws["A4"].value, WARNING(4) + "\nNgày chưa có báo cáo đã xác nhận: 05/12, 10/12, 20/12")

    def test_a4_d10_no_production_days_and_partly_confirmed_days_are_not_listed(self):
        self.reviewed_day(date(2026, 12, 3))
        self.sheet(date(2026, 12, 3), status="needs_review", page_no=2)  # the 3rd has a page: not skipped
        self.sheet(date(2026, 12, 7), status="needs_review", invalid_photo=True)  # invalid only: not waiting
        ws = self.book(date(2026, 12, 1), date(2026, 12, 31))["03-12"]
        self.assertEqual(ws["A4"].value, WARNING(1))

    def test_a4_the_count_covers_the_whole_period_not_one_day(self):
        self.reviewed_day(date(2026, 12, 3))
        sheet, photo = self.sheet(date(2026, 12, 3), status="in_review", page_no=2)
        self.roll(sheet, photo, 5)
        sheet, photo = self.sheet(date(2026, 12, 20), status="failed")
        self.roll(sheet, photo, 5)
        sheet, photo = self.sheet(date(2026, 12, 21), status="received")
        wb = self.book(date(2026, 12, 1), date(2026, 12, 31))
        self.assertEqual(self.warning_of(wb["03-12"]), WARNING(3) + "\nNgày chưa có báo cáo đã xác nhận: 20/12, 21/12")

    def test_a4_an_unconfirmed_sheet_with_only_invalid_photos_is_not_counted(self):
        self.reviewed_day(date(2026, 12, 3))
        sheet, photo = self.sheet(date(2026, 12, 4), status="needs_review", invalid_photo=True)
        self.roll(sheet, photo, 5)
        self.assertIsNone(self.warning_of(self.book(date(2026, 12, 1), date(2026, 12, 31))["03-12"]))

    def test_a4_f04_a_sheet_with_no_photo_counts_as_unconfirmed(self):
        self.reviewed_day(date(2026, 12, 3))
        create_sheet(self.conn, form=FORM, machine="T1", production_date="2026-12-04", shift=1, page_no=1, status="received")
        self.sheet(date(2026, 12, 5), status="needs_review", invalid_photo=True)
        self.sheet(date(2026, 12, 6), status="needs_review")
        wb = self.book(date(2026, 12, 1), date(2026, 12, 31))
        self.assertEqual(self.warning_of(wb["03-12"]), WARNING(2) + "\nNgày chưa có báo cáo đã xác nhận: 04/12, 06/12")

    def test_a4_f04_a_sheet_with_one_valid_and_one_invalid_photo_counts_once(self):
        self.reviewed_day(date(2026, 12, 3))
        sheet, photo = self.sheet(date(2026, 12, 4), status="needs_review", invalid_photo=True)
        create_photo(self.conn, sheet_id=sheet, path="extra.jpg", sha256="extra", uploaded_by=self.an)
        self.assertEqual(unconfirmed_count(self.conn, date(2026, 12, 1), date(2026, 12, 31)), 1)

    def test_a4_a_period_with_nothing_unconfirmed_has_no_warning_line(self):
        self.reviewed_day(date(2026, 12, 3))
        ws = self.book(date(2026, 12, 1), date(2026, 12, 31))["03-12"]
        self.assertIsNone(ws["A4"].value)
        self.assertEqual([ws.cell(4, c).value for c in range(1, 11)], [None] * 10)

    def test_a4_sheets_of_other_periods_are_not_counted_or_printed(self):
        self.reviewed_day(date(2026, 12, 3))
        self.reviewed_day(date(2026, 11, 30))
        sheet, photo = self.sheet(date(2027, 1, 1), status="needs_review")
        wb = self.book(date(2026, 12, 1), date(2026, 12, 31))
        self.assertEqual(wb.sheetnames, ["Tổng hợp", "03-12"])
        self.assertIsNone(self.warning_of(wb["03-12"]))

    def test_a4_each_sheet_is_the_clean_daily_of_its_day(self):
        sheet, photo = self.sheet(date(2026, 12, 3))
        row = self.roll(sheet, photo, 86)
        self.check(row, "over_limit")
        waiting, photo2 = self.sheet(date(2026, 12, 3), status="needs_review", page_no=2)
        self.roll(waiting, photo2, 900)
        ws = self.book(date(2026, 12, 3), date(2026, 12, 3))["03-12"]
        line = alpha(ws)
        self.assertEqual((line[4], line[6], line[8]), (86, 1, "1 cuộn lệch cân"))
        self.assertNotIn(PENDING_NOTE, [cell for r in lines_of(ws) for cell in r])

    def test_a4_a_period_with_no_reviewed_day_raises_instead_of_making_a_file(self):
        sheet, photo = self.sheet(date(2026, 12, 3), status="needs_review")
        with self.assertRaises(EmptyPeriod):
            build_book(self.conn, date(2026, 12, 1), date(2026, 12, 31))

    def test_a5_wednesday_16_december_2026_gives_monday_14_to_sunday_20(self):
        week = week_of(date(2026, 12, 16))
        self.assertEqual((week.first, week.last), (date(2026, 12, 14), date(2026, 12, 20)))
        self.assertEqual(week.first.weekday(), 0)
        self.assertEqual(week.last.weekday(), 6)

    def test_a5_every_day_of_a_week_maps_to_the_same_week(self):
        monday = date(2026, 12, 14)
        for offset in range(7):
            self.assertEqual(week_of(monday + timedelta(days=offset)), week_of(monday))
        self.assertEqual(week_of(date(2026, 12, 21)).first, date(2026, 12, 21))
        self.assertEqual(week_of(date(2026, 12, 13)).first, date(2026, 12, 7))
        self.assertEqual(week_of(date(2026, 12, 31)).last, date(2027, 1, 3))  # a week may cross the new year

    def test_a5_the_week_book_holds_both_ends_and_nothing_beside_them(self):
        for day in (13, 14, 16, 20, 21):
            self.reviewed_day(date(2026, 12, day))
        week = week_of(date(2026, 12, 16))
        wb = self.book(week.first, week.last)
        self.assertEqual(wb.sheetnames, ["Tổng hợp", "14-12", "16-12", "20-12"])

    def test_a5_a_week_across_the_new_year_names_its_sheets_by_day_and_month(self):
        for day in (date(2026, 12, 31), date(2027, 1, 3)):
            self.reviewed_day(day)
        week = week_of(date(2027, 1, 1))
        self.assertEqual(self.book(week.first, week.last).sheetnames, ["Tổng hợp", "31-12", "03-01"])

    def test_a5_a_month_runs_from_day_1_to_the_last_day_and_february_knows_leap_years(self):
        for year, month, last in ((2028, 2, 29), (2027, 2, 28), (2100, 2, 28), (2000, 2, 29), (2026, 12, 31), (2026, 11, 30)):
            period = month_of(year, month)
            self.assertEqual((period.first, period.last), (date(year, month, 1), date(year, month, last)))

    def test_a5_the_month_book_holds_day_1_and_the_last_day_of_a_leap_february(self):
        for day in (date(2028, 1, 31), date(2028, 2, 1), date(2028, 2, 29), date(2028, 3, 1)):
            self.reviewed_day(day)
        period = month_of(2028, 2)
        self.assertEqual(self.book(period.first, period.last).sheetnames, ["Tổng hợp", "01-02", "29-02"])

    def test_a5_the_file_names(self):
        self.assertEqual(week_of(date(2026, 12, 16)).filename, "bao-cao-tuan-2026-12-14-ban-in.xlsx")
        self.assertEqual(month_of(2026, 12).filename, "bao-cao-thang-2026-12-ban-in.xlsx")


class A7PrintFit(Days, unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.open_database(Path(tmp.name) / "hasc.db")

    def test_a7_every_worksheet_is_fitted_to_one_a4_page_wide_and_tall(self):
        for day in (3, 4, 5):
            self.reviewed_day(date(2026, 12, day))
        wb = build_book(self.conn, date(2026, 12, 1), date(2026, 12, 31))
        for ws in wb:
            with self.subTest(ws.title):
                self.assertEqual(int(ws.page_setup.paperSize), 9)  # 9 is A4
                self.assertEqual((ws.page_setup.fitToWidth, ws.page_setup.fitToHeight), (1, 1))
                self.assertTrue(ws.sheet_properties.pageSetUpPr.fitToPage)
                self.assertIn(ws.page_setup.orientation, ("portrait", "landscape"))

    def test_a7_a_normal_day_prints_landscape_and_a_very_long_day_turns_to_portrait(self):
        sheet, photo = self.sheet(date(2026, 12, 3))
        for customer in range(8):
            self.roll(sheet, photo, 10, customer=f"Khách {customer}")
        long_sheet, long_photo = self.sheet(date(2026, 12, 4))
        for customer in range(70):
            self.roll(long_sheet, long_photo, 10, customer=f"Khách {customer:02d}")
        wb = build_book(self.conn, date(2026, 12, 1), date(2026, 12, 31))
        self.assertEqual(wb["03-12"].page_setup.orientation, "landscape")
        self.assertEqual(wb["04-12"].page_setup.orientation, "portrait")
        for ws in wb:
            self.assertEqual((ws.page_setup.fitToWidth, ws.page_setup.fitToHeight), (1, 1))

    def test_a7_the_working_daily_fits_one_page_wide_and_tall_like_every_book_day(self):
        # v2.1.5 (R1.7): the daily download is one A4 page, as the book's days were since v2.1.2.
        for clean in (False, True):
            ws = build_daily_report(self.conn, date(2026, 12, 1), clean=clean).active
            self.assertEqual((ws.page_setup.fitToWidth, ws.page_setup.fitToHeight), (1, 1))
            self.assertTrue(ws.sheet_properties.pageSetUpPr.fitToPage)

    def test_a7_the_committed_print_proofs_are_one_a4_page_each(self):
        for name in ("book-day-libreoffice.pdf", "book-day.pdf"):
            with self.subTest(name):
                pdf = REPO / "evidence" / "v2.1.2" / name
                self.assertTrue(pdf.exists(), "run scripts/book_print_proof.py")
                pages = PdfReader(str(pdf)).pages
                self.assertEqual(len(pages), 1)
                sizes = sorted((round(float(pages[0].mediabox.width) / 72 * 25.4), round(float(pages[0].mediabox.height) / 72 * 25.4)))
                self.assertEqual(sizes, [210, 297])
                self.assertGreater(float(pages[0].mediabox.width), float(pages[0].mediabox.height), "landscape")


if __name__ == "__main__":
    unittest.main()
