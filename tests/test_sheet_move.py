"""No waiting page: unsure Zalo photos are flagged sheets, and the office moves them (zalo-intake spec R8, criterion 12).

Made-up photos and users; every transport is fake.
"""
from pathlib import Path
import re
import unittest

from fastapi.testclient import TestClient

from hasc import intake
from hasc.db import create_user
from hasc.web.app import create_app
from hasc.web.roles import ROLE_PERMISSIONS
from hasc.web.security import hash_password
from tests import test_zalo_gate as gate
from tests.test_zalo_gate import back, front, vn

ROOT = Path(__file__).resolve().parent.parent
BADGE = "cần kiểm tra ngày/ca"


class OfficeCase(gate.GateTest):
    def setUp(self):
        super().setUp()
        self.app = create_app(db_path=self.db_path, photos_dir=self.photos)
        self.clients = {}
        for role in ("admin", "employee", "boss", "operator"):
            create_user(self.conn, role, hash_password("pass"), role=role, active=1)
            client = TestClient(self.app)
            self.assertEqual(client.post("/api/login", json={"username": role, "password": "pass"}).status_code, 200)
            self.clients[role] = client

    def move(self, role, sheet_id, date="2026-10-18", shift="2", page="1"):
        return self.clients[role].post(f"/office/sheets/{sheet_id}/move", follow_redirects=False,
                                       data={"production_date": date, "shift": shift, "page_no": page})

    def unsure_sheet(self, minute=0, **kw):
        row = self.deliver(vn(2026, 10, 19, 15, minute), **kw)
        self.batch(front(shift=3, nets=(str(minute), "2", "3")))
        return self.inbox(row)["sheet_id"]

    def snapshot_sheets(self):
        return {t: [tuple(r) for r in self.conn.execute(f"SELECT * FROM {t} ORDER BY 1")]
                for t in ("sheets", "events", "page_values")}


class NoWaitingPage(OfficeCase):
    def test_the_waiting_page_and_its_routes_are_gone(self):
        row = self.deliver(vn(2026, 10, 19, 15))
        for role in ("admin", "employee", "boss", "operator"):
            client = self.clients[role]
            self.assertEqual(client.get("/zalo/cho-xep").status_code, 404, role)
            self.assertEqual(client.get(f"/zalo/cho-xep/{row}/photo").status_code, 404, role)
            self.assertEqual(client.post(f"/zalo/cho-xep/{row}/mat-truoc", data={"production_date": "2026-10-19",
                                                                                 "shift": "1"}).status_code, 404, role)
            self.assertEqual(client.post(f"/zalo/cho-xep/{row}/mat-sau", data={}).status_code, 404, role)
        self.assertEqual(self.inbox(row)["status"], "delivered")

    def test_nothing_in_the_app_names_the_waiting_page_its_permission_or_its_words(self):
        self.assertNotIn("file_zalo_photo", ROLE_PERMISSIONS)
        files = [p for folder in ("hasc/web/templates", "hasc/web/static", "hasc") for p in (ROOT / folder).rglob("*")
                 if p.suffix in (".py", ".html", ".js", ".css") and "migrations" not in p.parts]
        for path in files:
            text = path.read_text(encoding="utf-8")
            for banned in ("cho-xep", "chờ xếp", "file_zalo_photo", "zalo_waiting"):
                self.assertNotIn(banned, text, f"{path.relative_to(ROOT)} names {banned}")
        page = self.clients["employee"].get("/office").text
        self.assertNotIn("chờ xếp", page)

    def test_no_code_sets_waiting(self):
        for path in (ROOT / "hasc").rglob("*.py"):
            if path.name in ("receiver.py",):
                continue
            self.assertNotRegex(path.read_text(encoding="utf-8"), r"status = 'waiting'|outcome = 'waiting'", path.name)


class UnsureSheetsShowTheBadge(OfficeCase):
    def test_each_reason_gives_a_filed_sheet_with_the_badge_on_the_list_and_the_reason_on_the_review_screen(self):
        cases = {
            intake.UNSURE_BAD_DATE: front(day=11),
            intake.UNSURE_BAD_SHIFT: front(shift=3),
            intake.UNSURE_DISAGREE: front(day=18),
        }
        sheets = {}
        for n, (reason, reply) in enumerate(cases.items()):
            row = self.deliver(vn(2026, 10, 19, 15, n), sender=f"u{n}")
            self.batch(reply)
            sheets[reason] = self.inbox(row)["sheet_id"]
        broken = self.deliver(vn(2026, 10, 19, 15, 10), sender="u-broken")
        for _ in range(3):
            self.batch("no header")
        sheets[intake.UNSURE_NO_HEADER] = self.inbox(broken)["sheet_id"]
        orphan = self.deliver(vn(2026, 10, 19, 15, 20), sender="u-orphan")
        self.batch(back())
        sheets[intake.UNSURE_NO_FRONT] = self.inbox(orphan)["sheet_id"]
        normal = self.deliver(vn(2026, 10, 19, 15, 30), sender="u-normal")
        self.batch(front(nets=("7", "7", "7")))
        normal_sheet = self.inbox(normal)["sheet_id"]
        for role in ("employee", "admin", "boss"):
            client = self.clients[role]
            listing = client.get("/office?status=all&date=2026-10-19&shift=1").text
            self.assertEqual(listing.count(BADGE), len(sheets), role)
            for reason, sheet_id in sheets.items():
                with self.subTest(role=role, reason=reason):
                    detail = client.get(f"/office/sheets/{sheet_id}").text
                    self.assertIn(BADGE, detail)
                    self.assertIn(reason, detail)
                    self.assertEqual(self.sheet_status(sheet_id), "received")
            self.assertNotIn(BADGE, client.get(f"/office/sheets/{normal_sheet}").text)

    def sheet_status(self, sheet_id):
        return self.conn.execute("SELECT status FROM sheets WHERE id = ?", (sheet_id,)).fetchone()[0]

    def test_the_review_screen_names_what_the_gate_read(self):
        sheet = self.unsure_sheet()
        page = self.clients["employee"].get(f"/office/sheets/{sheet}").text
        self.assertIn("trên giấy: 19/10 ca 3", page)

    def test_the_ai_page_lists_a_flagged_sheet_as_filed_and_a_lost_file_as_rejected(self):
        self.unsure_sheet()
        lost = self.deliver(vn(2026, 10, 19, 16))
        Path(self.inbox(lost)["path"]).unlink()
        self.batch()
        page = self.clients["admin"].get("/ai").text
        self.assertIn("Đã xếp thành biểu mẫu", page)
        self.assertIn(f"Cần kiểm tra ngày/ca: {intake.UNSURE_BAD_SHIFT}", page)
        self.assertIn("Bị loại", page)
        self.assertIn(intake.REJECT_NO_FILE, page)
        self.assertNotIn("Chờ người xếp", page)


class MovingASheet(OfficeCase):
    def test_an_employee_moves_the_sheet_and_the_badge_clears(self):
        sheet = self.unsure_sheet()
        res = self.move("employee", sheet, date="2026-10-18", shift="2", page="3")
        self.assertEqual(res.status_code, 303)
        self.assertEqual(res.headers["location"], f"/office/sheets/{sheet}?moved=1")
        row = self.conn.execute("SELECT * FROM sheets WHERE id = ?", (sheet,)).fetchone()
        self.assertEqual((row["production_date"], row["shift"], row["page_no"]), ("2026-10-18", 2, 3))
        event = self.conn.execute("SELECT * FROM events WHERE action = 'sheet_moved'").fetchone()
        employee = self.conn.execute("SELECT id FROM users WHERE username = 'employee'").fetchone()[0]
        self.assertEqual((event["user_id"], event["sheet_id"], event["old_value"], event["new_value"]),
                         (employee, sheet, "19/10/2026 · Ca 1 · Trang 1", "18/10/2026 · Ca 2 · Trang 3"))
        values = {r["field"]: (r["value"], r["flag"]) for r in
                  self.conn.execute("SELECT * FROM page_values WHERE sheet_id = ?", (sheet,))}
        self.assertEqual(values, {"day": ("18", None), "month": ("10", None), "year": ("2026", None),
                                  "shift": ("2", None)})
        for role in ("employee", "admin", "boss"):
            self.assertNotIn(BADGE, self.clients[role].get("/office?status=all&date=2026-10-18").text)
            self.assertNotIn(BADGE, self.clients[role].get(f"/office/sheets/{sheet}").text)
        self.assertIn("Sửa ngày / ca / tờ", self.clients["employee"].get(f"/office/sheets/{sheet}?moved=1").text)
        self.assertIn("Đã sửa ngày / ca / trang", self.clients["employee"].get(f"/office/sheets/{sheet}?moved=1").text)

    def test_the_history_shows_the_move_and_the_reason(self):
        sheet = self.unsure_sheet()
        self.move("admin", sheet)
        page = self.clients["admin"].get(f"/office/sheets/{sheet}").text
        self.assertIn("Sửa ngày / ca / tờ", page)
        self.assertIn("18/10/2026 · Ca 2 · Trang 1", page)
        self.assertIn(intake.UNSURE_BAD_SHIFT, page)

    def test_a_taken_slot_is_refused_with_409_naming_the_sheet_and_nothing_changes(self):
        sheet = self.unsure_sheet(0)
        other = self.unsure_sheet(1)  # page 3 of the same shift
        before = self.snapshot_sheets()
        res = self.move("employee", other, date="2026-10-19", shift="1", page="1")
        self.assertEqual(res.status_code, 409)
        self.assertIn(f"Đã có biểu mẫu số {sheet}", res.text)
        self.assertIn("Chưa đổi gì", res.text)
        self.assertEqual(self.snapshot_sheets(), before)

    def test_operator_gets_403_and_nothing_changes(self):
        sheet = self.unsure_sheet()
        before = self.snapshot_sheets()
        self.assertEqual(self.move("operator", sheet).status_code, 403)
        self.assertEqual(self.snapshot_sheets(), before)

    def test_a_boss_can_move_a_sheet(self):
        sheet = self.unsure_sheet()
        self.assertIn("Lưu ngày / ca / tờ", self.clients["boss"].get(f"/office/sheets/{sheet}").text)
        self.assertLess(self.move("boss", sheet, date="2026-10-18", shift="2", page="1").status_code, 400)
        row = self.conn.execute("SELECT production_date, shift, page_no FROM sheets WHERE id = ?", (sheet,)).fetchone()
        self.assertEqual(tuple(row), ("2026-10-18", 2, 1))

    def test_a_reviewed_sheet_cannot_be_moved(self):
        sheet = self.unsure_sheet()
        with self.conn:
            self.conn.execute("UPDATE sheets SET status = 'reviewed' WHERE id = ?", (sheet,))
        before = self.snapshot_sheets()
        self.assertEqual(self.move("employee", sheet).status_code, 409)
        self.assertEqual(self.snapshot_sheets(), before)
        self.assertNotIn("Lưu ngày / ca / tờ", self.clients["employee"].get(f"/office/sheets/{sheet}").text)

    def test_bad_values_are_refused_without_a_change(self):
        sheet = self.unsure_sheet()
        before = self.snapshot_sheets()
        for date, shift, page in (("not-a-date", "1", "1"), ("2026-10-19", "3", "1"), ("2026-10-19", "1", "0"),
                                  ("2026-10-19", "x", "1"), ("", "1", "1")):
            with self.subTest(date=date, shift=shift, page=page):
                res = self.move("employee", sheet, date=date, shift=shift, page=page)
                self.assertEqual(res.status_code, 422)
                self.assertIn("không hợp lệ" if shift == "x" or date in ("not-a-date", "") else "Ca phải là 1 hoặc 2",
                              res.text)
        self.assertEqual(self.snapshot_sheets(), before)
        self.assertEqual(self.move("employee", 9999).status_code, 404)

    def test_the_form_is_a_plain_post_that_needs_no_htmx(self):
        sheet = self.unsure_sheet()
        page = self.clients["employee"].get(f"/office/sheets/{sheet}").text
        form = re.search(r'<form[^>]*action="/office/sheets/\d+/move".*?</form>', page, re.S).group(0)
        self.assertIn('method="post"', form)
        self.assertNotIn("hx-", form)
        for name in ("production_date", "shift", "page_no"):
            self.assertIn(f'name="{name}"', form)

    def test_moving_only_moves_that_sheet_and_the_next_paper_follows_the_sheets(self):
        first = self.unsure_sheet(0)
        second = self.unsure_sheet(1)
        self.move("employee", first, date="2026-10-18", shift="2", page="1")
        self.assertEqual(self.conn.execute("SELECT page_no FROM sheets WHERE id = ?", (second,)).fetchone()[0], 3)
        third = self.deliver(vn(2026, 10, 19, 15, 5))
        self.batch(front(nets=("8", "8", "8")))
        self.assertEqual(self.sheet(third)["page_no"], 5)  # the 19th still has paper 2 on it
        fourth = self.deliver(vn(2026, 10, 18, 22))
        self.batch(front(day=18, shift=2, nets=("5", "5", "5")))  # the moved sheet holds paper 1 of 18/10 shift 2
        self.assertEqual((self.sheet(fourth)["production_date"], self.sheet(fourth)["page_no"]), ("2026-10-18", 3))

    def test_a_later_back_pairs_with_the_front_where_the_office_moved_it(self):
        row = self.deliver(vn(2026, 10, 19, 15, 0))
        self.batch(front(shift=3))
        sheet = self.inbox(row)["sheet_id"]
        self.move("employee", sheet, date="2026-10-18", shift="2", page="1")
        side = self.deliver(vn(2026, 10, 19, 15, 10))
        self.batch(back())
        moved = self.sheet(side)
        self.assertEqual((moved["production_date"], moved["shift"], moved["page_no"], moved["layout"]),
                         ("2026-10-18", 2, 2, "back"))
        self.assertEqual(self.count("events", "action = 'zalo_unsure' AND sheet_id = ?", moved["id"]), 0)


if __name__ == "__main__":
    unittest.main()
