"""UI polish (A, A2): one status system. Every status and count on the site goes through templates/_badges.html, so the
same meaning has the same tone on every page. Only what needs action is a badge; every other state is status text (a dot
and plain words), and a count of 0 is left out."""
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
BADGE = re.compile(r'<span class="badge badge--([a-z]+)([^"]*)">\s*(?:<svg[^>]*>.*?</svg>\s*)?([^<]*?)\s*(?:<span class="num">(\d+)</span>\s*)?</span>', re.S)
STATUS_TEXT = re.compile(r'<span class="status-text status-text--([a-z]+)">\s*(?:<svg[^>]*>.*?</svg>\s*)?([^<]*?)\s*</span>', re.S)
OLD = re.compile(r"badge--(ok|off|warn|owner)\b|status-badge|class=\"chip")
TONES = ("success", "warning", "amber", "info", "danger", "neutral")

def badges(html):
    """[(tone, extra classes, label, number or None)] for every badge in the page."""
    return [(m[0], m[1].strip(), m[2], m[3] or None) for m in BADGE.findall(html)]

def looks(html):
    """{label: (kind, tone)} for every badge and every status text in the page."""
    found = {text: ("badge", tone) for tone, _, text, _ in badges(html)}
    found.update({m[1]: ("text", m[0]) for m in STATUS_TEXT.findall(html)})
    return found

def counts_of(html):
    return {label: (tone, n) for tone, _, label, n in badges(html) if n is not None}

def look_of(html, label):
    """("badge" or "text", tone) of the one status that carries this label."""
    kinds = {kind_tone for kind_tone in [looks(html).get(label)] if kind_tone}
    assert len(kinds) == 1, (label, kinds)
    return kinds.pop()

class BadgeCss(unittest.TestCase):
    def test_every_tone_the_macros_can_emit_has_a_rule_and_the_old_classes_are_gone(self):
        css = (STATIC / "css" / "app.css").read_text(encoding="utf-8")
        for tone in TONES:
            self.assertIn(f".badge--{tone}", css)
        for tone in ("success", "warning", "info", "danger"):
            self.assertIn(f".status-text--{tone}", css)
        self.assertNotIn("badge--zero", css)
        self.assertNotIn("badge--plain", css)
        self.assertIsNone(OLD.search(css.replace("badge--warning", "")))
        self.assertNotIn(".chip", css)

    def test_status_text_is_a_progress_icon_with_no_background_or_border(self):
        css = (STATIC / "css" / "app.css").read_text(encoding="utf-8")
        start = css.index(".status-text {")
        block = css[start:css.index("}", start)]
        icon_block = css[css.index(".status-icon {"):]
        icon_block = icon_block[:icon_block.index("}")]
        self.assertNotIn("background", block)
        self.assertNotIn("border", block)
        self.assertIn("width: 16px", icon_block)
        self.assertIn("height: 16px", icon_block)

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
            "success": ("reviewed", "imported", "handled", "ok", "active", "online", "valid"),
            "warning": ("needs_review", "open", "resent", "needs_check", "interrupted"),
            "amber": ("reading", "processing", "importing"),
            "info": ("in_review",),
            "danger": ("failed", "unreadable", "overdue", "timeout"),
            "neutral": ("received", "withdrawn", "skipped", "inactive", "offline", "unknown-key"),
        }
        for tone, keys in want.items():
            for key in keys:
                self.assertRegex(str(self.m.status(key, "x")), rf'class="(badge badge|status-text status-text)--{tone}"', key)

    def test_each_status_maps_to_the_right_progress_circle_icon(self):
        want = {
            "empty": ("received", "unknown-key"),
            "quarter": ("reading", "processing", "importing"),
            "half": ("needs_review", "open", "needs_check", "interrupted", "resent"),
            "three-quarter": ("in_review",),
            "check": ("reviewed", "valid", "imported", "handled", "ok", "active", "online"),
            "x": ("failed", "unreadable", "overdue", "invalid_reply", "transport_error", "timeout"),
            "dashed": ("withdrawn", "skipped", "inactive", "offline"),
        }
        for icon, keys in want.items():
            for key in keys:
                out = str(self.m.status(key, "x"))
                self.assertIn(f'class="status-icon status-icon--{icon}"', out, (key, icon))
                self.assertIn('width="16" height="16"', out, key)
                self.assertIn('stroke-width="1.5"', out, key)

    def test_a_state_that_needs_action_is_a_badge_and_every_other_state_is_status_text(self):
        for key in ("needs_review", "failed", "unreadable", "open", "needs_check", "interrupted", "timeout", "invalid_reply", "transport_error"):
            out = str(self.m.status(key, "x"))
            self.assertIn('class="badge ', out, key)
            self.assertNotIn("status-text", out, key)
        normal = ("received", "reading", "processing", "in_review", "importing", "reviewed", "imported", "ok", "active", "online", "valid",
                  "overdue", "resent", "withdrawn", "handled", "skipped", "inactive", "offline", "unknown-key")
        for key in normal:
            out = str(self.m.status(key, "x"))
            self.assertIn('class="status-text ', out, key)
            self.assertNotIn("badge", out, key)

    def test_the_text_variant_is_a_progress_icon_and_words_with_no_box(self):
        out = str(self.m.text("success", "Đã nhập"))
        self.assertTrue(out.startswith('<span class="status-text status-text--success"><svg class="status-icon status-icon--check"'))
        self.assertTrue(out.endswith('</svg>Đã nhập</span>'))

    def test_a_count_is_a_badge_in_its_tone_and_a_zero_is_left_out(self):
        self.assertIn("badge--success", str(self.m.count("ok", "ok", 3)))
        self.assertIn("badge--warning", str(self.m.count("open", "cần xem lại", 8)))
        for key in ("ok", "open", "failed"):
            self.assertEqual(str(self.m.count(key, "x", 0)).strip(), "")

    def test_the_counts_line_is_one_muted_line_with_zero_counts_omitted_and_a_badge_only_for_open_lines(self):
        flat = lambda html: re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", str(html))).replace(" · ", "·").strip()
        full = self.m.counts(38, 28, 2, 2, 8)
        self.assertEqual(flat(full), "38 dòng·28 khớp·2 đã xử lý·2 bỏ qua cần xem lại 8")
        self.assertEqual(str(full).count('class="badge '), 1)
        quiet = self.m.counts(1, 0, 0, 0, 0)
        self.assertEqual(flat(quiet), "1 dòng")
        self.assertNotIn("badge", str(quiet))
        self.assertNotIn(" 0", flat(self.m.counts(4, 0, 3, 0, 1)))

class PagesCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.addCleanup(gc.collect)
        db = Path(tmp.name) / "t.db"
        app = self.app = create_app(db_path=db, photos_dir=Path(tmp.name) / "p")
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
    def test_sheet_list_shows_action_states_as_badges_and_the_rest_as_status_text_with_the_same_tone_as_elsewhere(self):
        html = self.adm.get("/office?status=all").text
        self.assertNoOldBadges(html)
        for label, look in (("Đã nhận", ("text", "neutral")), ("Đang đọc", ("text", "amber")),
                            ("Cần kiểm tra", ("badge", "warning")), ("Đang kiểm tra", ("text", "info")),
                            ("Đã kiểm tra", ("text", "success")), ("Lỗi", ("badge", "danger")),
                            ("Quá hạn", ("text", "danger"))):
            self.assertEqual(look_of(html, label), look, label)
        self.assertNotIn('style="background: #FEE2E2', html)

    def test_sheet_list_has_at_most_one_badge_per_cell(self):
        html = self.adm.get("/office?status=all").text
        for cell in re.findall(r"<td.*?</td>", html, re.S):
            self.assertLessEqual(cell.count('class="badge '), 1, cell)

    def test_office_summary_tiles_match_table_rows_and_apply_status_filter(self):
        # Add a second needs_review sheet so counts are distinct (4 total: 2 needs_review, 1 in_review, 1 failed).
        conn = get_connection(self.app.state.db_path)
        self.addCleanup(conn.close)
        create_sheet(conn, form="BMMT01-2022/HASC", machine="T6", production_date="2026-12-02", shift=1,
                     page_no=1, status="needs_review")
        conn.commit()
        html = self.adm.get("/office").text
        matches = re.findall(
            r'<a href="([^"]+)" class="office-tile([^"]*)"[^>]*>.*?<span class="office-tile__label">([^<]+)</span>.*?<span class="office-tile__value num">(\d+)</span>',
            html, re.S,
        )
        tiles = {m[2]: (m[0], "is-active" in m[1], int(m[3])) for m in matches}
        self.assertEqual(set(tiles), {"Tổng biểu mẫu", "Cần kiểm tra", "Đang kiểm tra", "Lỗi"})
        tbody = html[html.index("<tbody>"):html.index("</tbody>")]
        rows = re.findall(r"<tr\b.*?</tr>", tbody, re.S)
        self.assertEqual(tiles["Tổng biểu mẫu"][2], len(rows))
        self.assertEqual((tiles["Tổng biểu mẫu"][2], tiles["Cần kiểm tra"][2], tiles["Đang kiểm tra"][2], tiles["Lỗi"][2]), (4, 2, 1, 1))
        self.assertTrue(tiles["Tổng biểu mẫu"][1])
        for label in ("Cần kiểm tra", "Đang kiểm tra", "Lỗi"):
            expected = sum(1 for r in rows if label in r)
            self.assertEqual(tiles[label][2], expected, label)
        self.assertNotIn("Xoá bộ lọc", html)
        href = tiles["Cần kiểm tra"][0]
        self.assertIn("status=needs_review", href)
        filtered = self.adm.get(href).text
        self.assertIn("Xoá bộ lọc", filtered)
        filtered_tbody = filtered[filtered.index("<tbody>"):filtered.index("</tbody>")]
        filtered_rows = re.findall(r"<tr\b.*?</tr>", filtered_tbody, re.S)
        self.assertEqual(len(filtered_rows), 2)
        self.assertTrue(all("Cần kiểm tra" in r for r in filtered_rows))
        self.assertRegex(filtered, r'class="office-tile office-tile--warning is-active"')
        self.assertNotIn("Xem chi tiết", html)
        self.assertIn('class="table-link">Xem</a>', html)

    def test_sheet_detail_header_uses_the_same_looks(self):
        html = self.adm.get(f"/office/sheets/{self.sheet_id}").text
        self.assertNoOldBadges(html)
        self.assertEqual(look_of(html, "Cần kiểm tra"), ("badge", "warning"))
        self.assertEqual(look_of(html, "Quá hạn"), ("text", "danger"))

    def test_operator_list_uses_status_text_for_progress_and_result(self):
        html = self.op.get("/operator").text
        self.assertNoOldBadges(html)
        self.assertNotIn("✓", html)
        self.assertEqual(look_of(html, "Đã kiểm tra"), ("text", "success"))
        self.assertEqual(look_of(html, "Đã nhận"), ("text", "neutral"))
        self.assertEqual(look_of(html, "Hợp lệ"), ("text", "success"))
        self.assertEqual(look_of(html, "Đang xử lý"), ("text", "amber"))

    def test_a_failed_sheet_has_no_result_and_only_a_read_sheet_with_no_problem_is_valid(self):
        html = self.op.get("/operator").text
        flat = lambda cell: re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", cell)).strip()
        results = {}
        for row in re.findall(r"<tr>.*?</tr>", html, re.S):
            cells = re.findall(r"<td.*?</td>", row, re.S)
            if cells:
                results[flat(cells[2])] = cells[3]
        self.assertEqual(flat(results["Lỗi"]), "")  # the status already says Lỗi
        self.assertIn("is-empty", results["Lỗi"])
        for unread in ("Đã nhận", "Đang đọc"):
            self.assertEqual(flat(results[unread]), "Đang xử lý", unread)
        for read in ("Cần kiểm tra", "Đang kiểm tra", "Đã kiểm tra"):
            self.assertEqual(flat(results[read]), "Hợp lệ", read)
        self.assertEqual(html.count("Hợp lệ"), 3)

    def test_operator_cards_use_a_short_date_and_have_no_label_column(self):
        html = self.op.get("/operator").text
        self.assertIn('<span class="num">01/12<span class="yr">/2026</span></span>', html)
        css = (STATIC / "css" / "app.css").read_text(encoding="utf-8")
        block = css[css.index("@container (max-width: 40rem) {\n  .table-stack thead"):]
        block = block[:block.index("/* The site's own messages")]
        self.assertNotIn("attr(data-label)", block)
        self.assertNotIn("::before", block)

    def test_every_row_menu_is_the_same_dots_button_named_thao_tac(self):
        templates = STATIC.parent / "templates"
        for name in ("admin_accounts_table", "plans"):  # the plan detail page has its own pair: a ghost "⋯" and the tertiary "Tác vụ"
            source = (templates / f"{name}.html").read_text(encoding="utf-8")
            self.assertNotIn("▾", source, name)
            self.assertNotIn("row-menu--dots", source, name)
            self.assertIn('overflow_menu(label="Thao tác"', source, name)
        self.assertNotIn("row-menu--dots", (STATIC / "css" / "app.css").read_text(encoding="utf-8"))
        accounts = self.adm.get("/admin/accounts").text
        self.assertIn('aria-label="Thao tác"', accounts)
        self.assertIn("icon--dots", accounts)

    def test_accounts_list_is_status_text_for_status_and_online_and_the_row_menu_is_the_only_button(self):
        html = self.adm.get("/admin/accounts").text
        self.assertNoOldBadges(html)
        self.assertEqual(look_of(html, "Hoạt động"), ("text", "success"))
        self.assertEqual(look_of(html, "Đã vô hiệu hóa"), ("text", "neutral"))
        self.assertEqual(look_of(html, "Trực tuyến"), ("text", "success"))
        self.assertEqual(look_of(html, "Ngoại tuyến"), ("text", "neutral"))
        self.assertNotIn("●", html)
        self.assertIn("row-menu cds-menu cds-menu--overflow", html)

    def test_ai_page_states_are_status_text(self):
        html = self.adm.get("/ai").text
        self.assertNoOldBadges(html)
        self.assertEqual(look_of(html, "Chưa chạy"), ("text", "neutral"))
        self.assertEqual(look_of(html, "Chưa gửi"), ("text", "neutral"))
        self.assertEqual(look_of(html, "Đang tắt"), ("text", "neutral"))
        self.assertEqual(look_of(html, "Chưa chứng minh"), ("badge", "warning"))

class PlanBadges(plan_page.PlanPageCase):
    def test_plan_list_and_detail(self):
        file_id = self.imported(RULE_LINES[9], standard(), role="admin", name="a.xlsx")
        clean = self.imported(standard(numbers=plan_page.GOOD), role="admin", name="clean.xlsx")
        failed = self.conn.execute(
            "INSERT INTO plan_files (sha256, content, display_name, source, received_at, status, error) "
            "VALUES ('f', x'00', 'f.xlsx', 'folder', '2026-12-11T03:00:00+00:00', 'failed', 'x')").lastrowid
        self.conn.commit()
        gone = self.imported(RULE_LINES[9], role="admin", name="gone.xlsx")
        self.conn.execute("UPDATE plan_files SET status = 'withdrawn' WHERE id = ?", (gone,))
        self.conn.commit()
        html = self.clients["admin"].get("/office/plans").text
        self.assertEqual(look_of(html, "Đã nhập"), ("text", "success"))
        self.assertEqual(look_of(html, "Lỗi"), ("badge", "danger"))
        self.assertEqual(look_of(html, "Đã gỡ"), ("text", "neutral"))
        self.assertIsNone(OLD.search(html))
        counts = counts_of(html)
        self.assertEqual(list(counts), ["Cần xem lại"])
        self.assertEqual(counts["Cần xem lại"][0], "warning")
        self.assertFalse([b for b in badges(html) if b[3] == "0"])
        for row in re.findall(r"<tr class=.*?</tr>", html, re.S):
            self.assertLessEqual(row.count('class="badge '), 1, row)
        self.assertIn('title="giờ lưu trong tệp"', html)
        self.assertIn("Giờ kế hoạch", html)
        self.assertIn(">Dòng</th>", html)
        detail = self.clients["admin"].get(f"/office/plans/{file_id}").text
        self.assertIn('<a href="/office/plans" class="back-link">&larr; Quay lại danh sách kế hoạch</a>', detail)  # same back link as Hồ sơ
        self.assertRegex(detail, r'<span class="file-state file-state--success">.*?Đã nhập</span>')  # the header: icon and bold words
        self.assertEqual(look_of(detail, "Khớp"), ("text", "success"))
        self.assertEqual(counts_of(detail)["cần xem lại"][0], "warning")  # the one count badge, beside the muted counts line
        self.assertIn('<span class="counts__line">', detail)
        self.assertEqual(self.clients["admin"].get(f"/office/plans/{failed}").status_code, 200)
        self.assertEqual(self.clients["admin"].get(f"/office/plans/{clean}").status_code, 200)

    def test_the_list_has_xem_always_thu_lai_only_on_failed_rows_and_go_or_restore_in_the_menu(self):
        ok = self.imported(RULE_LINES[9], role="admin", name="ok.xlsx")
        failed = self.conn.execute(
            "INSERT INTO plan_files (sha256, content, display_name, source, received_at, status, error) "
            "VALUES ('f', x'00', 'f.xlsx', 'folder', '2026-12-11T03:00:00+00:00', 'failed', 'x')").lastrowid
        self.conn.commit()
        gone = self.imported(RULE_LINES[9], role="admin", name="gone.xlsx")
        self.conn.execute("UPDATE plan_files SET status = 'withdrawn' WHERE id = ?", (gone,))
        self.conn.commit()
        rows = {int(re.search(r'href="/office/plans/(\d+)"', row)[1]): row
                for row in re.findall(r"<tr class=.*?</tr>", self.clients["admin"].get("/office/plans").text, re.S)}
        self.assertEqual(set(rows), {ok, failed, gone})
        for fid, row in rows.items():
            self.assertIn(f'<a href="/office/plans/{fid}" class="table-link table-link--icon">Xem<svg class="icon icon--launch"', row)
        self.assertIn("Thử lại", rows[failed])
        self.assertIn("btn--ghost", rows[failed])
        self.assertNotIn("Thử lại", rows[ok])
        self.assertNotIn("Thử lại", rows[gone])
        for fid in (ok, failed):
            menu = rows[fid][rows[fid].index("row-menu"):]
            self.assertIn(f"/office/plans/{fid}/withdraw", menu)
            self.assertIn("menu-item--danger", menu)
        self.assertIn(f"/office/plans/{gone}/restore", rows[gone][rows[gone].index("row-menu"):])
        for fid, row in rows.items():  # the pieces the phone card lays out; a missing value is left out of it
            self.assertIn('class="c-recv"><span class="num">', row)  # in an element, so a withdrawn row dims it with the rest
            self.assertIn('<span class="yr">', row)
        self.assertNotIn("is-empty", rows[ok].split('data-label="Giờ kế hoạch"')[1].split(">")[0])
        self.assertIn("c-counts col-num is-empty", rows[failed])
        employee_view = self.clients["employee"].get("/office/plans").text
        self.assertNotIn("/restore", employee_view)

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
        self.assertIn("height: 2.5rem", css[css.index("One height for every"):css.index("input[type=\"text\"]:hover")])
        self.assertNotIn("file-input", css)
        self.assertIn(".date-field__text", css)
        self.assertIn("scrollbar-width: thin", css)
        self.assertNotIn("accent-color", css)  # radios and checkboxes are drawn by the site: appearance none, own check mark
        for kind in ("radio", "checkbox"):
            rule = css[css.index(f'input[type="{kind}"]'):]
            self.assertIn("appearance: none", rule[:rule.index("}")], kind)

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
        self.assertEqual(sorted(n for _, n in names), ["date", "date", "date", "production_date", "production_date"])
        self.assertEqual(len(names), len(set(names)) + 2)  # /office has three: the daily report, the clean period and the filter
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

    def test_checkboxes_and_radios_on_the_site_are_only_the_hidden_menu_switch_and_the_period_choices(self):
        for path, client in self.pages().items():
            for attrs, _ in Controls(client.get(path).text).checks:
                if path == "/office" and attrs.get("name") == "period":  # the In báo cáo Ngày / Tuần / Tháng switcher
                    self.assertEqual(attrs.get("type"), "radio", path)
                    continue
                self.assertEqual(attrs.get("id"), "menu-toggle", path)

class Layout(PagesCase):
    """UI polish (C): layout rules the stylesheet and the markup have to agree on."""

    def css(self):
        return (STATIC / "css" / "app.css").read_text(encoding="utf-8")

    def test_the_sheet_list_has_the_cells_the_phone_card_lays_out_with_the_same_link(self):
        html = self.adm.get("/office?status=all").text
        row = html[html.index('<tr class="row-overdue">'):]
        row = row[:row.index("</tr>")]
        for cell in ("c-machine", "c-date", "c-shift", "c-page", "c-status", "c-wait", "c-weight", "c-action"):
            self.assertIn(f'class="{cell}', row)
        self.assertNotIn("c-uploader", row)  # v2.1.3 R4.1
        self.assertIn('data-label="Cân"', row)
        self.assertIn('href="/office/sheets/3"', row)
        css = self.css()
        card = css[css.index("@media (max-width: 640px) {\n  .sheet-table thead"):]
        card = card[:card.index("\n}\n")]
        self.assertIn("display: none", card[:card.index("}")])
        for cell in (".c-machine", ".c-status", ".c-date", ".c-action"):
            self.assertIn(cell, card)

    def test_the_sidebar_is_a_fixed_column_under_the_top_bar_with_the_user_menu_at_its_foot(self):
        html = self.adm.get("/office").text
        aside = html[html.index('<aside class="office-sidebar"'):html.index("</aside>")]
        self.assertIn('<div class="sidebar-sticky">', aside)
        self.assertLess(aside.index("office-nav"), aside.index("sidebar-foot"))
        self.assertLess(aside.index("sidebar-foot"), aside.index("user-menu"))
        self.assertIn('href="/account"', aside[aside.index("user-menu"):])
        self.assertIn('href="/logout"', aside[aside.index("user-menu"):])
        css = self.css()
        block = css[css.index(".office-sidebar {\n  position: fixed;"):]
        block = block[:block.index("}")]
        self.assertIn("inset: var(--topbar-height) auto 0 0", block)

    def test_the_top_bar_brand_is_the_logo_and_the_company_name_on_every_frame(self):
        for client, path in ((self.adm, "/office"), (self.op, "/operator"), (TestClient(self.app), "/login")):
            html = client.get(path).text
            brand = re.search(r'(?s)<a class="brand" href="/"[^>]*>(.*?)</a>', html)
            self.assertIsNotNone(brand, path)
            self.assertIn('src="/static/img/logo.webp"', brand[1])
            self.assertIn('width="240" height="119"', brand[1])  # its own aspect ratio
            words = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", brand[1])).strip()
            self.assertEqual(words, "HASC Vietnam Co., Ltd.", path)
            self.assertNotIn("IBM", html, path)

    def test_the_planned_header_actions_are_shown_locked_except_the_live_help_icon(self):
        html = self.adm.get("/office").text
        bar = html[html.index('<header class="app-topbar">'):html.index("</header>")]
        actions = re.findall(r'<button type="button"[^>]*class="icon-btn icon-btn--lg icon-btn--dark topbar-action"[^>]*data-tooltip="([^"]+)"[^>]*aria-disabled="true"', bar)
        self.assertEqual(actions, ["Tìm kiếm · sắp có", "Thông báo · sắp có", "Ứng dụng · sắp có"])  # v2.1.1: Trợ giúp is live
        self.assertIn('id="tour-help"', bar)
        self.assertIsNone(re.search(r"<svg[^>]*></svg>", bar))  # every icon drawn

    def test_the_upload_page_puts_the_form_and_the_sent_list_side_by_side_on_a_wide_screen(self):
        html = self.op.get("/operator").text
        for name in ("page--wide", "upload-layout", "upload-form-card", "upload-list-card", "upload-fields"):
            self.assertIn(name, html)
        self.assertLess(html.index("upload-form-card"), html.index("upload-list-card"))
        css = self.css()
        self.assertIn("grid-template-columns: minmax(0, 40rem) minmax(0, 1fr)", css)
        self.assertIn("@container (max-width: 40rem)", css)

    def test_plan_actions_sit_in_three_fixed_slots_so_every_button_has_one_width(self):
        css = self.css()
        rule = css[css.index("/* Kế hoạch list: Thử lại"):]
        self.assertIn("grid-template-columns: max-content 5rem var(--btn-height-sm)", rule)
        self.assertIn("grid-column: 3", rule)

    def test_a_withdrawn_import_is_muted_in_every_cell_without_dimming_the_open_menu(self):
        css = self.css()
        block = css[css.index("/* A withdrawn import is muted evenly"):]
        block = block[:block.index("}")]
        self.assertIn("plan-row--withdrawn td > :not(.plan-actions)", block)
        self.assertIn("plan-row--withdrawn .plan-actions summary", block)
        self.assertNotIn(".row-menu__panel", block)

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
