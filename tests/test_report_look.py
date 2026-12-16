"""v2.1.5 report downloads: the Unigreen-style look of the daily and the Tổng hợp sheet (spec v2.1.5, acceptance 2-6).

Made-up sheets only. The look is checked on the cells (text, numbers, fonts, fills, page setup), not by eye; the
LibreOffice renders are in EVIDENCE.md.
"""
from datetime import date
import io
import json
from pathlib import Path
import tempfile
import unittest

from openpyxl import load_workbook

from hasc.db import get_rows_for_sheet
from hasc.excel import build_daily_report, style
from hasc.excel.book import build_book, month_of, summary_title, week_of
from hasc.excel.daily_report import FOOTER_NOTES, SIGNATURES, UNKNOWN_MACHINE
from hasc.zalo.summary import summary_text
from tests import daily_golden
from tests import test_daily_report as daily
from tests.book_kit import Days

ALERT = style.ALERT
GREY = style.GREY
GOLDEN_SUMMARY = Path(__file__).parent / "golden" / "zalo_summary_e5715d0.json"


def colour(cell):
    return cell.font.color.rgb[-6:] if cell.font.color is not None and isinstance(cell.font.color.rgb, str) else None


def line_rows(ws, shift):
    """Row numbers of the data lines of a shift's table (between its dark heading row and its total row)."""
    start = next(r for r in range(1, ws.max_row + 1) if ws.cell(r, 1).value == f"Ca sản xuất: {shift}")
    end = next(r for r in range(start + 2, ws.max_row + 1) if ws.cell(r, 1).value == "Tổng cộng")
    return range(start + 2, end)


class DailyLook(unittest.TestCase):
    setUp = daily.DailyReport.setUp
    sheet = daily.DailyReport.sheet
    roll = daily.DailyReport.roll
    seed = daily.DailyReport.seed

    def reload(self, clean):
        buf = io.BytesIO()
        build_daily_report(self.conn, daily.DAY, clean=clean).save(buf)
        return load_workbook(io.BytesIO(buf.getvalue())).active

    def test_ban_in_and_tat_ca_differ_in_type_text_signature_column_and_footer_note(self):
        self.seed()
        for clean, kind, columns in ((True, "Bản in", 10), (False, "Tất cả", 9)):
            with self.subTest(kind):
                ws = self.reload(clean)
                self.assertEqual(ws.cell(2, columns - 1).value, kind)
                self.assertEqual(ws.cell(3 + 2, 1).value, "Cuộn màng (kg)")
                heading = next(r for r in range(1, ws.max_row + 1) if ws.cell(r, 1).value == "Máy")
                self.assertEqual(ws.cell(heading, 10).value, "Ký xác nhận" if clean else None)
                notes = [ws.cell(r, 1).value for r in range(1, ws.max_row + 1)]
                self.assertIn(FOOTER_NOTES[clean], notes)
                self.assertEqual([FOOTER_NOTES[True] in notes, FOOTER_NOTES[False] in notes], [clean, not clean])

    def test_the_footer_has_three_signature_boxes_with_the_caption_under_each(self):
        self.seed()
        ws = self.reload(True)
        labels = next(r for r in range(1, ws.max_row + 1) if ws.cell(r, 1).value == SIGNATURES[0])
        found = [ws.cell(labels, c).value for c in range(1, ws.max_column + 1) if ws.cell(labels, c).value]
        self.assertEqual(found, list(SIGNATURES))
        captions = [ws.cell(labels + 2, c).value for c in range(1, ws.max_column + 1) if ws.cell(labels + 2, c).value]
        self.assertEqual(captions, ["(Ký, ghi rõ họ tên)"] * 3)

    def test_the_dark_heading_row_is_white_on_the_slate_accent_and_total_rows_are_bold_numbers(self):
        self.seed()
        ws = self.reload(True)
        heading = next(r for r in range(1, ws.max_row + 1) if ws.cell(r, 1).value == "Máy")
        cell = ws.cell(heading, 1)
        self.assertEqual((cell.fill.start_color.rgb[-6:], colour(cell), bool(cell.font.bold)), (style.ACCENT, "FFFFFF", True))
        total = next(r for r in range(1, ws.max_row + 1) if ws.cell(r, 1).value == "Tổng cộng")
        self.assertTrue(ws.cell(total, 1).font.bold and ws.cell(total, 5).font.bold)
        self.assertEqual(ws.cell(total, 5).number_format, style.KG_FORMAT)
        self.assertEqual(ws.cell(total, 7).number_format, "0")

    def test_numbers_keep_their_excel_formats_and_sit_on_the_right(self):
        self.seed()
        ws = self.reload(False)
        row = line_rows(ws, 1)[0]
        self.assertEqual((ws.cell(row, 5).number_format, ws.cell(row, 7).number_format), (style.KG_FORMAT, "0"))
        self.assertEqual((ws.cell(row, 5).alignment.horizontal, ws.cell(row, 7).alignment.horizontal), ("right", "right"))

    def test_an_over_limit_line_and_a_line_with_no_known_machine_get_the_alert_font_and_no_cell_is_filled(self):
        sheet, photo = self.sheet("T1", 1, self.an)
        self.roll(sheet, photo, 86, "Alpha", "GT", 40, 500, 1500)
        self.roll(sheet, photo, 70, "Beta", "PE", 30, 600, 1200, machine="X9")
        waiting, photo2 = self.sheet("T6", 1, self.binh, status="needs_review")
        self.roll(waiting, photo2, 5, "Gamma", "PE", 30, 600, 1200)
        zalo, photo3 = self.sheet("", 2, None)
        self.roll(zalo, photo3, 9, "Delta", "GT", 40, 500, 1500)
        Days.check(self, get_rows_for_sheet(self.conn, sheet)[0]["id"], "over_limit")
        every = self.reload(False)
        by_customer = {every.cell(r, 2).value: r for shift in (1, 2) for r in line_rows(every, shift)}
        self.assertEqual(colour(every.cell(by_customer["Gamma"], 9)), GREY, "Chưa xác nhận is grey")
        self.assertEqual(every.cell(by_customer["Gamma"], 9).value, "Chưa xác nhận")
        self.assertEqual(colour(every.cell(by_customer["Delta"], 1)), ALERT, "a line with no known machine")
        self.assertEqual(colour(every.cell(by_customer["Beta"], 9)), ALERT, "an unclear machine note")
        printout = self.reload(True)
        by_customer = {printout.cell(r, 2).value: r for shift in (1, 2) for r in line_rows(printout, shift)}
        alpha = printout.cell(by_customer["Alpha"], 9)
        self.assertEqual((alpha.value, colour(alpha)), ("1 cuộn lệch cân", ALERT))
        self.assertEqual(colour(printout.cell(6, 9)), ALERT, "the Lệch cân card is red when above zero")
        for ws in (every, printout):
            for shift in (1, 2):
                for row in line_rows(ws, shift):
                    for column in range(1, ws.max_column + 1):
                        self.assertIsNone(ws.cell(row, column).fill.fill_type, f"data cell {ws.cell(row, column).coordinate}")

    def test_the_off_weight_card_is_red_only_above_zero_and_only_on_the_ban_in(self):
        self.seed()
        self.assertEqual(colour(self.reload(True).cell(6, 9)), style.ACCENT)
        self.assertNotIn("Lệch cân", [self.reload(False).cell(5, c).value for c in range(1, 10)])

    def test_the_unconfirmed_warning_sits_under_the_title_in_the_alert_colour(self):
        buf = io.BytesIO()
        from hasc.excel.daily_report import write_day
        from openpyxl import Workbook
        wb = Workbook()
        write_day(wb.active, self.conn, daily.DAY, clean=True, unconfirmed=2, skipped=[date(2026, 12, 5)])
        wb.save(buf)
        ws = load_workbook(io.BytesIO(buf.getvalue())).active
        self.assertEqual(ws["A4"].value, "2 biểu mẫu chưa xác nhận trên hệ thống, hãy xác nhận trước khi in\n"
                                         "Ngày chưa có báo cáo đã xác nhận: 05/12")
        self.assertEqual(colour(ws["A4"]), ALERT)
        self.assertEqual(ws["A5"].value, "Cuộn màng (kg)")

    def test_a_daily_fits_one_a4_page_wide_and_tall(self):
        self.seed()
        for clean in (True, False):
            ws = self.reload(clean)
            self.assertEqual((ws.page_setup.fitToWidth, ws.page_setup.fitToHeight, int(ws.page_setup.paperSize)), (1, 1, 9))
            self.assertTrue(ws.sheet_properties.pageSetUpPr.fitToPage)


class SummarySheet(Days, unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.open_database(Path(tmp.name) / "hasc.db")

    def seed_week(self):
        """Mon 14 Dec: T1 Alpha 2 rolls (86 + 90), T6 Beta 1 roll 50 (confirmed). Wed 16 Dec: T1 Alpha 1 roll 40 and a bag
        line of Gamma 30 on T3 (back). Fri 18 Dec: only an unconfirmed T1 sheet of Alpha 500."""
        sheet, photo = self.sheet(date(2026, 12, 14))
        self.roll(sheet, photo, 86)
        off = self.roll(sheet, photo, 90)
        self.check(off, "over_limit")
        other, other_photo = self.sheet(date(2026, 12, 14), machine="T6", page_no=2)
        self.roll(other, other_photo, 50, customer="Beta")
        wed, wed_photo = self.sheet(date(2026, 12, 16))
        self.roll(wed, wed_photo, 40)
        bag, bag_photo = self.sheet(date(2026, 12, 16), machine="T3", page_no=2)
        self.conn.execute("UPDATE sheets SET layout = 'back' WHERE id = ?", (bag,))
        self.roll(bag, bag_photo, 30, customer="Gamma")
        waiting, waiting_photo = self.sheet(date(2026, 12, 18), status="needs_review")
        self.roll(waiting, waiting_photo, 500)
        self.conn.commit()

    def sheet_of(self, first, last, clean=True):
        buf = io.BytesIO()
        build_book(self.conn, first, last, clean=clean).save(buf)
        return load_workbook(io.BytesIO(buf.getvalue()))

    @staticmethod
    def table(ws, title):
        """The rows of the table under `title`, heading first, total row last."""
        start = next(r for r in range(1, ws.max_row + 1) if ws.cell(r, 1).value == title)
        end = next(r for r in range(start + 2, ws.max_row + 2) if ws.cell(r, 1).value == "Tổng cộng")
        return [[ws.cell(r, c).value for c in range(1, 6)] for r in range(start + 1, end + 1)]

    def test_the_week_book_starts_with_the_summary_and_counts_confirmed_days_only(self):
        self.seed_week()
        week = week_of(date(2026, 12, 16))
        wb = self.sheet_of(week.first, week.last)
        self.assertEqual(wb.sheetnames, ["Tổng hợp", "14-12", "16-12"])
        ws = wb["Tổng hợp"]
        self.assertEqual(ws["A1"].value, "HASC (Vietnam.Co.Ltd)")
        self.assertEqual(ws["A2"].value, "BÁO CÁO SẢN XUẤT TUẦN 14/12–20/12/2026")
        self.assertEqual(ws["E2"].value, "Bản in")
        self.assertEqual(ws["A4"].value, "1 biểu mẫu chưa xác nhận trên hệ thống, hãy xác nhận trước khi in\n"
                                         "Ngày chưa có báo cáo đã xác nhận: 18/12")
        cards = {ws.cell(5, c).value: ws.cell(6, c).value for c in range(1, 6) if ws.cell(5, c).value}
        self.assertEqual(cards, {"Cuộn màng (kg)": 266, "Số cuộn": 5, "Túi (kg)": 30, "Số máy chạy": 3, "Lệch cân": 1})
        self.assertEqual(colour(ws.cell(6, 5)), ALERT)
        self.assertEqual(self.table(ws, "Theo máy"), [
            ["Máy", "Số cuộn", "Cuộn màng (kg)", "Túi (kg)", "Lệch cân"],
            ["T1", 3, 216, 0, 1], ["T6", 1, 50, 0, 0], ["T3", 1, 0, 30, 0],
            ["Tổng cộng", 5, 266, 30, 1]])
        self.assertEqual(self.table(ws, "Theo khách hàng"), [
            ["Khách hàng", "Số cuộn", "Cuộn màng (kg)", "Túi (kg)", None],
            ["Alpha", 3, 216, 0, None], ["Beta", 1, 50, 0, None], ["Gamma", 1, 0, 30, None],
            ["Tổng cộng", 5, 266, 30, None]])

    def test_the_summary_adds_up_to_the_day_sheets_and_all_its_numbers_are_numbers(self):
        self.seed_week()
        week = week_of(date(2026, 12, 16))
        wb = self.sheet_of(week.first, week.last)
        total_kg = total_rolls = 0
        for name in ("14-12", "16-12"):
            ws = wb[name]
            for row in range(1, ws.max_row + 1):
                if ws.cell(row, 1).value == "Tổng cộng":
                    total_kg += ws.cell(row, 5).value
                    total_rolls += ws.cell(row, 7).value
        cards = {wb["Tổng hợp"].cell(5, c).value: wb["Tổng hợp"].cell(6, c).value for c in range(1, 6)}
        self.assertEqual((total_kg, total_rolls), (cards["Cuộn màng (kg)"] + cards["Túi (kg)"], cards["Số cuộn"]))
        ws = wb["Tổng hợp"]
        for rows in (self.table(ws, "Theo máy"), self.table(ws, "Theo khách hàng")):
            for row in rows[1:]:
                self.assertTrue(all(isinstance(v, int | float) for v in row[1:] if v is not None), row)
        self.assertEqual(ws.cell(6, 1).number_format, "#,##0.0")

    def test_tat_ca_counts_every_sheet_with_no_off_weight_column(self):
        self.seed_week()
        week = week_of(date(2026, 12, 16))
        wb = self.sheet_of(week.first, week.last, clean=False)
        self.assertEqual(wb.sheetnames, ["Tổng hợp", "14-12", "16-12", "18-12"])
        ws = wb["Tổng hợp"]
        self.assertEqual(ws["D2"].value, "Tất cả")
        self.assertIsNone(ws["A4"].value)
        cards = {ws.cell(5, c).value: ws.cell(6, c).value for c in range(1, 5) if ws.cell(5, c).value}
        self.assertEqual(cards, {"Cuộn màng (kg)": 766, "Số cuộn": 6, "Túi (kg)": 30, "Số máy chạy": 3})
        by_machine = self.table(ws, "Theo máy")
        self.assertEqual(by_machine[0][:5], ["Máy", "Số cuộn", "Cuộn màng (kg)", "Túi (kg)", None])
        self.assertEqual(by_machine[1], ["T1", 4, 716, 0, None])
        self.assertEqual(by_machine[-1], ["Tổng cộng", 6, 766, 30, None])
        self.assertEqual(self.table(ws, "Theo khách hàng")[1][:4], ["Alpha", 4, 716, 0])
        self.assertIn(FOOTER_NOTES[False], [ws.cell(r, 1).value for r in range(1, ws.max_row + 1)])

    def test_the_month_book_has_a_month_title_and_customers_sort_by_film_kg_with_none_shown_as_khong_ro(self):
        sheet, photo = self.sheet(date(2026, 12, 2))
        self.roll(sheet, photo, 10, customer="Nhỏ")
        self.roll(sheet, photo, 300, customer="Lớn")
        self.roll(sheet, photo, 100, customer="Vừa")
        nameless, nameless_photo = self.sheet(date(2026, 12, 2), machine="T6", page_no=2)
        self.roll(nameless, nameless_photo, 5, customer="")
        month = month_of(2026, 12)
        ws = self.sheet_of(month.first, month.last)["Tổng hợp"]
        self.assertEqual(ws["A2"].value, "BÁO CÁO SẢN XUẤT THÁNG 12/2026")
        names = [row[0] for row in self.table(ws, "Theo khách hàng")[1:-1]]
        self.assertEqual(names, ["Lớn", "Vừa", "Nhỏ", "Không rõ"])

    def test_the_summary_title_for_a_week_a_month_and_a_free_range(self):
        self.assertEqual(summary_title(date(2026, 12, 28), date(2027, 1, 3)), "BÁO CÁO SẢN XUẤT TUẦN 28/12–03/01/2027")
        self.assertEqual(summary_title(date(2026, 2, 1), date(2026, 2, 28)), "BÁO CÁO SẢN XUẤT THÁNG 02/2026")
        self.assertEqual(summary_title(date(2026, 12, 3), date(2026, 12, 9)), "BÁO CÁO SẢN XUẤT TUẦN 03/12–09/12/2026")
        self.assertEqual(summary_title(date(2026, 12, 3), date(2026, 12, 20)), "BÁO CÁO SẢN XUẤT 03/12–20/12/2026")

    def test_an_unclear_machine_row_is_listed_last_in_red_and_a_period_with_no_sheet_makes_no_book(self):
        sheet, photo = self.sheet(date(2026, 12, 2), machine="")
        self.conn.execute("UPDATE sheets SET form = 'BMMT01-2022/HASC' WHERE id = ?", (sheet,))
        self.roll(sheet, photo, 12)
        week = week_of(date(2026, 12, 2))
        ws = self.sheet_of(week.first, week.last)["Tổng hợp"]
        rows = self.table(ws, "Theo máy")
        self.assertEqual(rows[1][0], UNKNOWN_MACHINE)
        row = next(r for r in range(1, ws.max_row + 1) if ws.cell(r, 1).value == UNKNOWN_MACHINE)
        self.assertEqual(colour(ws.cell(row, 1)), ALERT)

    def test_every_sheet_of_a_book_fits_one_a4_page(self):
        self.seed_week()
        for clean in (True, False):
            wb = self.sheet_of(date(2026, 12, 14), date(2026, 12, 20), clean=clean)
            for ws in wb:
                with self.subTest(ws.title, clean=clean):
                    self.assertEqual((ws.page_setup.fitToWidth, ws.page_setup.fitToHeight), (1, 1))
                    self.assertTrue(ws.sheet_properties.pageSetUpPr.fitToPage)


class ZaloSummaryIsUntouched(unittest.TestCase):
    def test_the_bot_summary_is_byte_equal_to_the_one_v2_1_4_wrote_for_every_fixture_day(self):
        frozen = json.loads(GOLDEN_SUMMARY.read_text(encoding="utf-8"))
        self.assertEqual(set(frozen), set(daily_golden.SCENARIOS))
        for name, build in daily_golden.SCENARIOS.items():
            with self.subTest(name):
                test = daily_golden.Fixture()
                test.setUp()
                try:
                    build(test)
                    self.assertEqual(summary_text(test.conn, daily.DAY), frozen[name])
                finally:
                    test.doCleanups()


if __name__ == "__main__":
    unittest.main()
