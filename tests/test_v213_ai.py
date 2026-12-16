"""v2.1.3 R5: the AI call page and list in plain words and Vietnamese number formats. Made-up data only."""
import re
import unittest

from fastapi.testclient import TestClient

from hasc.db import create_user
from hasc.web.ai_calls import plain_error
from hasc.web.app import create_app, vn_cost, vn_number, vn_seconds
from hasc.web.security import hash_password
from tests.weight_kit import WeightDb


class Formats(unittest.TestCase):
    def test_a7_cost_is_three_significant_digits_in_vietnamese_format(self):
        self.assertEqual(vn_cost(0.00483525), "≈ 0,00484 USD")
        self.assertEqual(vn_cost(12.3456), "≈ 12,3 USD")
        self.assertEqual(vn_cost(0.01), "0,01 USD")
        self.assertEqual(vn_cost(0), "0 USD")
        self.assertEqual(vn_cost(None), "—")

    def test_a7_seconds_and_counts_use_comma_decimals_and_dot_thousands(self):
        self.assertEqual(vn_seconds(6500), "6,5 s")
        self.assertEqual(vn_seconds(60000), "60 s")
        self.assertEqual(vn_seconds(None), "—")
        self.assertEqual(vn_number(12345), "12.345")
        self.assertEqual(vn_number(None), "—")


class Pages(WeightDb):
    def setUp(self):
        super().setUp()
        (self.root / "photos").mkdir()
        create_user(self.conn, "admin1", hash_password("pass"), role="admin", active=1)
        self.client = TestClient(create_app(db_path=self.db_path, photos_dir=self.root / "photos"))
        self.assertEqual(self.client.post("/api/login", json={"username": "admin1", "password": "pass"}).status_code, 200)
        self.sheet_id, _ = self.sheet({})
        self.photo_id = self.conn.execute("SELECT id FROM photos").fetchone()[0]

    def call(self, **fields):
        values = {"at": "2026-12-07T01:00:00.000000+00:00", "kind": "read", "model": "primary", "attempt": 2,
                  "prompt_hash": "abc123def456", "photo_id": self.photo_id, "outcome": "ok", "latency_ms": 6500,
                  "prompt_tokens": 12345, "completion_tokens": 678, "cost_usd": 0.00483525, **fields}
        marks = ", ".join("?" * len(values))
        call_id = self.conn.execute(f"INSERT INTO ai_calls ({', '.join(values)}) VALUES ({marks})",
                                    tuple(values.values())).lastrowid
        self.conn.commit()
        return call_id

    def test_a7_the_page_has_the_plain_lines_on_top_and_the_technical_ones_in_a_closed_block(self):
        text = self.client.get(f"/ai/calls/{self.call()}").text
        top, tech = text.split('<details class="tech-details">')
        self.assertNotIn("<details class=\"tech-details\" open", text)
        self.assertEqual(re.findall(r"<dt>(.*?)</dt>", top), ["Lúc", "Kết quả", "Ảnh", "Biểu mẫu", "Thời gian", "Chi phí"])
        self.assertEqual(re.findall(r"<dt>(.*?)</dt>", tech),
                         ["Lỗi gốc", "Mô hình", "Mã lời nhắc", "Lần thử", "Token vào / ra", "Việc đọc", "Lượt cổng Zalo"])
        self.assertIn("<summary>Chi tiết kỹ thuật</summary>", tech)
        self.assertIn("≈ 0,00484 USD", top)
        self.assertIn("6,5 s", top)
        self.assertIn("12.345 / 678", tech)
        self.assertNotIn("0.00483525", text)
        self.assertIn(f'href="/photos/{self.photo_id}"', top)
        self.assertIn(f'href="/office/sheets/{self.sheet_id}"', top)
        self.assertIn("OK", top)

    def test_a7_a_failed_call_shows_loi_and_the_plain_reason_on_top(self):
        text = self.client.get(f"/ai/calls/{self.call(outcome='timeout', error='đọc quá 60 giây', cost_usd=None)}").text
        top, tech = text.split('<details class="tech-details">')
        self.assertIn("Lỗi", top)
        self.assertNotIn("Quá thời gian", top)
        self.assertIn('id="call-error">AI không trả lời kịp<', top)
        self.assertNotIn("đọc quá 60 giây", top)

    def test_f05_every_error_class_has_one_plain_reason(self):
        cases = [("ok", None, None), ("ok", "ignored", None),
                 ("timeout", None, "AI không trả lời kịp"), ("timeout", "HTTP 503: x", "AI không trả lời kịp"),
                 ("transport_error", "HTTP 429: Too Many Requests", "Hết lượt gọi AI"),
                 ("transport_error", "Quota exceeded for this project", "Hết lượt gọi AI"),
                 ("transport_error", "rate limit reached", "Hết lượt gọi AI"),
                 ("transport_error", "HTTP 503: Service Unavailable", "Máy chủ AI lỗi (503)"),
                 ("transport_error", "HTTP 500: Internal Server Error", "Máy chủ AI lỗi (500)"),
                 ("invalid_reply", "not json", "AI trả lời sai dạng"), ("invalid_reply", None, "AI trả lời sai dạng"),
                 ("transport_error", "connection reset by peer", "Lỗi khác"), ("interrupted", None, "Lỗi khác"),
                 ("transport_error", None, "Lỗi khác"),
                 # R2-01: a bare number is not a status; only HTTP/status text counts, and invalid_reply wins
                 ("invalid_reply", "bad first line 'row 503'", "AI trả lời sai dạng"),
                 ("transport_error", "connection refused on port 503", "Lỗi khác"),
                 ("transport_error", "HTTP 503: diagnostic row 429", "Máy chủ AI lỗi (503)"),
                 ("transport_error", "HTTP 502: request ID 429", "Máy chủ AI lỗi (502)"),
                 ("transport_error", "HTTP Error 503: Service Unavailable", "Máy chủ AI lỗi (503)")]
        for outcome, error, expected in cases:
            self.assertEqual(plain_error(outcome, error), expected, (outcome, error))

    def test_f05_the_page_shows_each_plain_reason_and_never_the_raw_english(self):
        for outcome, error, expected in (("timeout", "read timed out after 60 s", "AI không trả lời kịp"),
                                         ("transport_error", "HTTP 429: Too Many Requests", "Hết lượt gọi AI"),
                                         ("transport_error", "HTTP 503: Service Unavailable", "Máy chủ AI lỗi (503)"),
                                         ("invalid_reply", "Expecting value: line 1 column 1", "AI trả lời sai dạng"),
                                         ("transport_error", "connection reset by peer", "Lỗi khác")):
            text = self.client.get(f"/ai/calls/{self.call(outcome=outcome, error=error)}").text
            top = text.split('<details class="tech-details">')[0]
            self.assertIn(f'id="call-error">{expected}<', top, outcome)
            self.assertNotIn(error, top)

    def test_f05_a_call_that_worked_shows_OK_and_no_error_line(self):
        text = self.client.get(f"/ai/calls/{self.call()}").text
        top, tech = text.split('<details class="tech-details">')
        self.assertIn("OK", top)
        self.assertNotIn("call-error", top)
        self.assertNotIn("Lỗi", top)
        self.assertIn('<dt>Lỗi gốc</dt><dd id="call-raw-error">—</dd>', tech)

    def test_f05_the_raw_error_is_kept_verbatim_under_the_technical_details_only(self):
        raw = "HTTP 503: Service Unavailable"
        text = self.client.get(f"/ai/calls/{self.call(outcome='transport_error', error=raw)}").text
        top, tech = text.split('<details class="tech-details">')
        self.assertIn("Lỗi", top)
        self.assertIn('id="call-error">Máy chủ AI lỗi (503)<', top)
        self.assertNotIn(raw, top)
        self.assertEqual(re.findall(r"<dt>(.*?)</dt>", top), ["Lúc", "Kết quả", "Ảnh", "Biểu mẫu", "Thời gian", "Chi phí"])
        self.assertIn(f'<dt>Lỗi gốc</dt><dd id="call-raw-error">{raw}</dd>', tech)
        self.assertNotIn("<details class=\"tech-details\" open", text)

    def test_a7_the_list_uses_the_same_formats(self):
        self.call()
        page = self.client.get("/ai").text
        row = page[page.index('<td class="num">07/12/2026'):]
        row = row[:row.index("</tr>")]
        self.assertIn("6,5 s", row)
        self.assertIn("13.023", row)
        self.assertNotRegex(page, r"\d\.\d{8}")


if __name__ == "__main__":
    unittest.main()
