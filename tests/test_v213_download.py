"""v2.1.3 R6: one download place (Đã kiểm tra / Tất cả for Ngày, Tuần, Tháng). Made-up data only."""
from datetime import date
import re
import unittest

from hasc.excel import build_daily_report
from hasc.excel.book import NO_SHEET_DAYS, build_book
from hasc.excel.daily_report import PENDING_NOTE, UNCONFIRMED_WARNING
from tests.book_kit import Days, alpha, lines_of
from tests.test_book_web import Web

DAY = date(2026, 12, 14)


def values(ws):
    """Every row's values without trailing empty cells (a saved sheet may report one empty column more than a built one)."""
    rows = [[c.value for c in row] for row in ws.iter_rows()]
    return [row[:len(row) - next((i for i, v in enumerate(reversed(row)) if v is not None), len(row))] for row in rows]


class OneForm(Web):
    def form(self):
        html = self.clients["employee"].get("/office").text
        form = html[html.index('action="/office/book"'):]
        return html, form[:form.index("</form>")]

    def test_a10_one_download_place_with_a_checked_default_and_the_all_choice(self):
        html, form = self.form()
        self.assertNotIn("Bản nháp ngày", html)
        self.assertNotIn("Tải bản nháp", html)
        self.assertEqual(html.count("Tải bản in"), 1)
        self.assertEqual(form.count('type="submit"'), 1)
        scope = form[form.index('name="scope"'):]
        scope = scope[:scope.index("</select>")]
        self.assertEqual(re.findall(r'<option value="(\w+)"( selected)?>([^<]+)</option>', scope),
                         [("checked", " selected", "Đã kiểm tra"), ("all", "", "Tất cả")])
        self.assertIn('<label for="book-scope">Biểu mẫu</label>', form)

    def test_a10_the_month_reads_mm_slash_yyyy_and_the_plain_form_still_sends_year_and_month(self):
        _, form = self.form()
        month = form[form.index('name="month"'):]
        self.assertIn(">01</option>", month)
        self.assertIn(">12</option>", month)
        self.assertLess(form.index('name="month"'), form.index('name="year"'))
        self.assertIn('class="office-book__slash"', form)


class AllDay(Web):
    def seed(self):
        self.reviewed_day(DAY, net=40)
        sheet, photo = self.sheet(DAY, status="needs_review", page_no=2)
        self.roll(sheet, photo, 500)

    def test_a10_ngay_tat_ca_is_the_working_daily_named_tat_ca(self):
        self.seed()
        res = self.clients["employee"].get("/office/book?period=day&date=2026-12-14&scope=all", follow_redirects=False)
        self.assertEqual((res.status_code, res.headers["location"]), (303, "/api/days/2026-12-14/report?scope=all"))
        file = self.clients["employee"].get(res.headers["location"])
        self.assertEqual(self.disposition(file), 'attachment; filename="HASC_BaoCaoNgay_2026-12-14-tat-ca.xlsx"')
        sheet = self.workbook(file)["Báo cáo"]
        self.assertEqual(alpha(sheet)[4], 540)
        self.assertIn(PENDING_NOTE, [cell for row in lines_of(sheet) for cell in row])
        self.assertEqual(values(sheet), values(build_daily_report(self.conn, DAY, clean=False).active))

    def test_a10_ngay_tat_ca_downloads_at_once_even_for_a_day_with_nothing(self):
        res = self.clients["employee"].get("/office/book?period=day&date=2026-12-14&scope=all", follow_redirects=False)
        self.assertEqual(res.status_code, 303)

    def test_a10_ngay_da_kiem_tra_is_the_clean_file_as_before(self):
        self.reviewed_day(DAY, net=40)
        for query in ("", "&scope=checked"):
            res = self.clients["employee"].get(f"/office/book?period=day&date=2026-12-14{query}", follow_redirects=False)
            self.assertEqual(res.headers["location"], "/api/days/2026-12-14/report?clean=1")
        file = self.clients["employee"].get("/api/days/2026-12-14/report?clean=1")
        self.assertEqual(self.disposition(file), 'attachment; filename="HASC_BaoCaoNgay_2026-12-14-ban-in.xlsx"')
        self.assertEqual(values(self.workbook(file)["Báo cáo"]), values(build_daily_report(self.conn, DAY, clean=True).active))

    def test_a10_the_unconfirmed_count_step_belongs_to_da_kiem_tra_only(self):
        self.seed()
        checked = self.clients["employee"].get("/office/book?period=week&date=2026-12-14", follow_redirects=False)
        self.assertEqual(checked.status_code, 200)
        self.assertIn("1 biểu mẫu chưa xác nhận", checked.text)
        every = self.clients["employee"].get("/office/book?period=week&date=2026-12-14&scope=all", follow_redirects=False)
        self.assertEqual((every.status_code, every.headers["location"]), (303, "/api/book?period=week&date=2026-12-14&scope=all"))

    def test_a10_a_bad_scope_gets_the_usual_422(self):
        for url in ("/office/book?period=day&date=2026-12-14&scope=x", "/api/book?period=week&date=2026-12-14&scope=x",
                    "/api/days/2026-12-14/report?scope=x"):
            res = self.clients["employee"].get(url)
            self.assertEqual((res.status_code, res.json()["error"]["code"]), (422, "invalid_scope"), url)


    # --- TEST r1 F07: the daily API honours `scope` and always validates it ----------------------------------
    def cells(self, res):
        return [str(c) for row in lines_of(self.workbook(res)["Báo cáo"]) for c in row if c is not None]

    def test_f07_api_scope_checked_is_the_confirmed_only_file_named_ban_in(self):
        self.seed()
        res = self.clients["employee"].get("/api/days/2026-12-14/report?scope=checked")
        self.assertEqual(self.disposition(res), 'attachment; filename="HASC_BaoCaoNgay_2026-12-14-ban-in.xlsx"')
        self.assertNotIn(PENDING_NOTE, self.cells(res))
        self.assertEqual(values(self.workbook(res)["Báo cáo"]), values(build_daily_report(self.conn, DAY, clean=True).active))

    def test_f07_api_scope_all_is_the_working_file_named_tat_ca(self):
        self.seed()
        res = self.clients["employee"].get("/api/days/2026-12-14/report?scope=all")
        self.assertEqual(self.disposition(res), 'attachment; filename="HASC_BaoCaoNgay_2026-12-14-tat-ca.xlsx"')
        self.assertIn(PENDING_NOTE, self.cells(res))

    def test_f07_a_bad_scope_is_422_even_with_clean_1(self):
        for query in ("?clean=1&scope=bad", "?scope=bad", "?clean=true&scope=bad"):
            res = self.clients["employee"].get("/api/days/2026-12-14/report" + query)
            self.assertEqual((res.status_code, res.json()["error"]["code"]), (422, "invalid_scope"), query)

    def test_f07_scope_wins_over_clean_when_both_are_given(self):
        self.seed()
        res = self.clients["employee"].get("/api/days/2026-12-14/report?clean=1&scope=all")
        self.assertIn("-tat-ca.xlsx", self.disposition(res))
        self.assertIn(PENDING_NOTE, self.cells(res))

    def test_f07_without_scope_the_legacy_requests_are_unchanged(self):
        self.seed()
        plain = self.clients["employee"].get("/api/days/2026-12-14/report")
        self.assertEqual(self.disposition(plain), 'attachment; filename="HASC_BaoCaoNgay_2026-12-14.xlsx"')
        self.assertIn(PENDING_NOTE, self.cells(plain))
        for query in ("?clean=1", "?clean=true", "?scope="):
            res = self.clients["employee"].get("/api/days/2026-12-14/report" + query)
            clean = query != "?scope="
            self.assertEqual(("-ban-in" in self.disposition(res)), clean, query)
            self.assertEqual(PENDING_NOTE in self.cells(res), not clean, query)


class AllBook(Web):
    def test_a10_tuan_and_thang_tat_ca_give_a_worksheet_for_a_day_with_only_unconfirmed_sheets(self):
        self.reviewed_day(date(2026, 12, 14), net=10)
        sheet, photo = self.sheet(date(2026, 12, 16), status="needs_review")
        self.roll(sheet, photo, 25)
        invalid, _ = self.sheet(date(2026, 12, 17), status="needs_review", invalid_photo=True)
        for url, name in (("/api/book?period=week&date=2026-12-14&scope=all", "bao-cao-tuan-2026-12-14-tat-ca.xlsx"),
                          ("/api/book?period=month&month=2026-12&scope=all", "bao-cao-thang-2026-12-tat-ca.xlsx")):
            res = self.clients["boss"].get(url)
            self.assertEqual(self.disposition(res), f'attachment; filename="{name}"')
            wb = self.workbook(res)
            self.assertEqual(wb.sheetnames, ["Tổng hợp", "14-12", "16-12"], url)
            ws = wb["16-12"]
            self.assertEqual(alpha(ws)[4], 25)
            cells = [str(c.value) for row in ws.iter_rows() for c in row if c.value is not None]
            self.assertIn(PENDING_NOTE, cells)
            self.assertFalse([c for c in cells if "chưa xác nhận trên hệ thống" in c or "Ngày chưa có báo cáo" in c])
            self.assertEqual(ws["A4"].value, None)

    def test_a10_the_checked_book_is_unchanged_and_still_warns_and_skips(self):
        self.reviewed_day(date(2026, 12, 14), net=10)
        sheet, photo = self.sheet(date(2026, 12, 16), status="needs_review")
        self.roll(sheet, photo, 25)
        wb = self.workbook(self.clients["boss"].get("/api/book?period=week&date=2026-12-14"))
        self.assertEqual(wb.sheetnames, ["Tổng hợp", "14-12"])
        self.assertIn(UNCONFIRMED_WARNING.format(1).splitlines()[0], wb["14-12"]["A4"].value)
        self.assertIn("16/12", wb["14-12"]["A4"].value)

    def test_f08_checked_books_are_named_ban_in_and_all_sheet_books_tat_ca(self):
        self.reviewed_day(date(2026, 12, 14), net=10)
        for url, name in (("/api/book?period=week&date=2026-12-16", "bao-cao-tuan-2026-12-14-ban-in.xlsx"),
                          ("/api/book?period=week&date=2026-12-16&scope=checked", "bao-cao-tuan-2026-12-14-ban-in.xlsx"),
                          ("/api/book?period=month&month=2026-12", "bao-cao-thang-2026-12-ban-in.xlsx"),
                          ("/api/book?period=month&month=2026-12&scope=checked", "bao-cao-thang-2026-12-ban-in.xlsx"),
                          ("/api/book?period=week&date=2026-12-16&scope=all", "bao-cao-tuan-2026-12-14-tat-ca.xlsx"),
                          ("/api/book?period=month&month=2026-12&scope=all", "bao-cao-thang-2026-12-tat-ca.xlsx")):
            self.assertEqual(self.disposition(self.clients["boss"].get(url)), f'attachment; filename="{name}"', url)

    def test_f09_the_scope_error_is_plain_vietnamese_without_the_internal_words(self):
        for url in ("/office/book?period=day&date=2026-12-14&scope=x", "/api/book?period=week&date=2026-12-14&scope=x",
                    "/api/days/2026-12-14/report?scope=x"):
            message = self.clients["employee"].get(url).json()["error"]["message"]
            self.assertEqual(message, "Lựa chọn biểu mẫu không hợp lệ. Chọn Đã kiểm tra hoặc Tất cả.", url)
            self.assertNotRegex(message, r"\b(checked|all)\b")

    def test_f09_an_empty_tat_ca_period_names_the_next_step(self):
        screen = self.clients["employee"].get("/office/book?period=month&month=2026-12&scope=all", follow_redirects=False)
        self.assertEqual(screen.status_code, 200)
        self.assertIn("Chưa có biểu mẫu nào trong kỳ này. Quay lại Hồ sơ để chọn kỳ khác.", screen.text)
        self.assertIn('href="/office" class="back-link">&larr; Quay lại Hồ sơ</a>', screen.text)

    def test_a10_tat_ca_of_an_empty_period_says_so_on_the_page_and_the_api_404s(self):
        screen = self.clients["employee"].get("/office/book?period=week&date=2026-12-14&scope=all", follow_redirects=False)
        self.assertEqual(screen.status_code, 200)
        self.assertIn(NO_SHEET_DAYS, screen.text)
        self.assertNotIn("biểu mẫu chưa xác nhận", screen.text)
        api = self.clients["employee"].get("/api/book?period=week&date=2026-12-14&scope=all")
        self.assertEqual((api.status_code, api.json()["error"]["message"]), (404, NO_SHEET_DAYS))

    def test_a10_build_book_clean_false_matches_the_working_daily_of_each_day(self):
        self.reviewed_day(date(2026, 12, 14), net=10)
        sheet, photo = self.sheet(date(2026, 12, 14), status="needs_review", page_no=2)
        self.roll(sheet, photo, 25)
        book = build_book(self.conn, date(2026, 12, 14), date(2026, 12, 20), clean=False)
        plain = build_daily_report(self.conn, date(2026, 12, 14), clean=False).active
        self.assertEqual(values(book["14-12"]), values(plain))


if __name__ == "__main__":
    unittest.main()
