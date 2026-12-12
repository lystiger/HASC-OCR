"""UI polish (A): one badge system. Every status and count on the site goes through templates/_badges.html, so the
same meaning has the same tone on every page, and a count of 0 is grey."""
import gc
import json
import re
import shutil
import subprocess
import tempfile
import unittest
from html.parser import HTMLParser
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

class PagesCase(unittest.TestCase):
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

class Pages(PagesCase):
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

class Controls(HTMLParser):
    """Every select, date, file, checkbox and radio input in a page, with the classes of the tags around it."""

    def __init__(self, html):
        super().__init__()
        self.stack, self.selects, self.dates, self.files, self.checks = [], [], [], [], []
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        around = [c for _, cs in self.stack for c in cs]
        if tag == "select":
            self.selects.append(attrs)
        if tag == "input":
            kind = attrs.get("type")
            {"date": self.dates, "file": self.files, "checkbox": self.checks, "radio": self.checks}.get(kind, []).append((attrs, around))
        if tag not in ("input", "br", "img", "meta", "link", "option", "hr"):
            self.stack.append((tag, (attrs.get("class") or "").split()))

    def handle_endtag(self, tag):
        for i in range(len(self.stack) - 1, -1, -1):
            if self.stack[i][0] == tag:
                del self.stack[i:]
                break

class NoBrowserDefaults(PagesCase):
    """UI polish (B): the site styles select, date and file controls itself; a page cannot ship one without."""

    def pages(self):
        return {
            "/office": self.adm, "/office/sheets/3": self.adm, "/ai": self.adm, "/admin/accounts": self.adm,
            "/operator": self.op,
        }

    def test_the_stylesheet_replaces_the_native_select_and_date_boxes_for_every_page(self):
        css = (STATIC / "css" / "app.css").read_text(encoding="utf-8")
        select = css[css.index("\nselect {\n  -webkit-appearance"):]
        select = select[:select.index("}")]
        self.assertIn("appearance: none", select)
        self.assertIn("data:image/svg+xml", select)
        self.assertIn("padding-right: 2.5rem", select)
        self.assertIn("height: 2.75rem", css[css.index("One height for every"):css.index("input[type=\"text\"]:hover")])
        self.assertNotIn("file-input", css)
        self.assertIn(".date-field__text", css)
        self.assertIn("scrollbar-width: thin", css)
        self.assertIn("accent-color", css)

    def test_selects_carry_no_inline_style_that_would_undo_the_site_look(self):
        seen = 0
        for path, client in self.pages().items():
            for attrs in Controls(client.get(path).text).selects:
                seen += 1
                self.assertNotIn("style", attrs, (path, attrs))
                self.assertNotIn("multiple", attrs, (path, attrs))
        self.assertGreaterEqual(seen, 4)

    def test_every_date_field_posts_iso_and_gets_the_dd_mm_yyyy_box_from_ui_js(self):
        js = (STATIC / "js" / "ui.js").read_text(encoding="utf-8")
        self.assertIn('querySelectorAll(\'input[type="date"]\').forEach(setUpDate)', js)
        names = []
        for path, client in self.pages().items():
            for attrs, _ in Controls(client.get(path).text).dates:
                names.append((path, attrs["name"]))
                self.assertTrue(attrs.get("id"), (path, attrs))
                self.assertRegex(attrs.get("value") or "2026-01-01", r"^\d{4}-\d{2}-\d{2}$")
        self.assertEqual(sorted(n for _, n in names), ["date", "date", "production_date", "production_date"])
        self.assertEqual(len(names), len(set(names)) + 1)  # /office has two: the daily report and the filter
        self.assertIn(("/office", "date"), names)
        self.assertIn(("/operator", "production_date"), names)

    def test_every_file_input_sits_in_a_file_pick_group_including_the_ai_qr_upload(self):
        seen = []
        for path, client in self.pages().items():
            for attrs, around in Controls(client.get(path).text).files:
                seen.append(attrs["name"])
                self.assertIn("file-pick", around, (path, attrs))
                self.assertIn("file-pick__option", around, (path, attrs))
        self.assertIn("qr_image", seen)
        self.assertIn("file_front", seen)

    def test_checkboxes_and_radios_on_the_site_are_only_the_hidden_menu_switch(self):
        for path, client in self.pages().items():
            for attrs, _ in Controls(client.get(path).text).checks:
                self.assertEqual(attrs.get("id"), "menu-toggle", path)

class Layout(PagesCase):
    """UI polish (C): layout rules the stylesheet and the markup have to agree on."""

    def css(self):
        return (STATIC / "css" / "app.css").read_text(encoding="utf-8")

    def test_the_sheet_list_has_the_cells_the_phone_card_lays_out_with_the_same_link(self):
        html = self.adm.get("/office?status=all").text
        row = html[html.index('<tr class="row-overdue">'):]
        row = row[:row.index("</tr>")]
        for cell in ("c-machine", "c-date", "c-shift", "c-page", "c-status", "c-uploader", "c-wait", "c-action"):
            self.assertIn(f'class="{cell}', row)
        self.assertIn('data-label="Trưởng ca"', row)
        self.assertIn('href="/office/sheets/3"', row)
        css = self.css()
        card = css[css.index("@media (max-width: 640px) {\n  .sheet-table thead"):]
        card = card[:card.index("\n}\n")]
        self.assertIn("display: none", card[:card.index("}")])
        for cell in (".c-machine", ".c-status", ".c-date", ".c-action"):
            self.assertIn(cell, card)

    def test_the_sidebar_is_a_full_height_column_with_a_sticky_inner_box(self):
        html = self.adm.get("/office").text
        aside = html[html.index('<aside class="office-sidebar"'):html.index("</aside>")]
        self.assertIn('<div class="sidebar-sticky">', aside)
        self.assertLess(aside.index("sidebar-sticky"), aside.index("sidebar-head"))
        css = self.css()
        desktop = css[css.index("@media (min-width: 901px) {\n  .app-shell"):]
        desktop = desktop[:desktop.index("\n}\n")]
        self.assertIn("position: absolute", desktop)
        self.assertIn("position: sticky", desktop)
        self.assertIn("height: 100vh", desktop)

    def test_the_upload_page_puts_the_form_and_the_sent_list_side_by_side_on_a_wide_screen(self):
        html = self.op.get("/operator").text
        for name in ("page--wide", "upload-layout", "upload-form-card", "upload-list-card", "upload-fields"):
            self.assertIn(name, html)
        self.assertLess(html.index("upload-form-card"), html.index("upload-list-card"))
        css = self.css()
        self.assertIn("grid-template-columns: minmax(0, 40rem) minmax(0, 1fr)", css)
        self.assertIn("@container (max-width: 40rem)", css)

    def test_plan_actions_stay_on_one_line_except_on_phones(self):
        css = self.css()
        rule = css[css.index("/* Kế hoạch list: Xem"):]
        self.assertIn("@media (min-width: 601px)", rule)
        self.assertIn("flex-wrap: nowrap", rule)

@unittest.skipUnless(shutil.which("node"), "node is not installed")
class DateParsing(unittest.TestCase):
    """ui.js turns what a person types into the ISO date the server reads, and back."""

    def run_js(self, expr):
        source = (STATIC / "js" / "ui.js").read_text(encoding="utf-8")
        script = (
            "const vm = require('vm'); const noop = () => {};"
            "const ctx = {addEventListener: noop, document: {addEventListener: noop, querySelectorAll: () => []}, setTimeout, clearTimeout};"
            "ctx.window = ctx; vm.createContext(ctx); vm.runInContext(process.argv[1], ctx);"
            "console.log(JSON.stringify(vm.runInContext(process.argv[2], ctx)));"
        )
        out = subprocess.run(["node", "-e", script, source, expr], capture_output=True, text=True, check=True)
        return json.loads(out.stdout)

    def test_display_to_iso(self):
        cases = {"05/12/2026": "2026-12-05", "5/1/2026": "2026-01-05", "05-12-2026": "2026-12-05",
                 "29/02/2024": "2024-02-29", "29/02/2026": "", "31/04/2026": "", "00/12/2026": "",
                 "12/13/2026": "", "05/12/26": "", "": "", "ab": ""}
        got = self.run_js("window.hascUI && " + json.dumps(list(cases)) + ".map(window.hascUI.displayToIso)")
        self.assertEqual(got, list(cases.values()))

    def test_iso_to_display(self):
        got = self.run_js('["2026-12-05", "", "2026-1-5", "x"].map(window.hascUI.isoToDisplay)')
        self.assertEqual(got, ["05/12/2026", "", "", ""])

if __name__ == "__main__":
    unittest.main()
