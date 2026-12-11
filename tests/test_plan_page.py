"""KHSX import, slice 3 (spec r3 R8, R10, R11; criteria 5, 10, 11): the Kế hoạch page through the FastAPI test client.

A file-backed database and the real worker loop for imports. No network, no paid call.
"""
import gc
import io
import re
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

from fastapi.testclient import TestClient

from hasc import plan_store, plan_targets
from hasc.db import create_user, get_connection
from hasc.intake import MAX_FILE_SIZE
from hasc.web import plans_page
from hasc.web.app import create_app
from hasc.web.security import hash_password
from hasc.worker import config
from hasc.worker.__main__ import Loop
from tests.plan_kit import standard
from tests.test_plan_store import GOOD, NoReader, OFF, plan_pdf

UTC = timezone.utc
T0 = datetime(2026, 12, 11, 3, 0, tzinfo=UTC)
NOT_FORMULA = "47,1"
ROLES = ("operator", "employee", "employee2", "boss", "admin")

# One line for each way a line can ask: the number is the R7 rule.
RULE_LINES = {
    9: standard(numbers=OFF),
    8: standard(numbers=("45", "1200", "1", "1005", "10", "9000", "49,7", "497")),
    7: standard(numbers=OFF, note="60 kg/cuộn"),
    6: standard(numbers=("45", "1200", "1", "1005", "10", "10000", "97,4", "974")),
    4: standard(numbers=("400", "1200", "1", "1005", "10", "10000", "49,7", "497")),
    3: standard(numbers=("13", "14", "15", "1200", "1", "1005", "10", "10000", "49,7", "497")),
    2: standard(numbers=("45", "1200", "1", "1005", "10", "10000", "497")),
}


class PlanPageCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.addCleanup(gc.collect)  # Windows cannot delete a database a leftover connection still holds
        self.root = Path(tmp.name)
        self.db_path = self.root / "hasc.db"
        self.app = create_app(db_path=self.db_path, photos_dir=self.root / "photos")
        self.conn = get_connection(self.db_path)
        self.addCleanup(self.conn.close)
        self.ids = {}
        self.clients = {}
        for role, name in (("operator", "op"), ("employee", "emp"), ("employee2", "emp2"), ("boss", "boss"),
                           ("admin", "adm")):
            self.ids[role] = create_user(self.conn, name, hash_password("pass"),
                                         role=role.rstrip("2"), active=1)
            client = TestClient(self.app)
            self.assertEqual(client.post("/api/login", json={"username": name, "password": "pass"}).status_code, 200)
            self.clients[role] = client
        self.counter = 0
        scratch = self.root / "scratch"
        scratch.mkdir()
        self.loop = Loop(self.conn, NoReader(), scratch, self.root, config.WorkerSettings(0, None), lambda: T0)

    def work(self):
        """One real worker loop: import at most one received plan."""
        self.assertTrue(self.loop.step() or True)

    def pdf(self, *lines, tag=None):
        self.counter += 1
        return plan_pdf(*lines, tag=tag or str(self.counter))

    def upload(self, role, data, name="KHSX 12.11.pdf"):
        return self.clients[role].post("/office/plans/upload", files={"file": (name, data, "application/pdf")},
                                       follow_redirects=False)

    def imported(self, *lines, role="employee", name="KHSX 12.11.pdf"):
        """Upload through HTTP, run the worker loop, return the file id."""
        res = self.upload(role, self.pdf(*lines), name)
        self.assertEqual(res.status_code, 303, res.text[:300])
        file_id = self.conn.execute("SELECT MAX(id) FROM plan_files").fetchone()[0]
        with mock.patch("sys.stdout", new=io.StringIO()):
            for _ in range(5):  # one plan per loop; earlier uploads may be waiting ahead of this one
                if self.status(file_id) != "received":
                    break
                self.loop.step()
        self.assertEqual(self.status(file_id), "imported")
        return file_id

    def status(self, file_id):
        return self.conn.execute("SELECT status FROM plan_files WHERE id = ?", (file_id,)).fetchone()[0]

    def line(self, file_id, position=1):
        return self.conn.execute("SELECT * FROM plan_lines WHERE file_id = ? ORDER BY page, position LIMIT ?, 1",
                                 (file_id, position - 1)).fetchone()

    def target(self, line_id):
        return self.conn.execute(f"SELECT {plan_targets.TARGET} AS t FROM {plan_targets.LINES_WITH_TARGET} "
                                 "WHERE l.id = ?", (line_id,)).fetchone()["t"]

    def edits(self, line_id=None):
        sql, args = ("SELECT * FROM plan_line_edits WHERE line_id = ? ORDER BY id", (line_id,)) if line_id else \
            ("SELECT * FROM plan_line_edits ORDER BY id", ())
        return self.conn.execute(sql, args).fetchall()

    def keep(self, role, file_id, line, version=None):
        return self.clients[role].post(f"/office/plans/{file_id}/lines/{line['id']}/keep",
                                       data={"version": version or line["version"]}, follow_redirects=False)

    def correct(self, role, file_id, line, value, version=None):
        return self.clients[role].post(f"/office/plans/{file_id}/lines/{line['id']}/correct",
                                       data={"version": version or line["version"], "value": value},
                                       follow_redirects=False)


class Roles(PlanPageCase):
    def exercise(self, role):
        """Every route as `role`; returns {route: status}."""
        client = self.clients[role]
        file_id = self.imported(RULE_LINES[9], standard(numbers=GOOD), role="admin", name=f"{role}.pdf")
        line = self.line(file_id)
        failed = self.conn.execute(
            "INSERT INTO plan_files (sha256, content, display_name, source, received_at, status, error) "
            "VALUES (?, x'00', 'f.pdf', 'folder', ?, 'failed', 'x')", (f"f{role}", "2026-12-11T03:00:00+00:00")).lastrowid
        self.conn.commit()
        gone = self.imported(RULE_LINES[9], role="admin", name=f"gone-{role}.pdf")
        plan_store.withdraw(self.conn, gone, self.ids["admin"], T0)
        self.conn.commit()
        new = plan_pdf(standard(customer=f"NEW {role}"), tag=role)
        statuses = {
            "page": client.get("/office/plans").status_code,
            "detail": client.get(f"/office/plans/{file_id}").status_code,
            "upload": client.post("/office/plans/upload", files={"file": ("new.pdf", new, "application/pdf")},
                                  follow_redirects=False).status_code,
            "keep": self.keep(role, file_id, line).status_code,
            "correct": self.correct(role, file_id, line, "50", version=line["version"] + 1).status_code,
            "retry": client.post(f"/office/plans/{failed}/retry", follow_redirects=False).status_code,
            "restore": client.post(f"/office/plans/{gone}/restore", follow_redirects=False).status_code,
            "withdraw": client.post(f"/office/plans/{file_id}/withdraw", follow_redirects=False).status_code,
        }
        return statuses

    def test_criterion_10_operator_gets_403_on_every_route(self):
        self.assertEqual(self.exercise("operator"), dict.fromkeys(
            ("page", "detail", "upload", "keep", "correct", "retry", "restore", "withdraw"), 403))
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM plan_line_edits").fetchone()[0], 0)
        self.assertEqual(self.conn.execute("SELECT status FROM plan_files WHERE display_name = 'f.pdf'").fetchone()[0],
                         "failed")

    def test_criterion_10_employee_and_boss_succeed_on_everything_but_restore(self):
        for role in ("employee", "boss"):
            with self.subTest(role):
                statuses = self.exercise(role)
                self.assertEqual(statuses.pop("restore"), 403)
                self.assertEqual(statuses, {"page": 200, "detail": 200, "upload": 303, "keep": 303, "correct": 303,
                                            "retry": 303, "withdraw": 303})

    def test_criterion_10_admin_succeeds_on_everything_including_restore(self):
        self.assertEqual(self.exercise("admin"), {"page": 200, "detail": 200, "upload": 303, "keep": 303,
                                                  "correct": 303, "retry": 303, "restore": 303, "withdraw": 303})
        restored = self.conn.execute("SELECT status FROM plan_files WHERE display_name LIKE 'gone-admin%'").fetchone()
        self.assertEqual(restored[0], "imported")

    def test_criterion_10_a_restore_by_an_employee_changes_nothing(self):
        gone = self.imported(RULE_LINES[9], name="gone.pdf")
        plan_store.withdraw(self.conn, gone, self.ids["employee"], T0)
        self.assertEqual(self.clients["employee"].post(f"/office/plans/{gone}/restore").status_code, 403)
        self.assertEqual(self.status(gone), "withdrawn")

    def test_criterion_10_no_sign_in_is_not_a_plan_page(self):
        anonymous = TestClient(self.app)
        for method, url in (("get", "/office/plans"), ("post", "/office/plans/upload"), ("get", "/office/plans/1")):
            self.assertIn(getattr(anonymous, method)(url, follow_redirects=False).status_code, (303, 401), url)

    def test_criterion_10_upload_refuses_a_non_pdf_a_wrong_name_and_a_file_one_byte_too_big(self):
        valid = self.pdf(standard())
        cases = [("not a pdf named .pdf", b"hello, not a pdf" + b" " * 50, "a.pdf", 422),
                 ("a pdf named .bin", valid, "a.bin", 422), ("a pdf with no extension", valid, "a", 422),
                 ("one byte over the cap", valid + b" " * (MAX_FILE_SIZE + 1 - len(valid)), "big.pdf", 413),
                 ("empty", b"", "empty.pdf", 422)]
        for label, data, name, status in cases:
            with self.subTest(label):
                res = self.upload("employee", data, name)
                self.assertEqual(res.status_code, status)
                self.assertIn('class="alert alert--error"', res.text)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM plan_files").fetchone()[0], 0)
        no_file = self.clients["employee"].post("/office/plans/upload", follow_redirects=False)
        self.assertEqual(no_file.status_code, 422)
        self.assertIn("Chưa chọn tệp PDF.", no_file.text)

    def test_criterion_10_upload_accepts_exactly_the_cap_and_any_case_of_the_extension(self):
        valid = self.pdf(standard())
        exact = valid + b"\n" * (MAX_FILE_SIZE - len(valid))
        self.assertEqual(len(exact), MAX_FILE_SIZE)
        self.assertEqual(self.upload("employee", exact, "EXACT.PDF").status_code, 303)
        stored = self.conn.execute("SELECT display_name, length(content), source, uploaded_by, status "
                                   "FROM plan_files").fetchone()
        self.assertEqual(tuple(stored), ("EXACT.PDF", MAX_FILE_SIZE, "web", self.ids["employee"], "received"))

    def test_criterion_10_the_uploaded_name_is_cleaned_and_never_a_path(self):
        self.assertEqual(self.upload("employee", self.pdf(standard()), "C:\\Users\\x\\..\\KHSX 12.11.pdf").status_code, 303)
        names = [r[0] for r in self.conn.execute("SELECT display_name FROM plan_files ORDER BY id")]
        self.assertEqual(names, ["KHSX 12.11.pdf"])
        self.assertEqual(plans_page._display_name("../../etc/pass\nwd.pdf"), "passwd.pdf")
        self.assertEqual(plans_page._display_name("a/b\\c.pdf"), "c.pdf")
        self.assertEqual(len(plans_page._display_name("x" * 500 + ".pdf")), 200)
        self.assertEqual([p.name for p in self.root.iterdir() if p.suffix.lower() == ".pdf"], [])


class UploadAndWorker(PlanPageCase):
    def test_criterion_5_upload_then_worker_loop_gives_one_row_lines_and_status_imported(self):
        data = self.pdf(standard(), standard(numbers=OFF))
        res = self.upload("employee", data)
        self.assertEqual((res.status_code, res.headers["location"]), (303, "/office/plans?uploaded=1"))
        rows = self.conn.execute("SELECT id, status, source, uploaded_by FROM plan_files").fetchall()
        self.assertEqual([tuple(r) for r in rows], [(1, "received", "web", self.ids["employee"])])
        page = self.clients["employee"].get("/office/plans")
        self.assertIn("Đã nhận", page.text)
        with mock.patch("sys.stdout", new=io.StringIO()):
            self.loop.step()
        self.assertEqual((self.status(1), self.conn.execute("SELECT COUNT(*) FROM plan_lines").fetchone()[0]),
                         ("imported", 2))
        listing = self.clients["employee"].get("/office/plans").text
        for text in ("KHSX 12.11.pdf", "Đã nhập", "cần xem lại", "đã xử lý", "túi", "không nhận dạng", "bỏ qua"):
            self.assertIn(text, listing)

    def test_criterion_5_the_same_bytes_again_are_refused_with_the_link_whatever_the_status(self):
        data = self.pdf(standard())
        self.upload("employee", data)
        for stage in ("received", "imported", "withdrawn"):
            if stage == "imported":
                with mock.patch("sys.stdout", new=io.StringIO()):
                    self.loop.step()
            if stage == "withdrawn":
                plan_store.withdraw(self.conn, 1, self.ids["employee"], T0)
            with self.subTest(stage):
                res = self.upload("boss", data, "again.pdf")
                self.assertEqual(res.status_code, 409)
                self.assertIn("Tệp này đã nhập trước đó", res.text)
                self.assertIn('href="/office/plans/1"', res.text)
                self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM plan_files").fetchone()[0], 1)

    def test_criterion_5_a_corrupt_pdf_ends_failed_with_its_error_and_no_lines_and_retry_puts_it_back(self):
        self.assertEqual(self.upload("employee", b"%PDF-1.4\nthis is not a pdf at all", "broken.pdf").status_code, 303)
        with mock.patch("sys.stdout", new=io.StringIO()), self.assertLogs("pypdf", level="WARNING"):
            self.loop.step()
        row = self.conn.execute("SELECT status, error FROM plan_files").fetchone()
        self.assertEqual(row["status"], "failed")
        self.assertTrue(row["error"])
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM plan_lines").fetchone()[0], 0)
        detail = self.clients["employee"].get("/office/plans/1").text
        self.assertIn("Không đọc được tệp PDF", detail)
        self.assertIn("Thử lại", detail)
        self.assertIn("Thử lại", self.clients["employee"].get("/office/plans").text)
        res = self.clients["employee"].post("/office/plans/1/retry", follow_redirects=False)
        self.assertEqual((res.status_code, res.headers["location"]), (303, "/office/plans/1"))
        self.assertEqual(self.status(1), "received")
        self.assertIsNone(self.conn.execute("SELECT error FROM plan_files").fetchone()[0])

    def test_criterion_5_after_retry_the_next_loop_imports_it(self):
        self.upload("employee", self.pdf(standard(), standard()))
        real = plan_store.plan_import.parse_pdf
        with mock.patch.object(plan_store.plan_import, "parse_pdf", side_effect=OSError("disk read error")), \
                mock.patch("sys.stdout", new=io.StringIO()):
            self.loop.step()
        self.assertEqual(self.status(1), "failed")
        self.assertEqual(self.conn.execute("SELECT error FROM plan_files").fetchone()[0], "OSError: disk read error")
        self.clients["employee"].post("/office/plans/1/retry")
        self.assertEqual(self.status(1), "received")
        with mock.patch.object(plan_store.plan_import, "parse_pdf", real), mock.patch("sys.stdout", new=io.StringIO()):
            self.loop.step()
        self.assertEqual((self.status(1), self.conn.execute("SELECT COUNT(*) FROM plan_lines").fetchone()[0]),
                         ("imported", 2))

    def test_the_list_shows_newest_received_first_with_who_and_the_plan_time_source(self):
        first = self.imported(standard(), name="KHSX 01.12.pdf")
        second = self.imported(standard(), role="boss", name="KHSX 02.12.pdf")
        page = self.clients["employee"].get("/office/plans").text
        self.assertLess(page.index("KHSX 02.12.pdf"), page.index("KHSX 01.12.pdf"))
        self.assertIn("Tải lên từ web", page)
        self.assertIn("theo ngày trong tên tệp", page)
        self.assertIn("· boss", page)
        self.assertIn(f'href="/office/plans/{first}"', page)
        self.assertIn(f'href="/office/plans/{second}"', page)

    def test_a_file_name_with_markup_is_shown_escaped(self):
        self.upload("employee", self.pdf(standard(customer="<b>ACME</b>")), "<i onmouseover=alert(1)>.pdf")
        with mock.patch("sys.stdout", new=io.StringIO()):
            self.loop.step()
        for url in ("/office/plans", "/office/plans/1"):
            page = self.clients["employee"].get(url).text
            self.assertNotIn("<i onmouseover", page)
            self.assertIn("&lt;i onmouseover=alert(1)&gt;.pdf", page)
        self.assertIn("&lt;b&gt;ACME&lt;/b&gt;", self.clients["employee"].get("/office/plans/1").text)

    def test_an_unknown_import_or_line_is_404(self):
        client = self.clients["employee"]
        self.assertEqual(client.get("/office/plans/99").status_code, 404)
        self.assertEqual(client.post("/office/plans/99/withdraw").status_code, 404)
        file_id = self.imported(RULE_LINES[9])
        self.assertEqual(client.post(f"/office/plans/{file_id}/lines/999/keep", data={"version": 1}).status_code, 404)
        other = self.imported(RULE_LINES[9], name="other.pdf")
        wrong_file = self.line(other)
        self.assertEqual(client.post(f"/office/plans/{file_id}/lines/{wrong_file['id']}/keep",
                                     data={"version": 1}).status_code, 404)

    def test_the_nav_has_kế_hoạch_for_office_users_and_marks_it_active_on_the_plan_pages(self):
        for role in ("employee", "boss", "admin"):
            page = self.clients[role].get("/office").text
            self.assertIn('href="/office/plans"', page, role)
            self.assertIn("Kế hoạch", page)
        plans = self.clients["employee"].get("/office/plans").text
        self.assertRegex(plans, r'href="/office/plans" class="office-nav__item is-active"')
        self.assertNotRegex(self.clients["employee"].get("/office").text, r'href="/office/plans" class="office-nav__item is-active"')


class KeepAndCorrect(PlanPageCase):
    def test_criterion_11_keep_appends_one_edit_with_user_time_and_old_target_and_bumps_the_version(self):
        file_id = self.imported(RULE_LINES[9])
        line = self.line(file_id)
        self.assertEqual((line["check_rule"], line["version"], self.target(line["id"])), (9, 1, None))
        res = self.keep("employee", file_id, line)
        self.assertEqual((res.status_code, res.headers["location"]), (303, f"/office/plans/{file_id}?done=keep#line-{line['id']}"))
        (edit,) = self.edits(line["id"])
        self.assertEqual((edit["action"], edit["value"], edit["old_target"], edit["user_id"]),
                         ("keep", None, None, self.ids["employee"]))
        self.assertTrue(re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{6}\+00:00", edit["at"]), edit["at"])
        self.assertEqual((self.line(file_id)["version"], self.target(line["id"])), (2, 60.0))

    def test_criterion_11_correct_appends_one_edit_and_13_5_with_a_comma_is_13_5(self):
        file_id = self.imported(RULE_LINES[9])
        line = self.line(file_id)
        self.assertEqual(self.correct("boss", file_id, line, "13,5").status_code, 303)
        (edit,) = self.edits(line["id"])
        self.assertEqual((edit["action"], edit["value"], edit["old_target"], edit["user_id"]),
                         ("correct", 13.5, None, self.ids["boss"]))
        self.assertEqual((self.line(file_id)["version"], self.target(line["id"])), (2, 13.5))
        self.assertEqual(self.correct("boss", file_id, self.line(file_id), "14.25").status_code, 303)
        self.assertEqual([(e["value"], e["old_target"]) for e in self.edits(line["id"])], [(13.5, None), (14.25, 13.5)])
        self.assertEqual(self.target(line["id"]), 14.25)

    def test_criterion_11_keep_after_a_correction_returns_the_printed_target(self):
        file_id = self.imported(RULE_LINES[9])
        line = self.line(file_id)
        self.correct("employee", file_id, line, "48,8")
        self.assertEqual(self.target(line["id"]), 48.8)
        self.keep("employee", file_id, self.line(file_id))
        self.assertEqual(self.target(line["id"]), 60.0)
        self.assertEqual([(e["action"], e["old_target"]) for e in self.edits(line["id"])],
                         [("correct", None), ("keep", 48.8)])
        self.assertEqual(self.line(file_id)["version"], 3)

    def test_criterion_11_a_stale_version_is_refused_and_nothing_changes(self):
        file_id = self.imported(RULE_LINES[9])
        line = self.line(file_id)
        self.assertEqual(self.keep("employee", file_id, line).status_code, 303)  # session one
        res = self.correct("employee2", file_id, line, "45")  # session two, still on version 1
        self.assertEqual(res.status_code, 409)
        self.assertIn("Dòng này vừa được sửa, hãy tải lại", res.text)
        self.assertEqual(len(self.edits()), 1)
        self.assertEqual((self.line(file_id)["version"], self.target(line["id"])), (2, 60.0))
        again = self.keep("employee2", file_id, line)
        self.assertEqual(again.status_code, 409)
        self.assertEqual(len(self.edits()), 1)

    def test_criterion_11_the_form_carries_the_current_version(self):
        file_id = self.imported(RULE_LINES[9])
        self.keep("employee", file_id, self.line(file_id))
        page = self.clients["employee2"].get(f"/office/plans/{file_id}").text
        self.assertRegex(page, r'name="version" value="2"')

    def test_criterion_11_keep_is_allowed_for_rules_6_to_9_and_refused_for_2_3_and_4(self):
        file_id = self.imported(*RULE_LINES.values())
        rules = {l["check_rule"]: l for l in self.conn.execute("SELECT * FROM plan_lines WHERE file_id = ?", (file_id,))}
        self.assertEqual(sorted(rules), [2, 3, 4, 6, 7, 8, 9])
        for rule in (6, 7, 8, 9):
            with self.subTest(rule):
                self.assertEqual(self.keep("employee", file_id, rules[rule]).status_code, 303)
                self.assertEqual(self.target(rules[rule]["id"]), rules[rule]["kl"])
        before = len(self.edits())
        for rule in (2, 3, 4):
            with self.subTest(rule):
                res = self.keep("employee", file_id, rules[rule])
                self.assertEqual(res.status_code, 422)
                self.assertIn("chưa đọc rõ", res.text)
                self.assertIsNone(self.target(rules[rule]["id"]))
        self.assertEqual(len(self.edits()), before)
        for rule in (2, 3, 4):  # a correction is allowed for every ask rule
            with self.subTest(f"correct {rule}"):
                self.assertEqual(self.correct("employee", file_id, rules[rule], "48,8").status_code, 303)
                self.assertEqual(self.target(rules[rule]["id"]), 48.8)

    def test_criterion_11_values_that_are_not_a_weight_are_refused_and_nothing_changes(self):
        file_id = self.imported(RULE_LINES[9])
        line = self.line(file_id)
        for value in ("0", "-1", "abc", "inf", "nan", "10001", "", " ", "1e3", "1,2,3", "13,5kg", "0,0", "+5"):
            with self.subTest(value):
                res = self.correct("employee", file_id, line, value)
                self.assertEqual(res.status_code, 422)
                self.assertIn("Số không hợp lệ", res.text)
        self.assertEqual((len(self.edits()), self.line(file_id)["version"]), (0, 1))

    def test_criterion_11_the_edges_of_the_allowed_range(self):
        file_id = self.imported(RULE_LINES[9], RULE_LINES[9])
        first, second = self.line(file_id, 1), self.line(file_id, 2)
        self.assertEqual(self.correct("employee", file_id, first, "10000").status_code, 303)
        self.assertEqual(self.correct("employee", file_id, second, "0,01").status_code, 303)
        self.assertEqual((self.target(first["id"]), self.target(second["id"])), (10000.0, 0.01))

    def test_criterion_11_a_line_that_is_ok_or_not_checked_cannot_be_edited(self):
        file_id = self.imported(standard(numbers=GOOD), "T2   Túi lớn 90 cm")
        for position in (1, 2):
            line = self.line(file_id, position)
            for res in (self.keep("employee", file_id, line), self.correct("employee", file_id, line, "50")):
                self.assertEqual(res.status_code, 422)
                self.assertIn("không cần xem lại", res.text)
        self.assertEqual(self.edits(), [])
        self.assertEqual(self.target(self.line(file_id)["id"]), 49.7)  # ok: the printed value is the target

    def test_criterion_11_two_edits_at_once_one_wins(self):
        file_id = self.imported(RULE_LINES[9])
        line = self.line(file_id)
        first = self.correct("employee", file_id, line, "50")
        second = self.correct("boss", file_id, line, "51")
        self.assertEqual((first.status_code, second.status_code), (303, 409))
        self.assertEqual([(e["value"], e["user_id"]) for e in self.edits()], [(50.0, self.ids["employee"])])


class Pages(PlanPageCase):
    def test_the_detail_page_lists_open_lines_first_then_handled_then_all_lines_with_pages(self):
        file_id = self.imported(
            standard(customer="OKCO", numbers=GOOD), RULE_LINES[9], standard(customer="ASKME", numbers=OFF),
            RULE_LINES[6], "T2   Túi lớn 90 cm", standard(customer="KEEPME", numbers=OFF),
            standard(customer="FIXME", numbers=OFF), standard(customer="OFFTOTAL", numbers=(*GOOD[:7], "9999")))
        by_customer = {l["customer"]: l for l in self.conn.execute("SELECT * FROM plan_lines WHERE file_id = ?", (file_id,))}
        self.keep("employee", file_id, by_customer["KEEPME"])
        self.correct("boss", file_id, by_customer["FIXME"], "48,8")
        page = self.clients["employee"].get(f"/office/plans/{file_id}").text
        for earlier, later in (("Cần xem lại (3)", "Đã xử lý (2)"), ("Đã xử lý (2)", "Tất cả dòng (8)")):
            self.assertLess(page.index(earlier), page.index(later))
        open_part = page[page.index("Cần xem lại (3)"):page.index("Đã xử lý (2)")]
        handled_part = page[page.index("Đã xử lý (2)"):page.index("Tất cả dòng")]
        self.assertIn("ASKME", open_part)
        self.assertNotIn("KEEPME", open_part)
        self.assertIn("in 60,0 kg, công thức ra 48,8 kg", open_part)
        self.assertIn("gấp đôi công thức, màng ống hoặc 2 lớp?", open_part)
        self.assertIn('Công thức: <span class="num">48,8 kg', open_part)
        self.assertIn("Giữ số in", open_part)
        self.assertIn("Lưu số sửa", open_part)
        self.assertIn("Đã giữ", handled_part)
        self.assertIn("Đã sửa: 48,8", handled_part)
        self.assertIn("bởi emp,", handled_part)
        self.assertIn("bởi boss,", handled_part)
        self.assertEqual(page.count("Tổng KL lệch"), 1)  # in the all-lines table only: that line is ok, so not open
        all_part = page[page.index("Tất cả dòng"):]
        self.assertIn("OFFTOTAL", all_part)
        self.assertIn("1.1", all_part)  # page.position
        self.assertIn("túi", all_part)
        self.assertEqual(self.clients["employee"].get(f"/office/plans/{file_id}?done=keep").text.count("Đã giữ số in."), 1)

    def test_the_detail_page_shows_the_reason_for_an_unreadable_line_and_only_the_correct_form(self):
        file_id = self.imported(RULE_LINES[2], RULE_LINES[3])
        page = self.clients["employee"].get(f"/office/plans/{file_id}").text
        self.assertIn("không đọc đủ cột", page)
        self.assertIn("dày ghi nhiều số", page)
        self.assertNotIn("Giữ số in", page)
        self.assertEqual(page.count("Lưu số sửa"), 2)

    def test_criterion_14_data_a_withdrawn_import_is_greyed_with_khôi_phục_for_admin_only(self):
        file_id = self.imported(RULE_LINES[9], name="withdrawn.pdf")
        self.assertEqual(self.clients["employee"].post(f"/office/plans/{file_id}/withdraw", follow_redirects=False)
                         .headers["location"], f"/office/plans/{file_id}")
        self.assertEqual(self.status(file_id), "withdrawn")
        row = self.conn.execute("SELECT withdrawn_from, withdrawn_by, withdrawn_at FROM plan_files").fetchone()
        self.assertEqual((row[0], row[1]), ("imported", self.ids["employee"]))
        self.assertIsNotNone(row[2])
        employee = self.clients["employee"].get(f"/office/plans/{file_id}").text
        admin = self.clients["admin"].get(f"/office/plans/{file_id}").text
        self.assertIn("plan--withdrawn", employee)
        self.assertIn("Tệp này đã gỡ bởi emp", employee)
        self.assertNotIn("Khôi phục", employee)
        self.assertIn("Khôi phục", admin)
        for page in (employee, admin):
            self.assertNotIn("Giữ số in", page)  # a withdrawn import's lines are read-only
            self.assertIn("in 60,0 kg", page)  # but stay visible
        listing = self.clients["admin"].get("/office/plans").text
        self.assertIn("plan-row--withdrawn", listing)
        self.assertIn("Khôi phục", listing)
        self.assertNotIn("Khôi phục", self.clients["boss"].get("/office/plans").text)
        self.assertEqual(self.clients["admin"].post(f"/office/plans/{file_id}/restore", follow_redirects=False).status_code, 303)
        self.assertEqual(self.status(file_id), "imported")
        self.assertIn("Giữ số in", self.clients["employee"].get(f"/office/plans/{file_id}").text)

    def test_f06_a_failed_import_shows_a_vietnamese_message_on_the_list_and_the_detail_and_the_raw_error_stays_in_the_database(self):
        self.upload("employee", b"%PDF-1.4\nthis is not a pdf at all", "broken.pdf")
        with mock.patch("sys.stdout", new=io.StringIO()), self.assertLogs("pypdf", level="WARNING"):
            self.loop.step()
        raw = self.conn.execute("SELECT error FROM plan_files").fetchone()[0]
        self.assertRegex(raw, r"^\w+Error: ")
        message = "Không đọc được tệp PDF (tệp hỏng hoặc không phải KHSX)"
        for url in ("/office/plans", "/office/plans/1"):
            with self.subTest(url):
                page = self.clients["employee"].get(url).text
                self.assertIn(message, page)
                self.assertIn("Thử lại", page)
                self.assertNotIn(raw, page)
                self.assertNotIn(raw.split(":")[0], page)
        self.clients["employee"].post("/office/plans/1/retry")
        self.assertNotIn(message, self.clients["employee"].get("/office/plans/1").text)

    def test_f08_a_withdrawn_import_refuses_keep_and_correct_even_from_a_form_loaded_before_the_withdrawal(self):
        file_id = self.imported(RULE_LINES[9])
        line = self.line(file_id)
        self.assertIn("Giữ số in", self.clients["employee"].get(f"/office/plans/{file_id}").text)  # the form is loaded
        self.assertEqual(self.clients["boss"].post(f"/office/plans/{file_id}/withdraw").status_code, 200)
        for name, res in (("keep", self.keep("employee", file_id, line)),
                          ("correct", self.correct("employee", file_id, line, "48,8"))):
            with self.subTest(name):
                self.assertEqual(res.status_code, 409)
                self.assertIn(plan_targets.FROZEN, res.text)
        self.assertEqual(self.edits(), [])
        self.assertEqual((self.line(file_id)["version"], self.target(line["id"])), (1, None))
        self.assertEqual(self.clients["admin"].get(f"/office/plans/{file_id}").text.count("Lưu số sửa"), 0)

    def test_f08_restore_unfreezes_the_lines(self):
        file_id = self.imported(RULE_LINES[9])
        line = self.line(file_id)
        self.clients["employee"].post(f"/office/plans/{file_id}/withdraw")
        self.assertEqual(self.keep("employee", file_id, line).status_code, 409)
        self.clients["admin"].post(f"/office/plans/{file_id}/restore")
        self.assertEqual(self.keep("employee", file_id, line).status_code, 303)
        self.assertEqual((len(self.edits()), self.target(line["id"])), (1, 60.0))
        again = self.line(file_id)
        self.clients["employee"].post(f"/office/plans/{file_id}/withdraw")
        self.assertEqual(self.correct("employee", file_id, again, "50").status_code, 409)
        self.clients["admin"].post(f"/office/plans/{file_id}/restore")
        self.assertEqual(self.correct("employee", file_id, again, "50").status_code, 303)
        self.assertEqual(self.target(line["id"]), 50.0)

    def test_an_account_named_by_an_import_or_an_edit_counts_as_used_so_it_cannot_be_deleted(self):
        from hasc.web.accounts import account_was_used

        uploader = create_user(self.conn, "ghost1", hash_password("pass"), role="employee", active=1)
        editor = create_user(self.conn, "ghost2", hash_password("pass"), role="employee", active=1)
        idle = create_user(self.conn, "ghost3", hash_password("pass"), role="employee", active=1)
        file_id = plan_store.store_file(self.conn, self.pdf(RULE_LINES[9]), "a.pdf", "web", uploader, T0)[0]
        plan_store.import_next(self.conn)
        line = self.line(file_id)
        plan_targets.keep_printed(self.conn, line["id"], line["version"], editor, T0)
        self.assertEqual([account_was_used(self.conn, u) for u in (uploader, editor, idle)], [True, True, False])

    def test_withdrawing_twice_changes_nothing_the_second_time(self):
        file_id = self.imported(RULE_LINES[9])
        self.clients["employee"].post(f"/office/plans/{file_id}/withdraw")
        self.clients["boss"].post(f"/office/plans/{file_id}/withdraw")
        row = self.conn.execute("SELECT withdrawn_by FROM plan_files").fetchone()
        self.assertEqual(row[0], self.ids["employee"])

    def test_a_withdrawn_import_does_not_feed_current_plan_line(self):
        file_id = self.imported(standard(numbers=GOOD))
        at = datetime(2030, 1, 1, tzinfo=UTC)
        self.assertIsNotNone(plan_targets.current_plan_line(self.conn, "ACME", 45, 1200, at, {}))
        self.clients["employee"].post(f"/office/plans/{file_id}/withdraw")
        self.assertIsNone(plan_targets.current_plan_line(self.conn, "ACME", 45, 1200, at, {}))


class EndToEnd(PlanPageCase):
    def test_slice_3_an_office_account_uploads_the_worker_imports_and_the_page_clears_what_needs_a_look(self):
        employee, boss, admin = (self.clients[r] for r in ("employee", "boss", "admin"))
        data = self.pdf(standard(customer="OKCO", numbers=GOOD), standard(customer="ASKME", numbers=OFF),
                        standard(customer="FIXME", numbers=OFF), RULE_LINES[2], "T2   Túi lớn 90 cm")
        self.assertEqual(self.upload("employee", data, "KHSX 11.12.pdf").status_code, 303)
        self.assertIn("Đã nhận", employee.get("/office/plans").text)
        with mock.patch("sys.stdout", new=io.StringIO()):
            self.loop.step()
        listing = employee.get("/office/plans").text
        self.assertRegex(re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", listing)), r"5 dòng ok 1 cần xem lại 3 đã xử lý 0 túi 1")
        detail_url = "/office/plans/1"
        page = employee.get(detail_url).text
        self.assertIn("ASKME", page[page.index("Cần xem lại (3)"):])
        self.assertIn("in 60,0 kg, công thức ra 48,8 kg", page)
        ask, fix, short = (self.conn.execute("SELECT * FROM plan_lines WHERE customer = ?", (c,)).fetchone()
                           for c in ("ASKME", "FIXME", "ACME"))
        self.assertEqual(self.keep("employee", 1, ask).status_code, 303)
        self.assertEqual(self.correct("boss", 1, fix, "48,8").status_code, 303)
        page = boss.get(detail_url).text
        self.assertIn("Cần xem lại (1)", page)
        self.assertIn("Đã xử lý (2)", page)
        self.assertIn("Đã giữ", page)
        self.assertIn("Đã sửa: 48,8", page)
        self.assertEqual(self.target(ask["id"]), 60.0)
        self.assertEqual(self.target(fix["id"]), 48.8)
        self.assertIsNone(self.target(short["id"]))  # the unreadable line still has no target
        self.assertEqual(boss.post(f"{detail_url}/withdraw", follow_redirects=False).status_code, 303)
        self.assertIn("plan--withdrawn", admin.get(detail_url).text)
        self.assertEqual(boss.post(f"{detail_url}/restore").status_code, 403)
        self.assertEqual(admin.post(f"{detail_url}/restore", follow_redirects=False).status_code, 303)
        self.assertEqual(self.status(1), "imported")
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM ai_calls").fetchone()[0], 0)
        self.assertEqual(len(self.edits()), 2)


if __name__ == "__main__":
    unittest.main()
