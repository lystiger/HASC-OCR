"""UI polish (A): one badge system. Every status and count on the site goes through templates/_badges.html, so the
same meaning has the same tone on every page, and a count of 0 is grey."""
import gc
import re
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi.testclient import TestClient

from hasc.db import create_photo, create_sheet, create_user, get_connection
from hasc.web.app import create_app
from hasc.web.security import hash_password
from tests import test_plan_page as plan_page
from tests.plan_kit import standard
from tests.test_plan_page import RULE_LINES

STATIC = Path(__file__).resolve().parent.parent / "hasc" / "web" / "static"
BADGE = re.compile(r'<span class="badge badge--([a-z]+)([^"]*)">\s*([^<]*?)\s*(?:<span class="num">(\d+)</span>\s*)?</span>')
OLD = re.compile(r"badge--(ok|off|warn|owner)\b|status-badge|class=\"chip")
TONES = ("success", "warning", "info", "danger", "neutral")


def badges(html):
    """[(tone, extra classes, label, number or None)] for every badge in the page."""
    return [(m[0], m[1].strip(), m[2], m[3] or None) for m in BADGE.findall(html)]


def tone_of(html, label):
    found = {tone for tone, _, text, _ in badges(html) if text == label}
    assert len(found) == 1, (label, found)
    return found.pop()


class BadgeCss(unittest.TestCase):
    def test_every_tone_the_macros_can_emit_has_a_rule_and_the_old_classes_are_gone(self):
        css = (STATIC / "css" / "app.css").read_text(encoding="utf-8")
        for tone in TONES + ("zero", "plain"):
            self.assertIn(f".badge--{tone}", css)
        self.assertIsNone(OLD.search(css.replace("badge--warning", "")))
        self.assertNotIn(".chip", css)

    def test_badge_text_is_readable_size_and_bold(self):
        css = (STATIC / "css" / "app.css").read_text(encoding="utf-8")
        block = css[css.index(".badge {"):css.index("}", css.index(".badge {"))]
        self.assertRegex(block, r"font-size: 0\.8125rem")
        self.assertRegex(block, r"font-weight: 600")


class Macros(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.addCleanup(gc.collect)
        app = create_app(db_path=Path(tmp.name) / "t.db", photos_dir=Path(tmp.name) / "p")
        self.m = app.state.templates.env.get_template("_badges.html").module

    def test_each_status_has_its_tone(self):
        want = {
            "success": ("reviewed", "imported", "ok", "active", "online", "valid"),
            "warning": ("needs_review", "open", "resent", "needs_check", "interrupted"),
            "info": ("received", "reading", "in_review", "importing"),
            "danger": ("failed", "overdue", "timeout"),
            "neutral": ("withdrawn", "handled", "skipped", "inactive", "offline", "unknown-key"),
        }
        for tone, keys in want.items():
            for key in keys:
                self.assertIn(f'class="badge badge--{tone}"', str(self.m.status(key, "x")), key)

    def test_a_count_is_in_its_tone_and_a_zero_is_grey_whatever_its_tone(self):
        self.assertIn("badge--success", str(self.m.count("ok", "ok", 3)))
        self.assertIn("badge--warning", str(self.m.count("open", "cần xem lại", 8)))
        for key in ("ok", "open", "failed"):
            zero = str(self.m.count(key, "x", 0))
            self.assertIn("badge--neutral badge--zero", zero)
            self.assertNotIn("badge--success", zero)
            self.assertNotIn("badge--warning", zero)

    def test_a_plain_tag_has_no_icon(self):
        self.assertIn("badge--plain", str(self.m.badge("neutral", "T1", icon=False)))
        self.assertNotIn("badge--plain", str(self.m.badge("neutral", "T1")))


class Pages(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.addCleanup(gc.collect)
        db = Path(tmp.name) / "t.db"
        app = create_app(db_path=db, photos_dir=Path(tmp.name) / "p")
        conn = get_connection(db)
        self.addCleanup(conn.close)
        pw = hash_password("pass")
        create_user(conn, "adm", pw, role="admin", active=1)
        op = create_user(conn, "op", pw, role="operator", active=1)
        create_user(conn, "gone", pw, role="employee", active=0)
        old = (datetime.now(timezone.utc) - timedelta(days=3)).isoformat()
        for page, status in enumerate(("received", "reading", "needs_review", "in_review", "reviewed", "failed"), 1):
            sid = create_sheet(conn, form="BMMT01-2022/HASC", machine="T1", production_date="2026-12-01", shift=1,
                               page_no=page, status=status)
            conn.execute("UPDATE sheets SET status_since = ? WHERE id = ?", (old, sid))
            create_photo(conn, sheet_id=sid, path=f"p{sid}.jpg", sha256=f"sha{sid}", uploaded_by=op)
        conn.commit()
        self.sheet_id = 3
        self.adm, self.op = TestClient(app), TestClient(app)
        for client, name in ((self.adm, "adm"), (self.op, "op")):
            self.assertEqual(client.post("/api/login", json={"username": name, "password": "pass"}).status_code, 200)

    def assertNoOldBadges(self, html):
        self.assertIsNone(OLD.search(html))

    def test_sheet_list_shows_every_status_as_a_badge_with_the_same_tone_as_elsewhere(self):
        html = self.adm.get("/office?status=all").text
        self.assertNoOldBadges(html)
        for label, tone in (("Đã nhận", "info"), ("Đang đọc", "info"), ("Cần kiểm tra", "warning"),
                            ("Đang kiểm tra", "info"), ("Đã kiểm tra", "success"), ("Lỗi", "danger"),
                            ("Quá hạn", "danger")):
            self.assertEqual(tone_of(html, label), tone, label)
        self.assertNotIn('style="background: #FEE2E2', html)

    def test_sheet_detail_header_uses_the_same_badges(self):
        html = self.adm.get(f"/office/sheets/{self.sheet_id}").text
        self.assertNoOldBadges(html)
        self.assertEqual(tone_of(html, "Cần kiểm tra"), "warning")
        self.assertEqual(tone_of(html, "Quá hạn"), "danger")

    def test_operator_list_uses_badges_for_status_and_result(self):
        html = self.op.get("/operator").text
        self.assertNoOldBadges(html)
        self.assertNotIn("✓", html)
        self.assertEqual(tone_of(html, "Đã kiểm tra"), "success")
        self.assertEqual(tone_of(html, "Đã nhận"), "info")
        self.assertEqual(tone_of(html, "Hợp lệ"), "success")
        self.assertEqual(tone_of(html, "Đang xử lý"), "info")

    def test_accounts_list_badges_for_status_and_online(self):
        html = self.adm.get("/admin/accounts").text
        self.assertNoOldBadges(html)
        self.assertEqual(tone_of(html, "Hoạt động"), "success")
        self.assertEqual(tone_of(html, "Đã vô hiệu hóa"), "neutral")
        self.assertEqual(tone_of(html, "Trực tuyến"), "success")
        self.assertEqual(tone_of(html, "Ngoại tuyến"), "neutral")
        self.assertNotIn("●", html)

    def test_ai_page_status_chips(self):
        html = self.adm.get("/ai").text
        self.assertNoOldBadges(html)
        self.assertEqual(tone_of(html, "Chưa chạy"), "neutral")
        self.assertEqual(tone_of(html, "Chưa gửi"), "neutral")
        self.assertEqual(tone_of(html, "Đang tắt"), "neutral")


class PlanBadges(plan_page.PlanPageCase):
    def test_plan_list_and_detail(self):
        file_id = self.imported(RULE_LINES[9], standard(), role="admin", name="a.xlsx")
        failed = self.conn.execute(
            "INSERT INTO plan_files (sha256, content, display_name, source, received_at, status, error) "
            "VALUES ('f', x'00', 'f.xlsx', 'folder', '2026-12-11T03:00:00+00:00', 'failed', 'x')").lastrowid
        self.conn.commit()
        gone = self.imported(RULE_LINES[9], role="admin", name="gone.xlsx")
        self.conn.execute("UPDATE plan_files SET status = 'withdrawn' WHERE id = ?", (gone,))
        self.conn.commit()
        html = self.clients["admin"].get("/office/plans").text
        self.assertEqual(tone_of(html, "Đã nhập"), "success")
        self.assertEqual(tone_of(html, "Lỗi"), "danger")
        self.assertEqual(tone_of(html, "Đã gỡ"), "neutral")
        self.assertIsNone(OLD.search(html))
        counts = {label: (tone, n) for tone, extra, label, n in badges(html) if n is not None}
        self.assertEqual(counts["ok"][0], "success")
        self.assertEqual(counts["cần xem lại"][0], "warning")
        zero = [b for b in badges(html) if b[3] == "0"]
        self.assertTrue(zero)
        for tone, extra, label, n in zero:
            self.assertEqual((tone, extra), ("neutral", "badge--zero"), label)
        detail = self.clients["admin"].get(f"/office/plans/{file_id}").text
        self.assertEqual(tone_of(detail, "Đã nhập"), "success")
        self.assertEqual(tone_of(detail, "cần xem lại"), "warning")
        self.assertEqual(tone_of(detail, "ok"), "success")
        self.assertEqual(self.clients["admin"].get(f"/office/plans/{failed}").status_code, 200)


if __name__ == "__main__":
    unittest.main()
