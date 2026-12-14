"""Weight check, slice 1: saves queue checks, Hồ sơ detail shows them, and the whole path end to end
(spec K14 b, K16; acceptance 9, 11 and the end-to-end row).

A file-backed database, a fake clock, a fake reader, the FastAPI test client: no network and no paid call.
"""
import io
import json
import os
import re
import unittest
from datetime import timedelta
from html.parser import HTMLParser
from unittest import mock

from fastapi.testclient import TestClient
from openpyxl import load_workbook
from PIL import Image

from hasc.db import create_photo, create_read_job, create_sheet, create_user
from hasc.excel.page import COLUMNS, FIRST_DATA_ROW
from hasc.web.app import create_app
from hasc.web.security import hash_password
from hasc.worker import config
from hasc.worker.__main__ import Loop, main
from hasc.worker.config import WorkerSettings
from tests.test_weight_locks import save_values
from tests.test_worker import FakeReader, result, row
from tests.weight_kit import NOW, PLAN_TIME, SENT, WeightDb

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
COLUMN = {field: index for index, (_, _, field) in enumerate(COLUMNS, start=1)}


class RollTable(HTMLParser):
    """The weight cell of each roll row on Hồ sơ detail: its data-weight key, status text and popover text."""

    def __init__(self, html):
        super().__init__()
        self.rows, self._into, self._text = [], None, ""
        self._cell = None
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        classes = (attrs.get("class") or "").split()
        if tag == "td" and "wc" in classes:
            self._cell = {"key": attrs.get("data-weight"), "label": "", "pop": ""}
            self.rows.append(self._cell)
        elif self._cell is not None and tag == "span" and "status-text" in classes:
            self._into = "label"
        elif self._cell is not None and tag == "div" and "wc__pop" in classes:
            self._into = "pop"

    def handle_endtag(self, tag):
        if tag == "td":
            self._cell = self._into = None
        elif tag in ("span", "div") and self._into:
            self._into = None if tag == "div" or self._into == "label" else self._into

    def handle_data(self, data):
        if self._cell is not None and self._into:
            self._cell[self._into] += data

    def labels(self):
        return [" ".join(r["label"].split()) for r in self.rows]

    def pops(self):
        return [" ".join(r["pop"].split()) for r in self.rows]


class PageDb(WeightDb):
    def setUp(self):
        super().setUp()
        self.photos = self.root / "photos"
        self.photos.mkdir()
        self.app = create_app(db_path=self.db_path, photos_dir=self.photos)
        create_user(self.conn, "office", hash_password("pass"), role="employee")
        self.client = TestClient(self.app)
        self.assertEqual(self.client.post("/api/login", json={"username": "office", "password": "pass"}).status_code, 200)

    def detail(self, sheet_id):
        page = self.client.get(f"/office/sheets/{sheet_id}")
        self.assertEqual(page.status_code, 200)
        return RollTable(page.text), page.text


class SavesCheck(PageDb):
    """Acceptance 9 (K14 b): a save queues its sheet; the worker's drain checks every row, whatever the sheet's age."""

    def old_sheet(self):
        self.plan({"kl": 49.7}, plan_time=SENT - timedelta(days=200))
        return self.sheet({}, {"net_kg": "30"}, sent=NOW - timedelta(days=100))

    def test_a9_a_review_save_checks_every_row_of_the_sheet_though_it_changed_one_and_is_100_days_old(self):
        sheet, (first, second) = self.old_sheet()
        self.assertEqual(self.count_checks(), 0)
        keys, values = save_values(self.conn, sheet, {0: {"net_kg": "49.5"}})
        res = self.client.post(f"/api/sheets/{sheet}/review", json={
            "version": 1, "row_keys": keys, "confirm": False,
            "rows": [{k: (None if v is None else str(v)) for k, v in r.items()} for r in values]})
        self.assertEqual((res.status_code, res.json()["changed"]), (200, 1), res.text)
        self.assertEqual((self.queued(), self.count_checks()), ([sheet], 0))  # the website checks nothing itself
        self.assertEqual(self.drain().written, 2)
        self.assertEqual(self.queued(), [])
        self.assertEqual((self.current(first)["status"], self.current(first)["net_kg"]), ("ok", 49.5))
        self.assertEqual((self.current(second)["status"], self.current(second)["net_kg"]), ("over_limit", 30.0))
        self.assertEqual((len(self.checks(first)), len(self.checks(second))), (1, 1))

    def test_a9_an_excel_upload_checks_every_row_of_the_sheet(self):
        sheet, (first, second) = self.old_sheet()
        wb = load_workbook(io.BytesIO(self.client.get(f"/api/sheets/{sheet}/excel").content))
        wb["Báo cáo"].cell(row=FIRST_DATA_ROW + 1, column=COLUMN["net_kg"]).value = 49.9
        buf = io.BytesIO()
        wb.save(buf)
        res = self.client.post(f"/api/sheets/{sheet}/excel", files={"file": ("sua.xlsx", buf.getvalue(), XLSX)})
        self.assertEqual((res.status_code, res.json()["changed"]), (200, 1), res.text)
        self.assertEqual((self.queued(), self.count_checks()), ([sheet], 0))
        self.assertEqual(self.drain().written, 2)
        self.assertEqual((self.current(first)["status"], self.current(second)["status"]), ("ok", "ok"))
        self.assertEqual(self.current(second)["net_kg"], 49.9)

    def test_a9_a_save_that_changes_nothing_writes_no_new_check(self):
        sheet, (first, second) = self.old_sheet()
        self.check(sheet)
        before = self.count_checks()
        keys, values = save_values(self.conn, sheet, {})
        res = self.client.post(f"/api/sheets/{sheet}/review", json={
            "version": 1, "row_keys": keys, "confirm": False,
            "rows": [{k: (None if v is None else str(v)) for k, v in r.items()} for r in values]})
        self.assertEqual((res.status_code, res.json()["changed"]), (200, 0))
        self.assertEqual((self.drain().written, self.count_checks()), (0, before))

    def test_a9_a_check_that_fails_after_the_save_does_not_undo_it_and_stays_queued(self):
        sheet, (first, _) = self.old_sheet()
        keys, values = save_values(self.conn, sheet, {0: {"net_kg": "49.5"}})
        res = self.client.post(f"/api/sheets/{sheet}/review", json={
            "version": 1, "row_keys": keys, "confirm": False,
            "rows": [{k: (None if v is None else str(v)) for k, v in r.items()} for r in values]})
        self.assertEqual((res.status_code, res.json()["changed"]), (200, 1))
        with mock.patch("hasc.weight_runner._check_rows", side_effect=RuntimeError("boom")), \
                self.assertLogs("hasc.weight_runner", "WARNING"):
            self.assertEqual(self.drain().failed, 1)
        self.assertEqual(self.conn.execute("SELECT value FROM cells WHERE row_id = ? AND field = 'net_kg'", (first,)).fetchone()[0], "49.5")
        self.assertEqual((self.count_checks(), self.queued()), (0, [sheet]))  # no check, and the next pass retries it
        self.assertEqual(self.drain().written, 2)
        self.assertEqual(self.queued(), [])


class Aliases(PageDb):
    """F1 (K14 b as amended): the website has no alias map; the worker's recheck of a web save uses its own."""

    def test_f1_a_web_save_is_checked_by_the_worker_with_the_alias_plan_not_the_one_the_website_would_pick(self):
        sent = NOW - timedelta(days=60)
        older, _ = self.plan({"kl": 49.7}, plan_time=sent - timedelta(days=10))
        newer, _ = self.plan({"kl": 40, "customer": "ACME LTD"}, plan_time=sent - timedelta(days=5))
        sheet, (row,) = self.sheet({"net_kg": "30"}, sent=sent)
        names = self.root / "names.json"
        names.write_text(json.dumps({"customers": {"ACME": ["ACME LTD"]}}), encoding="utf-8")
        worker_env = self.root / "worker.env"
        worker_env.write_text(f"HASC_KNOWN_NAMES={names}\n", encoding="utf-8")
        bare = {k: v for k, v in os.environ.items() if k not in (config.ENV_VAR, "HASC_KNOWN_NAMES")}
        keys, values = save_values(self.conn, sheet, {0: {"net_kg": "49.7"}})
        with mock.patch.dict(os.environ, bare, clear=True):  # the hasc-web service has no HASC_WORKER_ENV
            res = self.client.post(f"/api/sheets/{sheet}/review", json={
                "version": 1, "row_keys": keys, "confirm": False,
                "rows": [{k: (None if v is None else str(v)) for k, v in r.items()} for r in values]})
        self.assertEqual((res.status_code, res.json()["changed"]), (200, 1), res.text)
        self.assertEqual(self.count_checks(), 0)  # the website did not decide the plan itself
        loop = Loop(self.conn, FakeReader(), self.root, self.photos, WorkerSettings(), lambda: NOW)
        with mock.patch.dict(os.environ, {**bare, config.ENV_VAR: str(worker_env)}, clear=True):
            loop.step()
        found = self.current(row)
        self.assertEqual((found["status"], found["target_kg"], found["plan_file_id"]), ("over_limit", 40.0, newer))
        self.assertNotEqual(found["plan_file_id"], older)


class Display(PageDb):
    """Acceptance 11 (K16): every status as text, joined to its row by row id."""

    def build(self):
        self.plan({"kl": 49.7}, {"customer": "CONFLICT", "kl": 49.7}, {"customer": "CONFLICT", "kl": 60},
                  {"customer": "ASKED", "kl": 80, "check": "ask"}, {"customer": "TWO", "kl": 49.7},
                  {"customer": "TWO", "kl": 49.9}, name="KHSX 12.11.xlsx")
        sheet, rows = self.sheet(
            {"roll_code": "7", "net_kg": "49.7"},  # ok
            {"roll_code": "7", "net_kg": "40"},  # a second roll with the same code: over the limit
            {"roll_code": "8", "customer": "CONFLICT"},  # plan_conflict
            {"roll_code": "9", "customer": "NOBODY"},  # no line for the key
            {"roll_code": "10", "customer": "ASKED"},  # lines with no effective value
            {"roll_code": "11", "length_mm": ("1000", "unreadable")},  # incomplete: Dài
            {"roll_code": "12", "no_photo": True},  # no photo time
            {"roll_code": "13", "customer": "TWO", "net_kg": "49.8"})  # two lines
        self.check(sheet)
        late = self.row(sheet, 8, self.conn.execute("SELECT id FROM photos WHERE sheet_id = ?", (sheet,)).fetchone()[0],
                        {"roll_code": "14"})
        self.conn.commit()
        return sheet, rows, late

    def test_a11_every_status_shows_as_text_and_a_row_with_no_check_says_chua_kiem(self):
        sheet, rows, late = self.build()
        table, _ = self.detail(sheet)
        self.assertEqual(table.labels(), ["OK", "vượt ngưỡng · chưa đọc lại", "không kiểm được: kế hoạch lệch nhau",
                                          "không kiểm được: chưa có kế hoạch", "không kiểm được: chưa có kế hoạch",
                                          "chưa kiểm được: thiếu Dài", "chưa kiểm được: không rõ ảnh", "OK",
                                          "chưa kiểm"])
        self.assertEqual([r["key"] for r in table.rows], ["ok", "over_limit", "no_rule", "no_rule", "no_rule",
                                                          "incomplete", "incomplete", "ok", "none"])

    def test_a11_two_rows_sharing_a_roll_code_show_their_own_results(self):
        sheet, (ok, over, *_), _ = self.build()
        table, _ = self.detail(sheet)
        self.assertEqual(table.labels()[:2], ["OK", "vượt ngưỡng · chưa đọc lại"])
        self.assertIn("thực tế 49,7 kg", table.pops()[0])
        self.assertIn("thực tế 40 kg", table.pops()[1])
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM rows WHERE row_key = '7'").fetchone()[0], 2)

    def test_a11_the_numbers_behind_a_status_are_the_target_the_source_and_the_check_time(self):
        sheet, *_ = self.build()
        table, text = self.detail(sheet)
        over = table.pops()[1]
        self.assertIn("Mục tiêu 49,7 kg · thực tế 40 kg (−9,70 kg, −19,5%)", over)
        self.assertIn("Ngưỡng: 5% hoặc 1 kg, lấy số lớn hơn", over)
        self.assertIn("KHSX 12.11 · dòng 12", over)
        self.assertIn("Kiểm lúc", over)
        self.assertIn("KHSX 12.11 · 2 dòng", table.pops()[7])  # two lines agreeing within 1%
        self.assertEqual(table.pops()[8], "")  # no check yet: nothing to show
        self.assertIn('role="tooltip"', text)

    def test_a11_the_worksheet_name_joins_the_source_when_two_worksheets_have_that_row(self):
        file_id, _ = self.plan({"kl": 49.7}, name="KHSX 12.11.xlsx")
        self.line(file_id, 12, sheet="khsx song sao", customer="Song Sao", kl=27.9)
        self.conn.commit()
        sheet, _ = self.sheet({})
        self.check(sheet)
        table, _ = self.detail(sheet)
        self.assertIn("KHSX 12.11 · KHSX 12.26 · dòng 12", table.pops()[0])

    def test_a11_a_sheet_with_no_checks_at_all_still_says_chua_kiem_on_every_row(self):
        sheet, _ = self.sheet({}, {}, {})
        table, _ = self.detail(sheet)
        self.assertEqual(table.labels(), ["chưa kiểm"] * 3)

    def test_a11_a_daily_sheet_row_is_never_checked_and_says_chua_kiem(self):
        self.plan({"kl": 49.7})
        sheet, _ = self.sheet({}, layout="daily")
        self.check(sheet)
        self.assertEqual(self.detail(sheet)[0].labels(), ["chưa kiểm"])

    def test_a11_a_reviewed_sheet_shows_its_checks_read_only(self):
        self.plan({"kl": 49.7})
        sheet, _ = self.sheet({})
        self.check(sheet)
        self.conn.execute("UPDATE sheets SET status = 'reviewed' WHERE id = ?", (sheet,))
        self.conn.commit()
        self.assertEqual(self.detail(sheet)[0].labels(), ["OK"])


class EndToEnd(PageDb):
    def test_e2e_the_real_worker_loop_reads_a_fake_photo_writes_the_check_and_hoso_shows_it(self):
        self.plan({"kl": 49.7}, plan_time=SENT - timedelta(days=3), name="KHSX 12.11.xlsx")
        sheet_id = create_sheet(self.conn, form="BMMT01-2022/HASC", machine="T6", production_date="2026-12-13", shift=1)
        photo = self.photos / "p.jpg"
        out = io.BytesIO()
        Image.new("RGB", (200, 100), "white").save(out, "JPEG")
        photo.write_bytes(out.getvalue())
        photo_id = create_photo(self.conn, sheet_id=sheet_id, path=str(photo), sha256="e2e",
                                uploaded_at=(SENT + timedelta(minutes=20)).isoformat())
        self.conn.execute("INSERT INTO zalo_inbox (chat_id, chat_type, message_id, staging, command, sent_at, received_at, "
                          "status, photo_id, sheet_id) VALUES ('c', 'GROUP', 'm', 0, 0, ?, ?, 'filed', ?, ?)",
                          (SENT.isoformat(), SENT.isoformat(), photo_id, sheet_id))
        create_read_job(self.conn, photo_id=photo_id)
        self.conn.commit()
        read = result(row(roll_code="5", customer="ACME", film_type="PE trong", thickness_mic=45, width_mm=1200,
                          length_mm=1000, net_kg=49.7),
                      row(roll_code="6", net_kg=49.0),
                      row(roll_code="7", customer="UNKNOWN CO", net_kg=10.0, thickness_mic=20, width_mm=500,
                          length_mm=800, film_type="PE"))
        env = {k: v for k, v in os.environ.items() if k not in (config.ENV_VAR, "HASC_KNOWN_NAMES")}
        with mock.patch.dict(os.environ, {**env, "HASC_DB_PATH": str(self.db_path)}, clear=True):
            main(["--once"], reader_factory=lambda: FakeReader(read), photos_dir=self.photos, clock=lambda: NOW)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM ai_calls").fetchone()[0], 0)
        self.assertEqual(self.conn.execute("SELECT status FROM sheets WHERE id = ?", (sheet_id,)).fetchone()[0], "needs_review")
        statuses = [(c["status"], c["reason"]) for c in self.conn.execute(
            "SELECT c.* FROM weight_checks c JOIN rows r ON r.id = c.row_id WHERE c.sheet_id = ? ORDER BY r.position", (sheet_id,))]
        self.assertEqual(statuses, [("ok", None), ("ok", None), ("no_rule", "no_plan")])  # row 6 carries row 5's details
        table, _ = self.detail(sheet_id)
        self.assertEqual(table.labels(), ["OK", "OK", "không kiểm được: chưa có kế hoạch"])
        self.assertIn("Mục tiêu 49,7 kg · thực tế 49 kg", table.pops()[1])
        self.assertIn("KHSX 12.11 · dòng 12", table.pops()[1])


if __name__ == "__main__":
    unittest.main()
