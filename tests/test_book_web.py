"""Clean daily and book endpoints and the office screen's period form (spec v2.1.2): acceptance 3, 6, 8 and 9."""
from datetime import date
import gc
import io
import re
from pathlib import Path
import tempfile
import unittest

from fastapi.testclient import TestClient
from openpyxl import load_workbook

from hasc.db import create_sheet, create_user
from hasc.excel.book import NO_CONFIRMED_DAYS
from hasc.excel.daily_report import PENDING_NOTE
from hasc.web.app import create_app
from hasc.web.security import hash_password
from tests.book_kit import FORM, Days, alpha, lines_of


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
        self.assertEqual(self.disposition(res), 'attachment; filename="HASC_BaoCaoNgay_2026-12-01-ban-in.xlsx"')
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
        self.assertEqual(self.disposition(res), 'attachment; filename="bao-cao-tuan-2026-12-14-ban-in.xlsx"')
        self.assertEqual(self.workbook(res).sheetnames, ["Tổng hợp", "14-12", "20-12"])

    def test_a3_the_month_book_endpoint_names_the_file_by_month(self):
        self.reviewed_day(date(2028, 2, 29))
        res = self.clients["admin"].get("/api/book?period=month&month=2028-02")
        self.assertEqual(self.disposition(res), 'attachment; filename="bao-cao-thang-2028-02-ban-in.xlsx"')
        self.assertEqual(self.workbook(res).sheetnames, ["Tổng hợp", "29-02"])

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

    def test_a8_f05_only_exact_iso_text_in_the_years_2000_to_2999_is_a_day_or_a_month(self):
        day = ("invalid_date", "Ngày sản xuất không hợp lệ (định dạng YYYY-MM-DD)")
        month = ("invalid_month", "Tháng không hợp lệ (định dạng YYYY-MM)")
        bad_days = ["2026-12-%207", "%202026-12-07", "2026-12-07%20", "2026-12-07%0A", "2026-12-+7", "2026-1-07", "2026-12-7",
                    "2026-12-007", "２０２６-12-07", "2026-１２-07", "٢٠٢٦-12-07", "9999-12-31", "0001-02-01", "1999-12-31", "3000-01-01",
                    "0000-01-01", "20261207", "2026-12-07T00"]
        bad_months = ["2026-%2012", "%202026-12", "2026-12%20", "2026-12%0A", "2026-+1", "2026-1", "2026-012", "２０２６-12", "2026-１２",
                      "0001-02", "1999-12", "3000-01", "0000-01", "2026-00", "2026-13", "202612", "2026/12"]
        for text in bad_days:
            for url in (f"/api/book?period=week&date={text}", f"/office/book?period=week&date={text}",
                        f"/office/book?period=day&date={text}", f"/api/days/{text}/report?clean=1"):
                with self.subTest(url):
                    res = self.clients["employee"].get(url)
                    self.assertEqual(res.status_code, 422)
                    self.assertEqual((res.json()["error"]["code"], res.json()["error"]["message"]), day)
            with self.subTest("form", text=text):
                self.assertEqual(self.clients["employee"].get(f"/office/report?date={text}").status_code, 422)
        for text in bad_months:
            for url in (f"/api/book?period=month&month={text}", f"/office/book?period=month&month={text}"):
                with self.subTest(url):
                    res = self.clients["employee"].get(url)
                    self.assertEqual(res.status_code, 422)
                    self.assertEqual((res.json()["error"]["code"], res.json()["error"]["message"]), month)

    def test_a8_f05_the_file_names_carry_a_four_digit_year_at_both_ends_of_the_range(self):
        self.reviewed_day(date(2000, 1, 2))
        self.reviewed_day(date(2999, 12, 31))
        client = self.clients["employee"]
        for url, name in (("/api/book?period=month&month=2000-01", "bao-cao-thang-2000-01-ban-in.xlsx"),
                          ("/api/book?period=week&date=2000-01-01", "bao-cao-tuan-1999-12-27-ban-in.xlsx"),
                          ("/api/book?period=week&date=2999-12-31", "bao-cao-tuan-2999-12-30-ban-in.xlsx"),
                          ("/api/book?period=month&month=2999-12", "bao-cao-thang-2999-12-ban-in.xlsx")):
            with self.subTest(url):
                res = client.get(url)
                self.assertEqual(self.disposition(res), f'attachment; filename="{name}"')

    def test_a8_f05_the_screen_hands_the_download_a_four_digit_year(self):
        self.reviewed_day(date(2000, 1, 5))
        res = self.clients["employee"].get("/office/book?period=month&month=2000-01", follow_redirects=False)
        self.assertEqual(res.headers["location"], "/api/book?period=month&month=2000-01")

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
        for word in ("In báo cáo", "Ngày", "Tuần", "Tháng", "Tải bản in"):
            self.assertIn(word, form)
        self.assertEqual(form.count('type="radio"'), 3)
        self.assertEqual(form.count('type="submit"'), 1)
        self.assertIn('name="month"', form)
        self.assertIn('name="date"', form)
        self.assertIn('method="get"', html[html.index('action="/office/book"') - 80:html.index('action="/office/book"') + 40])

    def test_a9_the_working_daily_has_no_form_of_its_own_any_more(self):
        # v2.1.3 R6.1: it is the "Tất cả" choice of the one form
        html = self.office()
        self.assertNotIn('action="/office/report"', html)
        self.assertNotIn("Tải bản nháp", html)
        self.assertNotIn('id="daily-report-date"', html)

    def test_a9_f02_the_month_choice_is_two_plain_selects_year_and_month(self):
        html = self.office()
        form = html[html.index('action="/office/book"'):]
        form = form[:form.index("</form>")]
        self.assertEqual(form.count("<select"), 3)  # month, year and (v2.1.3) the Đã kiểm tra / Tất cả choice
        years = form[form.index('name="year"'):]
        years = years[:years.index("</select>")]
        months = form[form.index('name="month"'):]
        months = months[:months.index("</select>")]
        self.assertEqual(re.findall(r'<option value="(\d+)"', months), [str(m) for m in range(1, 13)])
        self.assertEqual(re.findall(r'<option value="(\d+)"', years), [str(date.today().year)])

    def test_a9_f02_the_years_run_from_the_oldest_sheet_to_this_year(self):
        self.reviewed_day(date(2023, 2, 10))
        self.reviewed_day(date(2025, 6, 10))
        html = self.office()
        years = html[html.index('name="year"'):]
        years = re.findall(r'<option value="(\d+)"', years[:years.index("</select>")])
        self.assertEqual(years, [str(y) for y in range(date.today().year, 2022, -1)])

    def test_a9_f02_the_oldest_month_with_a_sheet_can_be_chosen_and_downloaded(self):
        self.reviewed_day(date(2023, 2, 10))
        res = self.clients["employee"].get("/office/book?period=month&year=2023&month=2", follow_redirects=False)
        self.assertEqual(res.status_code, 303)
        self.assertEqual(res.headers["location"], "/api/book?period=month&month=2023-02")
        self.assertEqual(self.workbook(self.clients["employee"].get(res.headers["location"])).sheetnames, ["Tổng hợp", "10-02"])

    def test_a9_f02_a_bad_year_and_month_pair_is_422(self):
        for query in ("year=2023&month=13", "year=2023&month=0", "year=2023&month=ab", "year=2023&month=", "year=2023",
                      "year=1999&month=5", "year=3000&month=5", "year=20x3&month=5", "year=&month=5", "year=2023&month=005",
                      "year=%202023&month=5", "year=2023&month=-1"):
            with self.subTest(query):
                res = self.clients["employee"].get(f"/office/book?period=month&{query}")
                self.assertEqual(res.status_code, 422)
                self.assertEqual(res.json()["error"]["code"], "invalid_month")

    def test_a9_the_form_needs_no_script_it_is_a_plain_get_to_a_server_page(self):
        client = self.clients["employee"]
        self.reviewed_day(date(2026, 12, 14))
        res = client.get("/office/book?period=week&date=2026-12-16", follow_redirects=False)
        self.assertEqual(res.status_code, 303)
        self.assertEqual(res.headers["location"], "/api/book?period=week&date=2026-12-16")  # the picked day; the API takes its week (F06)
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
        self.assertTrue(link.startswith('href="/api/book?period=week&amp;date=2026-12-16"'))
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

    def test_a6_f01_an_empty_period_with_nothing_waiting_shows_the_message_and_a_zero_count(self):
        for url in ("/office/book?period=day&date=2026-12-15", "/office/book?period=week&date=2027-02-10",
                    "/office/book?period=month&month=2027-02", "/office/book?period=month&year=2027&month=2"):
            with self.subTest(url):
                res = self.clients["employee"].get(url, follow_redirects=False)
                self.assertEqual(res.status_code, 200)
                self.assertIn("Chưa có biểu mẫu đã xác nhận trong kỳ này", res.text)
                self.assertIn("0 biểu mẫu chưa xác nhận", res.text)
                self.assertNotIn("/api/", res.text)

    def test_a6_f01_a_period_with_confirmed_days_and_nothing_waiting_still_downloads_directly(self):
        self.reviewed_day(date(2026, 10, 5))
        res = self.clients["employee"].get("/office/book?period=month&month=2026-10", follow_redirects=False)
        self.assertEqual(res.status_code, 303)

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

    def test_a4_f04_a_sheet_with_no_photo_is_counted_and_listed_but_an_invalid_only_sheet_is_not(self):
        self.reviewed_day(date(2026, 12, 14))
        self.sheet(date(2026, 12, 15), status="needs_review")
        self.sheet(date(2026, 12, 16), status="needs_review", invalid_photo=True)
        empty = create_sheet(self.conn, form=FORM, machine="T1", production_date="2026-12-17", shift=1, page_no=1, status="received")
        res = self.clients["employee"].get("/office/book?period=week&date=2026-12-16", follow_redirects=False)
        self.assertIn("2 biểu mẫu chưa xác nhận", res.text)
        listed = self.office("?status=unconfirmed&from=2026-12-14&to=2026-12-20")
        self.assertIn(f"/office/sheets/{empty}", listed)
        self.assertEqual(listed.count('href="/office/sheets/'), 2)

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


class TestR2Findings(Web):
    """Codex TEST r2 (823ad19): F06 and F07."""

    def test_f06_the_week_of_2000_01_01_downloads_from_the_office(self):
        self.reviewed_day(date(2000, 1, 1))
        res = self.clients["employee"].get("/office/book?period=week&date=2000-01-01", follow_redirects=False)
        self.assertEqual(res.status_code, 303)
        download = self.clients["employee"].get(res.headers["location"])
        self.assertEqual(download.status_code, 200)
        self.assertIn("bao-cao-tuan-1999-12-27-ban-in.xlsx", self.disposition(download))

    def test_f07_an_upload_with_an_unpadded_day_is_stored_padded(self):
        from tests.test_criteria_1_16 import make_test_table_jpeg
        res = self.clients["operator"].post(
            "/api/photos",
            data={"machine": "T1", "production_date": "2026-12-2", "shift": 1, "page_no": 1},
            files={"file": ("p.jpg", make_test_table_jpeg(), "image/jpeg")},
        )
        self.assertEqual(res.status_code, 201, res.text)
        stored = self.conn.execute("SELECT production_date FROM sheets").fetchall()
        self.assertEqual([row[0] for row in stored], ["2026-12-02"])

    def test_f07_an_unpadded_day_already_stored_does_not_break_the_month_book(self):
        self.reviewed_day(date(2026, 12, 5))
        create_sheet(self.conn, form=FORM, machine="T1", production_date="2026-12-2", shift=1, page_no=1,
                     status="received")
        res = self.clients["employee"].get("/api/book?period=month&month=2026-12")
        self.assertEqual(self.workbook(res).sheetnames, ["Tổng hợp", "05-12"])


class Migration018(unittest.TestCase):
    """TEST r3 F08-F10: old uploads stored unpadded days; 018 pads them once."""

    def test_f08_f10_migration_018_pads_unpadded_days_and_leaves_a_taken_key_alone(self):
        from hasc.db import get_connection
        from hasc.db.migrations import get_migrations_dir, migrate
        import shutil
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.addCleanup(gc.collect)
        before = Path(tmp.name) / "upto017"
        before.mkdir()
        for sql in get_migrations_dir().glob("*.sql"):
            if sql.name < "018":
                shutil.copy(sql, before)
        conn = get_connection(Path(tmp.name) / "h.db", auto_migrate=False)
        self.addCleanup(conn.close)
        migrate(conn, before)
        cases = [("T1", "2026-12-2", 1), ("T1", "2026-1-15", 1), ("T1", "2026-1-1", 2), ("T6", "2026-12-02", 1),
                 ("T2", "2026-12-3", 1), ("T2", "2026-12-03", 1), ("T3", "khong-ro", 1)]
        for machine, day, shift in cases:
            create_sheet(conn, form=FORM, machine=machine, production_date=day, shift=shift, page_no=1, status="received")
        self.assertEqual(migrate(conn), ["018_pad_sheet_dates.sql"])
        stored = [r[0] for r in conn.execute("SELECT production_date FROM sheets ORDER BY id")]
        self.assertEqual(stored, ["2026-12-02", "2026-01-15", "2026-01-01", "2026-12-02",
                                  "2026-12-3", "2026-12-03", "khong-ro"])  # T2's padded key is taken: left alone
        self.assertEqual(migrate(conn), [])


class UnpaddedLeftover(Web):
    def test_f08_f10_an_unpadded_day_that_could_not_be_padded_is_left_out_not_half_printed(self):
        self.reviewed_day(date(2026, 12, 5))
        sheet = create_sheet(self.conn, form=FORM, machine="T1", production_date="2026-12-2", shift=1, page_no=1,
                             status="reviewed")
        wb = self.workbook(self.clients["employee"].get("/api/book?period=month&month=2026-12"))
        self.assertEqual(wb.sheetnames, ["Tổng hợp", "05-12"])
        self.assertNotIn("02/12", str(wb["05-12"]["A4"].value))
