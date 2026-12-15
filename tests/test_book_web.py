"""Clean daily and book endpoints and the office screen's period form (spec v2.1.2): acceptance 3, 6, 8 and 9."""
from datetime import date
import gc
import io
from pathlib import Path
import tempfile
import unittest

from fastapi.testclient import TestClient
from openpyxl import load_workbook

from hasc.db import create_user
from hasc.excel.book import NO_CONFIRMED_DAYS
from hasc.excel.daily_report import PENDING_NOTE
from hasc.web.app import create_app
from hasc.web.security import hash_password
from tests.book_kit import Days, alpha, lines_of


class Web(Days, unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.addCleanup(gc.collect)
        db_path = Path(self.temp_dir.name) / "hasc.db"
        photos = Path(self.temp_dir.name) / "photos"
        photos.mkdir()
        self.app = create_app(db_path=db_path, photos_dir=photos)
        self.open_database(db_path)
        self.clients = {}
        for role in ("operator", "employee", "boss", "admin"):
            create_user(self.conn, f"{role}_u", hash_password("pass"), role=role, active=1)
            client = TestClient(self.app)
            self.assertEqual(client.post("/api/login", json={"username": f"{role}_u", "password": "pass"}).status_code, 200)
            self.clients[role] = client
        self.anonymous = TestClient(self.app)

    def workbook(self, response):
        self.assertEqual(response.status_code, 200)
        return load_workbook(io.BytesIO(response.content))

    def disposition(self, response):
        return response.headers["content-disposition"]


class A3A8Endpoints(Web):
    def test_a3_the_clean_daily_endpoint_returns_the_clean_report_named_sach(self):
        self.reviewed_day(date(2026, 12, 1), net=40)
        sheet, photo = self.sheet(date(2026, 12, 1), status="needs_review", page_no=2)
        self.roll(sheet, photo, 500)
        res = self.clients["employee"].get("/api/days/2026-12-01/report?clean=1")
        ws = self.workbook(res)["Báo cáo"]
        self.assertEqual(self.disposition(res), 'attachment; filename="HASC_BaoCaoNgay_2026-12-01-sach.xlsx"')
        self.assertEqual(alpha(ws)[4], 40)
        self.assertNotIn(PENDING_NOTE, [cell for row in lines_of(ws) for cell in row])

    def test_a3_the_daily_endpoint_without_clean_is_the_working_report(self):
        self.reviewed_day(date(2026, 12, 1), net=40)
        sheet, photo = self.sheet(date(2026, 12, 1), status="needs_review", page_no=2)
        self.roll(sheet, photo, 500)
        res = self.clients["employee"].get("/api/days/2026-12-01/report")
        self.assertEqual(self.disposition(res), 'attachment; filename="HASC_BaoCaoNgay_2026-12-01.xlsx"')
        self.assertEqual(alpha(self.workbook(res)["Báo cáo"])[4], 540)

    def test_a3_the_week_book_endpoint_names_the_file_by_monday(self):
        self.reviewed_day(date(2026, 12, 14))
        self.reviewed_day(date(2026, 12, 20))
        res = self.clients["boss"].get("/api/book?period=week&date=2026-12-16")
        self.assertEqual(self.disposition(res), 'attachment; filename="bao-cao-tuan-2026-12-14.xlsx"')
        self.assertEqual(self.workbook(res).sheetnames, ["14-12", "20-12"])

    def test_a3_the_month_book_endpoint_names_the_file_by_month(self):
        self.reviewed_day(date(2028, 2, 29))
        res = self.clients["admin"].get("/api/book?period=month&month=2028-02")
        self.assertEqual(self.disposition(res), 'attachment; filename="bao-cao-thang-2028-02.xlsx"')
        self.assertEqual(self.workbook(res).sheetnames, ["29-02"])

    def test_a6_an_empty_period_gives_no_file(self):
        sheet, photo = self.sheet(date(2026, 12, 15), status="needs_review")
        res = self.clients["employee"].get("/api/book?period=week&date=2026-12-16")
        self.assertEqual(res.status_code, 404)
        self.assertEqual(res.json()["error"]["message"], NO_CONFIRMED_DAYS)
        self.assertNotIn("content-disposition", res.headers)

    def test_a8_bad_input_gets_422_with_a_vietnamese_message(self):
        client = self.clients["employee"]
        cases = [
            ("/api/book?period=week&date=2026-13-01", "invalid_date", "Ngày sản xuất không hợp lệ (định dạng YYYY-MM-DD)"),
            ("/api/book?period=week&date=16-12-2026", "invalid_date", "Ngày sản xuất không hợp lệ (định dạng YYYY-MM-DD)"),
            ("/api/book?period=week", "invalid_date", "Ngày sản xuất không hợp lệ (định dạng YYYY-MM-DD)"),
            ("/api/book?period=month&month=2026-13", "invalid_month", "Tháng không hợp lệ (định dạng YYYY-MM)"),
            ("/api/book?period=month&month=12-2026", "invalid_month", "Tháng không hợp lệ (định dạng YYYY-MM)"),
            ("/api/book?period=month", "invalid_month", "Tháng không hợp lệ (định dạng YYYY-MM)"),
            ("/api/book?period=year&date=2026-12-16", "invalid_period", "Kỳ báo cáo không hợp lệ (week hoặc month)"),
            ("/api/book", "invalid_period", "Kỳ báo cáo không hợp lệ (week hoặc month)"),
            ("/api/days/2026-02-30/report?clean=1", "invalid_date", "Ngày sản xuất không hợp lệ (định dạng YYYY-MM-DD)"),
            ("/api/days/hôm-qua/report", "invalid_date", "Ngày sản xuất không hợp lệ (định dạng YYYY-MM-DD)"),
        ]
        for url, code, message in cases:
            with self.subTest(url):
                res = client.get(url)
                self.assertEqual(res.status_code, 422)
                self.assertEqual(res.json()["error"], {"code": code, "message": message})

    def test_a8_the_operator_gets_403_and_a_visitor_401_on_every_report_address(self):
        self.reviewed_day(date(2026, 12, 14))
        for url in ("/api/book?period=week&date=2026-12-16", "/api/book?period=month&month=2026-12",
                    "/api/days/2026-12-14/report?clean=1", "/office/book?period=week&date=2026-12-16"):
            with self.subTest(url):
                res = self.clients["operator"].get(url)
                self.assertEqual(res.status_code, 403)
                self.assertEqual(res.json()["error"]["code"], "forbidden")
                self.assertEqual(self.anonymous.get(url, follow_redirects=False).status_code in (401, 303, 307), True)

    def test_a8_employee_boss_and_admin_may_download(self):
        self.reviewed_day(date(2026, 12, 14))
        for role in ("employee", "boss", "admin"):
            with self.subTest(role):
                self.assertEqual(self.clients[role].get("/api/book?period=month&month=2026-12").status_code, 200)


class A6A9Screen(Web):
    def office(self, query=""):
        res = self.clients["employee"].get("/office" + query)
        self.assertEqual(res.status_code, 200)
        return res.text

    def test_a9_the_office_screen_has_the_three_period_choices_a_month_picker_and_one_download_button(self):
        html = self.office()
        form = html[html.index('action="/office/book"'):]
        form = form[:form.index("</form>")]
        for word in ("Ngày sạch", "Tuần", "Tháng", "Tải về"):
            self.assertIn(word, form)
        self.assertEqual(form.count('type="radio"'), 3)
        self.assertEqual(form.count('type="submit"'), 1)
        self.assertIn('name="month"', form)
        self.assertIn('name="date"', form)
        self.assertIn('method="get"', html[html.index('action="/office/book"') - 80:html.index('action="/office/book"') + 40])

    def test_a9_the_working_daily_form_is_kept_as_it_was(self):
        html = self.office()
        self.assertIn('action="/office/report"', html)
        self.assertIn("Tải báo cáo ngày", html)
        self.assertIn('id="daily-report-date"', html)

    def test_a9_the_month_picker_lists_this_month_first_and_two_years_back(self):
        html = self.office()
        values = [part.split('"')[0] for part in html.split('<option value="20')[1:]]
        months = [v for v in values if len(v) == 5 and v[2] == "-"]
        self.assertEqual(len(months), 24)
        self.assertEqual(months[0], f"{date.today():%Y-%m}"[2:])

    def test_a9_the_form_needs_no_script_it_is_a_plain_get_to_a_server_page(self):
        client = self.clients["employee"]
        self.reviewed_day(date(2026, 12, 14))
        res = client.get("/office/book?period=week&date=2026-12-16", follow_redirects=False)
        self.assertEqual(res.status_code, 303)
        self.assertEqual(res.headers["location"], "/api/book?period=week&date=2026-12-14")
        res = client.get("/office/book?period=month&month=2026-12&date=2026-12-14", follow_redirects=False)
        self.assertEqual(res.headers["location"], "/api/book?period=month&month=2026-12")
        res = client.get("/office/book?period=day&date=2026-12-14", follow_redirects=False)
        self.assertEqual(res.headers["location"], "/api/days/2026-12-14/report?clean=1")

    def test_a9_with_unconfirmed_sheets_the_page_shows_the_count_the_hoso_link_and_the_download(self):
        for page in (1, 2, 3):
            sheet, photo = self.sheet(date(2026, 12, 15), status="needs_review", page_no=page)
            self.roll(sheet, photo, 5)
        self.reviewed_day(date(2026, 12, 14))
        res = self.clients["employee"].get("/office/book?period=week&date=2026-12-16", follow_redirects=False)
        self.assertEqual(res.status_code, 200)
        self.assertIn("3 biểu mẫu chưa xác nhận", res.text)
        self.assertIn('href="/office?status=unconfirmed&amp;from=2026-12-14&amp;to=2026-12-20"', res.text)
        link = res.text[res.text.index('href="/api/book?'):]
        self.assertTrue(link.startswith('href="/api/book?period=week&amp;date=2026-12-14"'))
        self.assertIn(" download", link[:link.index(">")])
        self.assertNotIn(NO_CONFIRMED_DAYS, res.text)

    def test_a6_an_empty_period_shows_the_message_and_the_unconfirmed_count_and_no_download(self):
        for page in (1, 2):
            sheet, photo = self.sheet(date(2026, 12, 15), status="in_review", page_no=page)
            self.roll(sheet, photo, 5)
        res = self.clients["employee"].get("/office/book?period=month&month=2026-12", follow_redirects=False)
        self.assertEqual(res.status_code, 200)
        self.assertIn("Chưa có biểu mẫu đã xác nhận trong kỳ này", res.text)
        self.assertIn("2 biểu mẫu chưa xác nhận", res.text)
        self.assertIn('href="/office?status=unconfirmed&amp;from=2026-12-01&amp;to=2026-12-31"', res.text)
        self.assertNotIn("/api/book", res.text)

    def test_a6_an_empty_period_with_nothing_waiting_shows_only_the_message(self):
        res = self.clients["employee"].get("/office/book?period=day&date=2026-12-15")
        self.assertIn("Chưa có biểu mẫu đã xác nhận trong kỳ này", res.text)
        self.assertNotIn("chưa xác nhận</strong>", res.text)

    def test_a6_the_clean_day_screen_counts_only_that_day(self):
        sheet, photo = self.sheet(date(2026, 12, 15), status="needs_review")
        sheet, photo = self.sheet(date(2026, 12, 16), status="needs_review")
        res = self.clients["employee"].get("/office/book?period=day&date=2026-12-15")
        self.assertIn("1 biểu mẫu chưa xác nhận", res.text)
        self.assertIn("from=2026-12-15&amp;to=2026-12-15", res.text)

    def test_a9_bad_input_on_the_screen_form_gets_the_same_422_as_the_api(self):
        for query, code in (("period=week&date=zzz", "invalid_date"), ("period=month&month=2026-99", "invalid_month"),
                            ("period=day", "invalid_date"), ("period=year", "invalid_period"), ("", "invalid_period")):
            with self.subTest(query):
                res = self.clients["employee"].get("/office/book?" + query)
                self.assertEqual((res.status_code, res.json()["error"]["code"]), (422, code))

    def test_a9_the_hoso_link_lists_the_unconfirmed_sheets_of_the_period_and_the_same_ones_the_count_counts(self):
        counted = []
        for day, status, invalid in ((14, "needs_review", False), (15, "in_review", False), (20, "failed", False),
                                     (21, "needs_review", False), (13, "needs_review", False), (16, "reviewed", False),
                                     (17, "needs_review", True), (18, "received", False)):
            sheet, photo = self.sheet(date(2026, 12, day), status=status, invalid_photo=invalid)
            if status != "reviewed" and not invalid and 14 <= day <= 20:
                counted.append(sheet)
        html = self.office("?status=unconfirmed&from=2026-12-14&to=2026-12-20")
        listed = sorted(int(part.split('"')[0]) for part in html.split('href="/office/sheets/')[1:])
        self.assertEqual(listed, sorted(counted))
        self.assertIn("Kỳ 14/12/2026 – 20/12/2026", html)
        res = self.clients["employee"].get("/office/book?period=week&date=2026-12-16")
        self.assertIn(f"{len(counted)} biểu mẫu chưa xác nhận", res.text)

    def test_a9_the_live_refresh_keeps_the_period_and_the_status(self):
        html = self.office("?status=unconfirmed&from=2026-12-14&to=2026-12-20")
        self.assertIn("&status=unconfirmed&from=2026-12-14&to=2026-12-20", html)
        res = self.clients["employee"].get("/office/sheets/partial?status=unconfirmed&from=2026-12-14&to=2026-12-20")
        self.assertEqual(res.status_code, 200)

    def test_a9_the_queue_tiles_and_the_default_list_ignore_the_new_filter_until_asked(self):
        sheet, photo = self.sheet(date(2026, 12, 14), status="received")
        self.assertNotIn(f"/office/sheets/{sheet}", self.office())
        self.assertIn(f"/office/sheets/{sheet}", self.office("?status=unconfirmed"))


if __name__ == "__main__":
    unittest.main()


if __name__ == "__main__":
    unittest.main()
