"""v2.1.1 R3: the basic tour on the server side (migration 017, the seen endpoint, the flag and the steps the page hands to
static/js/tour.js) and the Trợ giúp menu. The script's own behaviour (skipping, Esc, focus, axe) is checked in a browser by
scripts/tour_shots.js and scripts/ui_check.js."""
import gc
import json
import html as htmllib
import re
import shutil
import sqlite3
import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from hasc.db import create_user, get_connection
from hasc.db.migrations import get_migrations_dir, migrate
from hasc.web.app import create_app
from hasc.web.security import hash_password
from hasc.web.tour import TOUR_STEPS
from tests.test_migration_014 import NOW, ROWS

# The spec table: page, title, line. Words are fixed.
SPEC_STEPS = [
    ("/office", "Hồ sơ", "Biểu mẫu đã gửi về."),
    ("/office", "Mở biểu mẫu", "Xem ảnh và số AI đọc."),
    ("/office", "Cần kiểm tra", "Việc cần làm trước. Ngày / ca đã đúng thì bấm Đã đúng."),
    ("/office", "In báo cáo", "Chọn Đã kiểm tra hoặc Tất cả."),  # v2.1.3 R6.6: the step names the two choices
    ("/operator", "Tải ảnh lên", "Khi không gửi qua Zalo."),
    ("/office/plans", "Kế hoạch", "Tải tệp KHSX mới nhất."),
    ("/office/forms", "Biểu mẫu in", "Chọn mẫu, bấm In."),
    ("*", "Trợ giúp", "Xem lại hướng dẫn ở đây."),
]
EXTRA_ROWS = [  # what 014, 015 and 016 add, so the database holds a row in every table before 017 applies
    "INSERT INTO plan_files (sha256, content, display_name, source, uploaded_by, received_at, status) "
    "VALUES ('h', x'504b0304', 'a.xlsx', 'web', 1, '%(now)s', 'received')",
    "INSERT INTO plan_lines (file_id, sheet, row, layout, machine, check_status, check_rule) "
    "VALUES (1, 'KHSX 12.26', 12, 'standard', 'T1', 'ask', 2)",
    "INSERT INTO plan_line_edits (line_id, action, user_id, at) VALUES (1, 'keep', 1, '%(now)s')",
    "INSERT INTO weight_checks (row_id, sheet_id, checked_at, check_version, fingerprint, inputs, status, shadow_status) "
    "VALUES (1, 1, '%(now)s', 1, 'f', '{}', 'ok', 'ok')",
    "INSERT INTO weight_recheck (sheet_id, requested_at) VALUES (1, '%(now)s')",
]


class Migration017(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.root = Path(tmp.name)
        self.addCleanup(tmp.cleanup)
        self.addCleanup(gc.collect)

    def test_a9_applies_on_a_database_filled_through_016_and_keeps_every_row(self):
        through_016 = self.root / "upto016"
        through_016.mkdir()
        for sql in get_migrations_dir().glob("*.sql"):
            if sql.name < "017":
                shutil.copy(sql, through_016)
        conn = get_connection(self.root / "full.db", auto_migrate=False)
        self.addCleanup(conn.close)
        migrate(conn, through_016)
        for statement in ROWS + EXTRA_ROWS:
            conn.execute(statement % {"now": NOW})
        conn.execute("INSERT INTO users (username, password_hash, role, created_at) VALUES ('khac', 'x', 'employee', ?)", (NOW,))
        conn.commit()
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")} - {"sqlite_sequence", "schema_migrations"}
        self.assertEqual([t for t in tables if conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] == 0], [],
                         "every table at 016 holds a row before 017 applies")
        columns = {t: [r[1] for r in conn.execute(f"PRAGMA table_info({t})")] for t in tables}
        snapshot = {t: [tuple(r) for r in conn.execute(f"SELECT * FROM {t} ORDER BY 1, 2")] for t in tables}

        self.assertEqual(migrate(conn), ["017_tour.sql", "018_pad_sheet_dates.sql"])

        for table in tables:
            cols = ", ".join(columns[table])
            self.assertEqual([tuple(r) for r in conn.execute(f"SELECT {cols} FROM {table} ORDER BY 1, 2")], snapshot[table], table)
        self.assertEqual({r[0] for r in conn.execute("SELECT tour_seen_at FROM users")}, {None})  # everyone sees the tour once
        self.assertEqual(conn.execute("PRAGMA foreign_key_check").fetchall(), [])
        self.assertEqual(migrate(conn), [])  # applying twice changes nothing

    def test_a9_a_new_database_has_the_column_empty_for_a_new_user(self):
        conn = get_connection(self.root / "new.db")
        self.addCleanup(conn.close)
        uid = create_user(conn, "moi", "x", "employee")
        self.assertIsNone(conn.execute("SELECT tour_seen_at FROM users WHERE id = ?", (uid,)).fetchone()[0])
        self.assertIn("017_tour.sql", [r[0] for r in conn.execute("SELECT version FROM schema_migrations")])


class TourCase(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        root = Path(self.temp_dir.name)
        (root / "photos").mkdir()
        self.db_path = root / "test.db"
        self.app = create_app(db_path=self.db_path, photos_dir=root / "photos")
        conn = get_connection(self.db_path)
        for role in ("operator", "employee", "boss", "admin"):
            create_user(conn, f"{role}_u", hash_password("pass"), role=role, active=1)
        conn.close()

    def tearDown(self):
        gc.collect()
        self.temp_dir.cleanup()

    def login(self, role):
        client = TestClient(self.app)
        self.assertEqual(client.post("/api/login", json={"username": f"{role}_u", "password": "pass"}).status_code, 200)
        return client

    def seen_at(self, role):
        conn = get_connection(self.db_path)
        try:
            return conn.execute("SELECT tour_seen_at FROM users WHERE username = ?", (f"{role}_u",)).fetchone()[0]
        finally:
            conn.close()

    @staticmethod
    def config(html):
        tag = re.search(r'(?s)<div id="tour-config"[^>]*>', html)
        return tag[0] if tag else None


class Start(TourCase):
    def test_a4_a_fresh_office_account_gets_the_auto_start_flag_on_its_first_page(self):
        for role in ("employee", "boss", "admin"):
            html = self.login(role).get("/office").text
            self.assertIn("data-tour-auto", self.config(html), role)
            self.assertIn('<script src="/static/js/tour.js', html, role)

    def test_a4_the_flag_is_rendered_only_while_the_tour_is_unseen_and_the_replay_stays_available(self):
        client = self.login("employee")
        self.assertIn("data-tour-auto", self.config(client.get("/office/forms").text))
        self.assertEqual(client.post("/office/tour/seen").status_code, 204)
        for path in ("/office", "/office/forms", "/office/plans", "/account"):
            html = client.get(path).text
            self.assertNotIn("data-tour-auto", self.config(html), path)  # never again by itself
            self.assertIn("data-steps", self.config(html), path)  # Xem hướng dẫn still has its steps
        self.assertNotIn("data-tour-auto", self.config(self.login("employee").get("/office").text))  # a new login

    def test_a4_f02_each_login_gets_its_own_label_and_it_is_not_the_user_id_or_the_session_cookie(self):
        # tour.js saves the position under this label, so a position saved in one login is never resumed in another.
        def label(client, path="/office"):
            return re.search(r'data-login="([^"]*)"', self.config(client.get(path).text))[1]

        first, second = self.login("employee"), self.login("employee")
        a, b = label(first), label(second)
        self.assertRegex(a, r"^[0-9a-f]{16}$")
        self.assertNotEqual(a, b)  # two logins of one account
        self.assertEqual(a, label(first, "/office/forms"))  # the same login on another page
        self.assertEqual(a, label(first, "/operator"))
        self.assertNotIn(first.cookies.get("hasc_session"), a)
        self.assertNotEqual(label(self.login("boss")), a)

    def test_a4_f02_the_logout_page_clears_the_saved_position(self):
        client = self.login("employee")
        html = client.get("/logout").text
        for key in ("hasc.tour", "hasc.tour.done"):
            self.assertIn(f'sessionStorage.removeItem("{key}")', html)
        self.assertNotIn("tour-config", html)

    def test_a4_the_tour_is_on_every_office_frame_the_tour_crosses_including_the_upload_page(self):
        client = self.login("employee")
        for path in ("/office", "/operator", "/office/plans", "/office/forms"):
            self.assertIsNotNone(self.config(client.get(path).text), path)

    def test_a4_the_operator_gets_no_tour_and_cannot_post_it(self):
        client = self.login("operator")
        self.assertIsNone(self.config(client.get("/operator").text))
        self.assertNotIn("tour.js", client.get("/operator").text)
        self.assertEqual(client.post("/office/tour/seen").status_code, 403)
        self.assertIsNone(self.seen_at("operator"))

    def test_a4_anonymous_cannot_post_and_other_accounts_are_untouched(self):
        self.assertIn(TestClient(self.app).post("/office/tour/seen", follow_redirects=False).status_code, (302, 303, 401))
        self.login("employee").post("/office/tour/seen")
        self.assertIsNotNone(self.seen_at("employee"))
        self.assertIsNone(self.seen_at("boss"))
        self.assertIsNone(self.seen_at("admin"))


class Seen(TourCase):
    def test_a4_xong_bo_qua_and_esc_all_end_in_the_same_post_that_sets_the_time(self):
        # The three ways out of the tour call one function in tour.js, and it posts to the URL the page hands over.
        for role in ("employee", "boss", "admin"):  # one account per way out: Xong, Bỏ qua, Esc
            client = self.login(role)
            url = re.search(r'data-seen-url="([^"]+)"', self.config(client.get("/office").text))[1]
            self.assertEqual(url, "/office/tour/seen")
            self.assertIsNone(self.seen_at(role))
            self.assertEqual(client.post(url).status_code, 204, role)
            self.assertRegex(self.seen_at(role), r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}.*\+00:00$")  # UTC

    def test_a4_a_second_post_keeps_the_first_time(self):
        client = self.login("employee")
        client.post("/office/tour/seen")
        first = self.seen_at("employee")
        client.post("/office/tour/seen")
        self.assertEqual(self.seen_at("employee"), first)

    def test_a6_the_script_ends_every_way_out_through_one_function_and_traps_focus(self):
        js = (Path(__file__).resolve().parent.parent / "hasc/web/static/js/tour.js").read_text(encoding="utf-8")
        self.assertEqual(js.count("function end()"), 1)
        for way_out in ('"Escape"', "tour__skip", "current >= STEPS.length - 1"):
            self.assertIn(way_out, js)
        self.assertIn('aria-modal', js)
        self.assertIn(".inert = true", js)  # the page under the scrim cannot be clicked
        css = (Path(__file__).resolve().parent.parent / "hasc/web/static/css/app.css").read_text(encoding="utf-8")
        tour_css = css[css.index("/* Basic tour (static/js/tour.js)"):]
        self.assertNotRegex(tour_css, r"transition|animation")  # nothing moves, so reduced motion has nothing to switch off
        self.assertNotIn("behavior: \"smooth\"", js)


class Steps(TourCase):
    def test_a4_the_page_hands_over_the_eight_steps_in_the_specs_words(self):
        tag = self.config(self.login("employee").get("/office").text)
        steps = json.loads(htmllib.unescape(re.search(r"data-steps='([^']*)'", tag)[1]))
        self.assertEqual([(s["page"], s["title"], s["line"]) for s in steps], SPEC_STEPS)
        self.assertEqual(tuple(steps), tuple(json.loads(json.dumps(TOUR_STEPS))))

    def test_v215_the_da_dung_button_is_findable_from_the_tour(self):
        self.assertTrue(any("Đã đúng" in step["line"] for step in TOUR_STEPS))

    def test_a5_step_two_points_at_a_row_link_so_an_empty_ho_so_has_no_target(self):
        selector = TOUR_STEPS[1]["target"]
        self.assertIn(".c-action a", selector)
        html = self.login("employee").get("/office").text  # no sheets yet: the selector's target is absent
        self.assertNotIn('class="c-action"', html)

    def test_a5_the_targets_exist_on_their_pages(self):
        client = self.login("employee")
        checks = {0: ('href="/office"', "/office"), 2: ("office-tile--warning", "/office"), 3: ('office-book', "/office"),
                  4: ('class="photo-pick"', "/operator"), 5: ("cds-uploader", "/office/plans"), 6: ('class="form-card"', "/office/forms"),
                  7: ('id="tour-help"', "/office")}
        for index, (marker, path) in checks.items():
            self.assertIn(marker, client.get(path).text, TOUR_STEPS[index]["title"])


class HelpMenu(TourCase):
    def test_a4_the_help_icon_is_unlocked_with_a_one_item_menu(self):
        html = self.login("employee").get("/office").text
        bar = html[html.index('<header class="app-topbar">'):html.index("</header>")]
        help_menu = re.search(r'(?s)<details class="row-menu cds-menu cds-menu--overflow topbar-help">.*?</details>', bar)[0]
        self.assertNotIn("sắp có", help_menu)
        self.assertNotIn("aria-disabled", help_menu)
        self.assertEqual(re.findall(r'role="menuitem"[^>]*>([^<]+)<', help_menu), ["Xem hướng dẫn"])
        self.assertIn("data-tour-start", help_menu)
        self.assertIn('aria-label="Trợ giúp"', help_menu)
        self.assertEqual(bar.count('aria-disabled="true"'), 3)  # search, bell and apps stay locked

    def test_a5_on_a_phone_only_the_locked_icons_hide(self):
        css = (Path(__file__).resolve().parent.parent / "hasc/web/static/css/app.css").read_text(encoding="utf-8")
        phone = css[css.index("@media (max-width: 900px) {\n  :root {\n    --topbar-height: 56px;"):]
        self.assertIn('.topbar-actions .topbar-action[aria-disabled="true"]', phone[:600])
        self.assertNotRegex(phone[:600], r"\.topbar-actions\s*\{\s*display:\s*none")


if __name__ == "__main__":
    unittest.main()
