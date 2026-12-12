"""KHSX import, slice 2 (spec r4 R1-R5, R9; criteria 6-9, 12, 13): store, import, back-fill and the current line.

Plans are made up and built in code as generated workbooks. A file-backed database, a fake clock, a reader that fails on any use: no network
and no paid call.
"""
import io
import json
import os
import sqlite3
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from PIL import Image

from hasc import plan_store, plan_targets
from hasc.db import create_photo, create_read_job, create_sheet, create_user, get_connection
from hasc.plan_targets import Conflict, CurrentLine, current_plan_line
from hasc.plans import load_plans, machine_for
from hasc.web.security import hash_password
from hasc.worker import config
from hasc.worker.__main__ import Loop, main
from tests.plan_kit import KL_FORMULA, Formula, numbers, plan_xlsx, rewrite, song_sao, standard, workbook
from tests.test_plans import pdf_bytes

UTC = timezone.utc
T0 = datetime(2026, 12, 11, 3, 0, tzinfo=UTC)
VN = timezone(timedelta(hours=7))
GOOD = numbers()  # 49.7 kg fits the formula family
OFF = numbers(kl=60, total_kl=600)  # 60 kg against a formula of 48.8: rule 9
NOT_A_WORKBOOK = b"PK\x03\x04 this is not a workbook"


def vn(text):
    """A saved time written as dd/mm/yyyy hh:mm Vietnam time."""
    return datetime.strptime(text, "%d/%m/%Y %H:%M").replace(tzinfo=VN)


def plan_book(*lines, saved=None, tag="a", song_sao_lines=None, merges=None):
    """A plan workbook. `saved` is the time in docProps/core.xml; `tag` makes the bytes differ, as two plans do."""
    return plan_xlsx(*lines, saved=saved, tag=tag, song_sao_lines=song_sao_lines, merges=merges)


def jpeg():
    out = io.BytesIO()
    Image.new("RGB", (40, 20), "white").save(out, "JPEG")
    return out.getvalue()


class PlanDb(unittest.TestCase):
    """A file-backed database, one office user, and helpers to add and import plans."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.db_path = self.root / "hasc.db"
        self.conn = get_connection(self.db_path)
        self.addCleanup(self.conn.close)
        self.user_id = create_user(self.conn, "office", hash_password("pass"), role="employee", active=1)
        self.counter = 0

    def second_connection(self):
        conn = get_connection(self.db_path, auto_migrate=False)
        self.addCleanup(conn.close)
        return conn

    def add(self, content, name="KHSX.xlsx", source="web", now=T0):
        return plan_store.store_file(self.conn, content, name, source, self.user_id if source == "web" else None, now)[0]

    def import_plan(self, *lines, name="KHSX.xlsx", saved=None, now=T0, song_sao_lines=None, merges=None, rewrite=None):
        """Store a plan and import it; returns the file id. `rewrite` changes the workbook bytes before they are stored."""
        self.counter += 1
        book = plan_book(*lines, saved=saved, tag=str(self.counter), song_sao_lines=song_sao_lines, merges=merges)
        file_id = self.add(rewrite(book) if rewrite else book, name=name, now=now)
        self.assertTrue(plan_store.import_next(self.conn))
        return file_id

    def status(self, file_id):
        return self.conn.execute("SELECT status FROM plan_files WHERE id = ?", (file_id,)).fetchone()[0]

    def line_count(self, file_id=None):
        sql, args = ("SELECT COUNT(*) FROM plan_lines WHERE file_id = ?", (file_id,)) if file_id else \
            ("SELECT COUNT(*) FROM plan_lines", ())
        return self.conn.execute(sql, args).fetchone()[0]

    def queue_reads(self, count):
        ids = []
        for n in range(count):
            sheet = create_sheet(self.conn, form="BMMT01-2022/HASC", machine="T6", production_date="2026-12-10",
                                 shift=1, page_no=n + 1)
            path = self.root / f"photo{n}.jpg"
            path.write_bytes(jpeg())
            photo = create_photo(self.conn, sheet_id=sheet, path=str(path), sha256=f"photo{n}", uploaded_by=None)
            ids.append(create_read_job(self.conn, photo_id=photo))
        return ids


class Recorder:
    """A reader that notes what it was asked, and the plan statuses at that moment."""

    def __init__(self, conn, events):
        self.conn, self.events = conn, events
        self.cloud = self

    def turn(self, image):
        self.events.append("turn")
        return 0, {"cost": 0.0, "prompt_tokens": 0, "completion_tokens": 0}

    def read(self, path):
        statuses = [r[0] for r in self.conn.execute("SELECT status FROM plan_files ORDER BY id")]
        self.events.append(("read", tuple(statuses)))
        return {"layout": "form_a", "page": {}, "rows": [], "reader_name": "fake"}


class NoReader:
    """Any use of the reader is a failure: the plan import must make no AI call."""

    def __getattr__(self, name):
        raise AssertionError(f"the import used the reader: {name}")


class Import(PlanDb):
    def test_a_received_file_becomes_lines_with_counts_and_a_plan_time(self):
        file_id = self.import_plan(standard(), standard(numbers=OFF), ["Tổng cộng"], ["ghi chú"],
                                   saved=vn("11/12/2026 10:30"))
        row = self.conn.execute("SELECT * FROM plan_files WHERE id = ?", (file_id,)).fetchone()
        self.assertEqual((row["status"], row["lines_standard"], row["lines_song_sao"]), ("imported", 2, 0))
        self.assertEqual((row["lines_ok"], row["lines_ask"], row["lines_skipped"]), (1, 1, 2))
        self.assertEqual((row["plan_time"], row["plan_time_source"]), ("2026-12-11T03:30:00.000000+00:00", "saved"))
        self.assertGreaterEqual(row["import_seconds"], 0)
        lines = self.conn.execute("SELECT * FROM plan_lines WHERE file_id = ? ORDER BY id",
                                  (file_id,)).fetchall()
        self.assertEqual([(l["layout"], l["check_status"], l["check_rule"]) for l in lines],
                         [("standard", "ok", 5), ("standard", "ask", 9)])
        self.assertEqual([(l["sheet"], l["row"]) for l in lines], [("KHSX 12.26", 12), ("KHSX 12.26", 13)])
        self.assertEqual((lines[0]["kl_formula"], lines[1]["kl_formula"]), ("=SUM(G-1)*H*0.92*J*0.000001", None))
        self.assertEqual((lines[0]["thickness"], lines[0]["thickness_text"], lines[0]["kl"], lines[0]["kl_text"]),
                         (45, "45", 49.7, "49,7"))
        self.assertEqual((lines[0]["customer"], lines[0]["customer_key"], lines[0]["version"]), ("ACME", "acme", 1))
        self.assertEqual(lines[1]["check_reason"], "in 60 kg, công thức ra 48,8 kg")

    def test_a_song_sao_sheet_is_stored_with_its_sheet_row_and_formula(self):
        file_id = self.import_plan(standard(), song_sao_lines=[song_sao(), song_sao(machine="T3")])
        row = self.conn.execute("SELECT lines_standard, lines_song_sao, lines_ok FROM plan_files").fetchone()
        self.assertEqual(tuple(row), (1, 2, 3))
        lines = self.conn.execute("SELECT sheet, row, layout, machine, width, kl_formula FROM plan_lines "
                                  "WHERE file_id = ? AND layout = 'song_sao' ORDER BY id", (file_id,)).fetchall()
        self.assertEqual([tuple(l) for l in lines], [("khsx song sao", 12, "song_sao", "T6", 1000, "=G*I*0.93*N*0.000001"),
                                                     ("khsx song sao", 13, "song_sao", "T3", 1000, "=G*I*0.93*N*0.000001")])

    def test_a_workbook_that_excel_has_not_calculated_stores_rule_2_with_its_reason(self):
        self.import_plan(standard(numbers=numbers(kl=Formula("=SUM(G-1)*H*0.92*J*0.000001"))))
        line = self.conn.execute("SELECT kl, kl_text, kl_formula, check_status, check_rule, check_reason "
                                 "FROM plan_lines").fetchone()
        self.assertEqual(tuple(line), (None, None, "=SUM(G-1)*H*0.92*J*0.000001", "ask", 2, "tệp chưa được Excel tính lại"))

    def test_a_workbook_with_no_month_sheet_fails_with_the_reason_and_no_lines(self):
        file_id = self.add(workbook({"Ghi chú": {1: ["x"]}}))
        self.assertTrue(plan_store.import_next(self.conn))
        row = self.conn.execute("SELECT status, error FROM plan_files WHERE id = ?", (file_id,)).fetchone()
        self.assertEqual(tuple(row), ("failed", "PlanImportError: Không tìm thấy trang KHSX tháng"))
        self.assertEqual(self.line_count(), 0)

    def test_the_same_numbers_in_a_pdf_are_not_a_plan(self):
        file_id = self.add(b"%PDF-1.4 a plan from run A")
        self.assertTrue(plan_store.import_next(self.conn))
        self.assertEqual(self.status(file_id), "failed")

    def test_the_display_name_is_shown_only_never_a_layout_or_a_path(self):
        data = plan_book(standard(), tag="x")
        for name in ("KHSX SONG SAO 27.10.xlsx", "../../etc/passwd.xlsx", "a.xlsx"):
            self.add(data + b" " * len(name), name=name)  # the same workbook with trailing spaces: another hash
            self.assertTrue(plan_store.import_next(self.conn))
        layouts = self.conn.execute("SELECT DISTINCT layout FROM plan_lines").fetchall()
        self.assertEqual([tuple(r) for r in layouts], [("standard",)])
        self.assertEqual(self.line_count(), 3)
        self.assertEqual(sorted(p.name for p in self.root.iterdir() if p.suffix.lower() == ".xlsx"), [])

    def test_the_same_bytes_are_stored_once_whatever_the_source_and_name(self):
        data = plan_book(standard())
        first, created = plan_store.store_file(self.conn, data, "a.xlsx", "web", self.user_id, T0)
        again, created_again = plan_store.store_file(self.conn, data, "other.xlsx", "folder", None, T0)
        self.assertEqual((again, created, created_again), (first, True, False))
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM plan_files").fetchone()[0], 1)

    def test_a_corrupt_workbook_fails_with_its_error_and_no_lines_and_retry_puts_it_back(self):
        file_id = self.add(NOT_A_WORKBOOK)
        self.assertTrue(plan_store.import_next(self.conn))
        row = self.conn.execute("SELECT status, error FROM plan_files WHERE id = ?", (file_id,)).fetchone()
        self.assertEqual(row["status"], "failed")
        self.assertTrue(row["error"])
        self.assertEqual(self.line_count(), 0)
        self.assertTrue(plan_store.retry(self.conn, file_id))
        self.assertEqual(self.status(file_id), "received")
        self.assertFalse(plan_store.retry(self.conn, file_id))  # only a failed import can be retried

    def test_nothing_to_import_returns_false(self):
        self.assertFalse(plan_store.import_next(self.conn))

    def test_at_most_one_file_is_imported_per_call_oldest_first(self):
        first = self.add(plan_book(standard(), tag="1"))
        second = self.add(plan_book(standard(), tag="2"))
        plan_store.import_next(self.conn)
        self.assertEqual((self.status(first), self.status(second)), ("imported", "received"))

    def test_withdrawn_and_failed_files_are_not_claimed(self):
        withdrawn = self.add(plan_book(standard(), tag="1"))
        plan_store.withdraw(self.conn, withdrawn, self.user_id, T0)
        self.assertFalse(plan_store.import_next(self.conn))
        self.assertEqual(self.status(withdrawn), "withdrawn")

    def test_the_customer_key_is_the_name_as_written_folded_whatever_the_known_names_file_says(self):
        names = self.root / "names.json"
        names.write_text(json.dumps({"customers": {"VinFast": ["VINFAST", "Vin Fast"]}, "products": {}}),
                         encoding="utf-8")
        self.add(plan_book(standard(customer="Vin Fast"), standard(customer="VINFAST"), tag="n"))
        with mock.patch.dict(os.environ, {"HASC_KNOWN_NAMES": str(names)}):
            plan_store.import_next(self.conn)
        keys = [r[0] for r in self.conn.execute("SELECT customer_key FROM plan_lines ORDER BY id")]
        self.assertEqual(keys, ["vin fast", "vinfast"])


class CrashSafety(PlanDb):
    def test_criterion_6_an_exception_after_half_the_lines_leaves_no_lines_and_status_failed(self):
        file_id = self.add(plan_book(*[standard() for _ in range(6)]))
        real, calls = plan_store._insert_line, []

        def breaks_on_the_fourth(*args):
            calls.append(1)
            if len(calls) == 4:
                raise RuntimeError("disk trouble")
            return real(*args)

        with mock.patch.object(plan_store, "_insert_line", breaks_on_the_fourth):
            plan_store.import_next(self.conn)
        row = self.conn.execute("SELECT status, error FROM plan_files WHERE id = ?", (file_id,)).fetchone()
        self.assertEqual((len(calls), self.line_count(), row["status"]), (4, 0, "failed"))
        self.assertIn("disk trouble", row["error"])
        self.assertTrue(plan_store.retry(self.conn, file_id))
        plan_store.import_next(self.conn)
        self.assertEqual((self.status(file_id), self.line_count()), ("imported", 6))

    def test_criterion_6_a_row_left_importing_returns_to_received_at_worker_start_and_is_imported_once(self):
        file_id = self.add(plan_book(standard(), standard(numbers=OFF)))
        self.conn.execute("UPDATE plan_files SET status = 'importing' WHERE id = ?", (file_id,))
        self.conn.commit()
        self.assertFalse(plan_store.import_next(self.conn))  # an importing row is not claimed
        env = self.root / "worker.env"
        env.write_text("", encoding="utf-8")
        for start in (1, 2):
            with mock.patch.dict(os.environ, {"HASC_DB_PATH": str(self.db_path), config.ENV_VAR: str(env),
                                              "HASC_KNOWN_NAMES": ""}), redirect_stdout(io.StringIO()):
                main(["--once"], reader_factory=NoReader, photos_dir=self.root)
            self.assertEqual((self.status(file_id), self.line_count(file_id)), ("imported", 2), f"start {start}")

    def test_criterion_6_withdrawing_while_importing_leaves_it_withdrawn_with_no_lines(self):
        file_id = self.add(plan_book(standard(), standard()))
        other = self.second_connection()
        real = plan_store.plan_import.parse_workbook

        def withdrawn_during_the_parse(*args):
            parsed = real(*args)
            self.assertEqual(other.execute("SELECT status FROM plan_files").fetchone()[0], "importing")
            self.assertTrue(plan_store.withdraw(other, file_id, self.user_id, T0))
            return parsed

        with mock.patch.object(plan_store.plan_import, "parse_workbook", withdrawn_during_the_parse):
            self.assertTrue(plan_store.import_next(self.conn))
        row = self.conn.execute("SELECT status, withdrawn_from FROM plan_files").fetchone()
        self.assertEqual((row["status"], row["withdrawn_from"], self.line_count()), ("withdrawn", "importing", 0))
        self.assertTrue(plan_store.restore(self.conn, file_id))
        self.assertEqual(self.status(file_id), "received")
        plan_store.import_next(self.conn)
        self.assertEqual((self.status(file_id), self.line_count()), ("imported", 2))

    def test_criterion_6_a_failure_after_withdrawal_stays_withdrawn(self):
        file_id = self.add(plan_book(standard()))
        other = self.second_connection()

        def withdrawn_then_broken(*args):
            plan_store.withdraw(other, file_id, self.user_id, T0)
            raise ValueError("unreadable")

        with mock.patch.object(plan_store.plan_import, "parse_workbook", withdrawn_then_broken):
            plan_store.import_next(self.conn)
        self.assertEqual(self.status(file_id), "withdrawn")

    def test_withdraw_restore_cycle_returns_to_the_status_before(self):
        imported = self.import_plan(standard())
        failed = self.add(NOT_A_WORKBOOK)
        plan_store.import_next(self.conn)
        waiting = self.add(plan_book(standard(), tag="w"))
        for file_id, before in ((imported, "imported"), (failed, "failed"), (waiting, "received")):
            with self.subTest(before):
                self.assertTrue(plan_store.withdraw(self.conn, file_id, self.user_id, T0))
                row = self.conn.execute("SELECT * FROM plan_files WHERE id = ?", (file_id,)).fetchone()
                self.assertEqual((row["status"], row["withdrawn_from"], row["withdrawn_by"]),
                                 ("withdrawn", before, self.user_id))
                self.assertFalse(plan_store.withdraw(self.conn, file_id, self.user_id, T0))
                self.assertTrue(plan_store.restore(self.conn, file_id))
                self.assertEqual(self.status(file_id), before)
                self.assertFalse(plan_store.restore(self.conn, file_id))
        self.assertEqual(self.line_count(imported), 1)  # lines stayed through the withdrawal


class FolderBackfill(PlanDb):
    def setUp(self):
        super().setUp()
        self.folder = self.root / "plans"
        self.folder.mkdir()
        self.scan = plan_store.FolderScan()

    def put(self, name, data):
        (self.folder / name).write_bytes(data)

    def run_scan(self, minutes):
        return self.scan.run(self.conn, self.folder, T0 + timedelta(minutes=minutes))

    def test_criterion_7_a_stable_workbook_is_stored_on_the_second_scan(self):
        self.put("KHSX 12.11.xlsx", plan_book(standard()))
        self.assertEqual(self.run_scan(0), 0)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM plan_files").fetchone()[0], 0)
        self.assertEqual(self.run_scan(60), 1)
        row = self.conn.execute("SELECT * FROM plan_files").fetchone()
        self.assertEqual((row["display_name"], row["source"], row["status"], row["uploaded_by"], row["received_at"]),
                         ("KHSX 12.11.xlsx", "folder", "received", None, "2026-12-11T04:00:00.000000+00:00"))
        self.assertEqual(self.run_scan(120), 0)  # and not again

    def test_criterion_7_a_workbook_whose_size_changes_is_not_stored_until_two_scans_agree(self):
        self.put("a.xlsx", plan_book(standard(), tag="1"))
        self.run_scan(0)
        self.put("a.xlsx", plan_book(standard(), standard(), tag="2"))
        self.assertEqual(self.run_scan(60), 0)
        self.put("a.xlsx", plan_book(standard(), standard(), standard(), tag="3"))
        self.assertEqual(self.run_scan(120), 0)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM plan_files").fetchone()[0], 0)
        self.assertEqual(self.run_scan(180), 1)
        self.assertEqual(bytes(self.conn.execute("SELECT content FROM plan_files").fetchone()[0]),
                         (self.folder / "a.xlsx").read_bytes())

    def test_criterion_7_a_workbook_whose_bytes_match_a_web_upload_gives_no_second_row(self):
        data = plan_book(standard())
        web_id = self.add(data, name="uploaded.xlsx")
        self.put("same bytes.xlsx", data)
        self.run_scan(0)
        self.assertEqual(self.run_scan(60), 0)
        rows = self.conn.execute("SELECT id, source, display_name FROM plan_files").fetchall()
        self.assertEqual([tuple(r) for r in rows], [(web_id, "web", "uploaded.xlsx")])

    def test_criterion_7_the_folders_files_are_unchanged_by_scans_and_imports(self):
        self.put("a.xlsx", plan_book(standard()))
        self.put("notes.txt", b"hello")
        before = {p.name: (p.read_bytes(), p.stat().st_mtime_ns) for p in self.folder.iterdir()}
        self.run_scan(0)
        self.run_scan(60)
        plan_store.import_next(self.conn)
        after = {p.name: (p.read_bytes(), p.stat().st_mtime_ns) for p in self.folder.iterdir()}
        self.assertEqual(after, before)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM plan_files").fetchone()[0], 1)  # the .txt is no plan

    def test_criterion_7_xlsx_suffix_in_any_case_no_lock_files_no_other_types_and_no_subfolders(self):
        self.put("UPPER.XLSX", plan_book(standard(), tag="u"))
        self.put("~$KHSX 12.11.xlsx", b"\x05Mr Lock")  # what Excel leaves beside an open workbook
        self.put("old plan.pdf", b"%PDF-1.4 a plan from run A")
        self.put("plan.xls", plan_book(standard(), tag="xls"))
        self.put("plan.xlsx.tmp", plan_book(standard(), tag="tmp"))
        (self.folder / "sub.xlsx").mkdir()
        self.run_scan(0)
        self.assertEqual(self.run_scan(60), 1)
        self.assertEqual([r[0] for r in self.conn.execute("SELECT display_name FROM plan_files")], ["UPPER.XLSX"])

    def test_criterion_7_a_missing_or_unset_folder_stores_nothing(self):
        self.assertIsNone(self.scan.run(self.conn, None, T0))
        self.assertIsNone(self.scan.run(self.conn, self.root / "nowhere", T0))

    def test_n04_a_folder_missing_for_one_scan_is_forgotten_so_a_workbook_changed_in_place_is_stored_again(self):
        self.put("a.xlsx", plan_book(standard(), tag="old"))
        self.run_scan(0)
        self.assertEqual(self.run_scan(60), 1)
        path = self.folder / "a.xlsx"
        before = path.stat()
        away = self.root / "plans-away"
        self.folder.rename(away)
        self.assertIsNone(self.run_scan(120))
        new_bytes = plan_book(standard(), tag="new")
        self.assertEqual(len(new_bytes), before.st_size)
        with open(away / "a.xlsx", "r+b") as file:  # same inode, same size, same mtime
            file.write(new_bytes)
        os.utime(away / "a.xlsx", ns=(before.st_atime_ns, before.st_mtime_ns))
        away.rename(self.folder)
        after = path.stat()
        self.assertEqual((after.st_ino, after.st_size, after.st_mtime_ns), (before.st_ino, before.st_size, before.st_mtime_ns))
        self.assertEqual(self.run_scan(180), 0)
        self.assertEqual(self.run_scan(240), 1)
        stored = [bytes(row[0]) for row in self.conn.execute("SELECT content FROM plan_files ORDER BY id")]
        self.assertEqual(stored[-1], new_bytes)
        self.assertEqual(len(stored), 2)

    def test_n04_a_folder_that_cannot_be_listed_is_forgotten_and_the_error_still_surfaces(self):
        self.put("a.xlsx", plan_book(standard()))
        self.run_scan(0)
        self.assertEqual(self.run_scan(60), 1)
        with mock.patch.object(Path, "iterdir", side_effect=PermissionError("denied")):
            with self.assertRaises(PermissionError):
                self.run_scan(120)
        self.assertEqual((self.scan.previous, self.scan.handled), ({}, {}))

    def test_criterion_7_an_unset_plan_dir_logs_once_per_start_through_the_worker(self):
        env = self.root / "worker.env"
        env.write_text("", encoding="utf-8")
        clock = T0
        sleeps = []

        def sleep(seconds):
            nonlocal clock
            sleeps.append(seconds)
            clock += timedelta(hours=2)  # every scan is due again
            if len(sleeps) == 3:
                raise StopIteration

        out = io.StringIO()
        with mock.patch.dict(os.environ, {"HASC_DB_PATH": str(self.db_path), config.ENV_VAR: str(env),
                                          "HASC_KNOWN_NAMES": ""}), redirect_stdout(out):
            with self.assertRaises(StopIteration):
                main([], reader_factory=NoReader, photos_dir=self.root, clock=lambda: clock, sleep=sleep)
        self.assertEqual(out.getvalue().count("Plan folder not set or not found"), 1)
        self.assertEqual(len(sleeps), 3)


    def test_f04_a_path_that_disappears_is_forgotten_so_a_same_name_size_mtime_file_with_new_bytes_is_stored(self):
        self.put("a.xlsx", b"PK\x03\x04old")
        self.run_scan(0)
        self.assertEqual(self.run_scan(60), 1)
        before = (self.folder / "a.xlsx").stat()
        (self.folder / "a.xlsx").unlink()
        self.assertEqual(self.run_scan(120), 0)  # absent for one scan
        self.put("a.xlsx", b"PK\x03\x04new")  # same name, same size
        os.utime(self.folder / "a.xlsx", ns=(before.st_atime_ns, before.st_mtime_ns))  # same mtime
        self.assertEqual(self.run_scan(180), 0)  # seen once
        self.assertEqual(self.run_scan(240), 1)  # stable for two scans
        contents = sorted(bytes(r[0]) for r in self.conn.execute("SELECT content FROM plan_files"))
        self.assertEqual(contents, [b"PK\x03\x04new", b"PK\x03\x04old"])

    def test_f04_a_file_that_stays_put_is_stored_once(self):
        self.put("a.xlsx", b"PK\x03\x04old")
        self.run_scan(0)
        for minutes in (60, 120, 180):
            self.run_scan(minutes)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM plan_files").fetchone()[0], 1)

    def changing_while_read(self, replace):
        original = Path.read_bytes

        def read_bytes(path):
            if path.name == "a.xlsx" and replace:
                replace.pop()(path)
            return original(path)

        return mock.patch.object(Path, "read_bytes", read_bytes)

    def test_f07_bytes_that_change_between_stat_and_read_are_not_stored_that_scan_and_are_once_stable(self):
        self.put("a.xlsx", b"PK\x03\x04stable")
        self.run_scan(0)
        with self.changing_while_read([lambda path: path.write_bytes(b"PK\x03\x04partial-copy")]):
            self.assertEqual(self.run_scan(60), 0)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM plan_files").fetchone()[0], 0)
        self.assertEqual(self.run_scan(120), 1)  # the file now matches the last scan
        self.assertEqual(bytes(self.conn.execute("SELECT content FROM plan_files").fetchone()[0]), b"PK\x03\x04partial-copy")

    def test_f07_a_replacement_with_the_same_size_and_mtime_but_another_inode_is_not_stored_that_scan(self):
        self.put("a.xlsx", b"PK\x03\x04aaaa")
        self.run_scan(0)
        target = self.folder / "a.xlsx"
        mtime = target.stat().st_mtime_ns

        def swap(path):
            other = self.root / "swap.tmp"
            other.write_bytes(b"PK\x03\x04bbbb")
            os.utime(other, ns=(mtime, mtime))
            os.replace(other, path)

        with self.changing_while_read([swap]):
            self.assertEqual(self.run_scan(60), 0)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM plan_files").fetchone()[0], 0)
        self.assertEqual(self.run_scan(120), 1)
        self.assertEqual(bytes(self.conn.execute("SELECT content FROM plan_files").fetchone()[0]), b"PK\x03\x04bbbb")

    def test_f07_a_file_that_disappears_during_the_scan_is_skipped_without_an_error(self):
        self.put("a.xlsx", b"PK\x03\x04old")
        self.run_scan(0)
        original = Path.stat
        calls = []

        def stat(path, *args, **kwargs):
            if path.name == "a.xlsx":
                calls.append(1)
                if len(calls) == 2:  # is_file passed; the scan's own stat finds nothing
                    raise FileNotFoundError(str(path))
            return original(path, *args, **kwargs)

        with mock.patch.object(Path, "stat", stat):
            self.assertEqual(self.run_scan(60), 0)

    def test_f11_the_worker_log_names_no_file_not_even_when_a_scan_stores_or_fails(self):
        marker = "KHACH-HANG-ACME"
        self.put(f"{marker}.xlsx", plan_book(standard()))
        loop = Loop(self.conn, NoReader(), self.root, self.root, config.WorkerSettings(0, self.folder), lambda: T0)
        out = io.StringIO()
        with redirect_stdout(out), mock.patch("hasc.worker.__main__.run_pending", lambda *a, **k: 0):
            loop.step()
            loop.clock = lambda: T0 + timedelta(hours=1)
            loop.step()
            self.assertIn("1 new file(s) stored", out.getvalue())

            def broken(conn, plan_dir, now):
                raise FileNotFoundError(2, "No such file or directory", str(self.folder / f"{marker}.xlsx"))

            loop.folder.run = broken
            loop.clock = lambda: T0 + timedelta(hours=2)
            loop.step()
        self.assertIn("Plan folder scan failed: FileNotFoundError", out.getvalue())
        self.assertNotIn(marker, out.getvalue())
        self.assertNotIn(str(self.folder), out.getvalue())


class MachineLookup(PlanDb):
    def test_criterion_8_imports_in_every_status_do_not_change_machine_for(self):
        plans = self.root / "plans"
        plans.mkdir()
        (plans / "KHSX 12.11.pdf").write_bytes(pdf_bytes([
            "Ngay cap nhat: 11/12/2026 10:30", "T1   ACME   14.10   PE   thêm  45  1200   cuon",
            "T6   BETA   14.10   PE   thêm  40  900   cuon"]))
        shift = datetime(2026, 12, 12, 6, 0, tzinfo=timezone(timedelta(hours=7)))
        keys = [("ACME", 45, 1200), ("BETA", 40, 900), ("ONLYIMPORTED", 45, 1200), ("ACME", 40, 900)]

        def answers():
            names = {"customers": {}, "products": {}}
            loaded = load_plans(plans, names)
            return [machine_for(loaded, shift, *key) for key in keys]

        before = answers()
        self.assertEqual(before, ["T1", "T6", None, None])
        imported = self.import_plan(standard(machine="T3", customer="ONLYIMPORTED"),
                                    standard(machine="T3", customer="ACME", numbers=numbers(thickness=40, width=900)),
                                    saved=vn("12/12/2026 05:00"))
        self.assertEqual(self.status(imported), "imported")
        self.assertEqual(answers(), before)
        failed = self.add(NOT_A_WORKBOOK)
        plan_store.import_next(self.conn)
        withdrawn = self.import_plan(standard(machine="T6", customer="ACME"), saved=vn("12/12/2026 05:30"))
        plan_store.withdraw(self.conn, withdrawn, self.user_id, T0)
        received = self.add(plan_book(standard(machine="T6", customer="ACME"), tag="r"))
        importing = self.add(plan_book(standard(machine="T6", customer="ACME"), tag="i"))
        self.conn.execute("UPDATE plan_files SET status = 'importing' WHERE id = ?", (importing,))
        self.conn.commit()
        self.assertEqual({self.status(i) for i in (imported, failed, received, importing, withdrawn)},
                         {"imported", "failed", "received", "importing", "withdrawn"})
        self.assertEqual(answers(), before)

    def test_criterion_8_plans_py_imports_none_of_the_import_modules(self):
        from tests.test_import_boundaries import REPO_ROOT, extract_imports

        path = REPO_ROOT / "hasc" / "plans.py"
        names = extract_imports(path.read_text(encoding="utf-8"), path)
        self.assertEqual([n for n in names if "plan_" in n or n.startswith("hasc.db")], [])


class WorkerOrder(PlanDb):
    def loop(self, reader, gate_minutes=0, plan_dir=None):
        settings = config.WorkerSettings(gate_minutes, plan_dir)
        scratch = self.root / "scratch"
        scratch.mkdir(exist_ok=True)
        return Loop(self.conn, reader, scratch, self.root, settings, lambda: T0)

    def step(self, loop):
        with redirect_stdout(io.StringIO()):
            return loop.step()

    def test_criterion_9_one_loop_imports_the_plan_then_drains_the_three_reads(self):
        plan = self.add(plan_book(standard()))
        self.queue_reads(3)
        events = []
        loop = self.loop(Recorder(self.conn, events))
        self.assertTrue(self.step(loop))
        reads = [e for e in events if e != "turn"]
        self.assertEqual(reads, [("read", ("imported",))] * 3)  # the plan was imported before the first read
        self.assertEqual(self.status(plan), "imported")
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM read_jobs WHERE status = 'done'").fetchone()[0], 3)

    def test_criterion_9_two_received_plans_one_loop_imports_only_one(self):
        first = self.add(plan_book(standard(), tag="1"))
        second = self.add(plan_book(standard(), tag="2"))
        loop = self.loop(Recorder(self.conn, []))
        self.assertTrue(self.step(loop))
        self.assertEqual((self.status(first), self.status(second)), ("imported", "received"))
        self.assertTrue(self.step(loop))
        self.assertEqual((self.status(first), self.status(second)), ("imported", "imported"))
        self.assertFalse(self.step(loop))

    def test_criterion_9_the_gate_runs_first_when_due_then_the_scan_then_the_import_then_the_reads(self):
        folder = self.root / "plans"
        folder.mkdir()
        self.add(plan_book(standard(), tag="web"))
        self.queue_reads(1)
        events = []
        loop = self.loop(Recorder(self.conn, events), gate_minutes=5, plan_dir=folder)
        real_import = plan_store.import_next

        def gate(*args, **kwargs):
            events.append("gate")
            return {"gated": 0}

        def scan(conn, plan_dir, now):
            events.append("scan")
            return 0

        def import_next(conn):
            events.append("import")
            return real_import(conn)

        loop.folder.run = scan
        with mock.patch("hasc.worker.__main__.run_gate_batch", gate), \
                mock.patch("hasc.worker.__main__.plan_store.import_next", import_next):
            self.step(loop)
        self.assertEqual([e for e in events if e != "turn"],
                         ["gate", "scan", "import", ("read", ("imported",))])

    def test_criterion_9_the_gate_is_not_run_when_not_due(self):
        events = []
        loop = self.loop(Recorder(self.conn, events), gate_minutes=5)
        with mock.patch("hasc.worker.__main__.run_gate_batch", lambda *a, **k: events.append("gate") or {}):
            self.step(loop)
            self.step(loop)  # the same instant: not due again
        self.assertEqual(events.count("gate"), 1)

    def test_criterion_13_the_import_and_the_check_make_no_ai_call(self):
        self.add(plan_book(standard(), standard(numbers=OFF)))
        loop = self.loop(NoReader())
        self.assertTrue(self.step(loop))
        self.assertEqual(self.line_count(), 2)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM ai_calls").fetchone()[0], 0)


    CLAIM_FAULT = """CREATE TRIGGER claim_fault BEFORE UPDATE OF status ON plan_files WHEN NEW.status = 'importing'
        BEGIN SELECT RAISE(ABORT, 'plan claim fault'); END"""

    def test_f01_a_failing_plan_claim_still_lets_the_read_drain_run_in_the_same_step_and_the_next_loop_retries(self):
        plan = self.add(plan_book(standard()))
        self.queue_reads(2)
        self.conn.execute(self.CLAIM_FAULT)
        events = []
        loop = self.loop(Recorder(self.conn, events))
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertTrue(loop.step())
        self.assertEqual([e for e in events if e != "turn"], [("read", ("received",))] * 2)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM read_jobs WHERE status = 'done'").fetchone()[0], 2)
        self.assertIn("Plan import failed: IntegrityError\n", out.getvalue())
        self.assertNotIn("plan claim fault", out.getvalue())
        self.assertNotIn("KHSX.xlsx", out.getvalue())
        self.assertEqual(self.status(plan), "received")
        self.conn.execute("DROP TRIGGER claim_fault")
        self.assertTrue(self.step(loop))
        self.assertEqual(self.status(plan), "imported")

    def test_f01_a_failing_status_write_after_a_parse_error_puts_the_file_back_and_the_drain_runs(self):
        plan = self.add(plan_book(standard()))
        self.queue_reads(1)
        events = []
        loop = self.loop(Recorder(self.conn, events))
        out = io.StringIO()
        with redirect_stdout(out), mock.patch.object(plan_store.plan_import, "parse_workbook", side_effect=ValueError("x")), \
                mock.patch.object(plan_store, "_fail", side_effect=sqlite3.OperationalError("disk I/O error")):
            self.assertTrue(loop.step())
        self.assertEqual([e for e in events if e != "turn"], [("read", ("received",))])
        self.assertIn(f"Plan import failed: OperationalError (plan file {plan})\n", out.getvalue())
        self.assertNotIn("disk I/O error", out.getvalue())
        self.assertEqual(self.status(plan), "received")  # not stuck in importing
        self.assertTrue(self.step(loop))
        self.assertEqual(self.status(plan), "imported")

    def test_f01_with_no_plan_and_no_reads_a_failing_claim_ends_the_pass_so_once_does_not_spin(self):
        self.add(plan_book(standard()))
        self.conn.execute(self.CLAIM_FAULT)
        self.assertFalse(self.step(self.loop(Recorder(self.conn, []))))

    def test_n03_the_import_failure_log_has_the_exception_type_and_the_plan_file_id_and_no_message(self):
        plan = self.add(plan_book(standard()), name="SECRETCO KHSX.xlsx")
        loop = self.loop(Recorder(self.conn, []))

        def claim_then_fail(conn):
            plan_store.claim_next(conn)
            raise OSError("[Errno 13] Permission denied: '/srv/plans/SECRETCO KHSX.xlsx'")

        out = io.StringIO()
        with redirect_stdout(out), mock.patch("hasc.worker.__main__.plan_store.import_next", claim_then_fail):
            loop.step()
        self.assertIn(f"Plan import failed: OSError (plan file {plan})\n", out.getvalue())
        for leaked in ("SECRETCO", "/srv/plans", "Errno", "Permission denied"):
            self.assertNotIn(leaked, out.getvalue())
        self.assertEqual(self.status(plan), "received")

    BLOCK_BOTH = """CREATE TRIGGER block_both BEFORE UPDATE OF status ON plan_files
        WHEN NEW.status IN ('failed', 'received') BEGIN SELECT RAISE(ABORT, 'both writes blocked'); END"""

    def test_n06_a_failed_status_write_and_a_failed_reset_leave_the_file_importing_until_the_next_healthy_step(self):
        plan = self.add(plan_book(standard()))
        self.queue_reads(1)
        events = []
        loop = self.loop(Recorder(self.conn, events))
        self.conn.execute(self.BLOCK_BOTH)
        with redirect_stdout(io.StringIO()), mock.patch.object(plan_store.plan_import, "parse_workbook", side_effect=ValueError("x")):
            self.assertTrue(loop.step())
            self.assertEqual(self.status(plan), "importing")  # neither write got through
            self.assertFalse(loop.step())  # a second blocked step: the reset fails again, nothing is lost
        self.assertEqual(self.status(plan), "importing")
        self.assertEqual([e for e in events if e != "turn"], [("read", ("importing",))])  # the drain ran regardless
        self.conn.execute("DROP TRIGGER block_both")
        self.assertTrue(self.step(loop))
        self.assertEqual(self.status(plan), "imported")
        self.assertEqual(self.line_count(plan), 1)

    def test_n06_a_withdrawn_file_is_not_touched_by_the_reset_that_follows_a_failed_one(self):
        stuck, withdrawn = self.add(plan_book(standard(), tag="1")), self.add(plan_book(standard(), tag="2"))
        plan_store.withdraw(self.conn, withdrawn, self.user_id, T0)
        loop = self.loop(Recorder(self.conn, []))
        loop.reset_due = True
        self.assertTrue(self.step(loop))
        self.assertEqual((self.status(stuck), self.status(withdrawn)), ("imported", "withdrawn"))
        self.assertFalse(loop.reset_due)


class EndToEnd(PlanDb):
    def test_slice_2_a_stored_row_and_a_folder_file_go_through_the_real_worker_loop_to_plan_lines(self):
        folder = self.root / "plans"
        folder.mkdir()
        (folder / "KHSX 12.11.xlsx").write_bytes(plan_book(standard(), standard(numbers=OFF), tag="folder",
                                                         saved=vn("11/12/2026 10:30")))
        uploaded = self.add(plan_book(standard(customer="UPLOADED"), tag="web"), name="web.xlsx")
        env = self.root / "worker.env"
        env.write_text(f"HASC_PLAN_DIR={folder}\n", encoding="utf-8")
        clock, sleeps = T0, []

        def sleep(seconds):
            nonlocal clock
            sleeps.append(seconds)
            clock += timedelta(hours=1)
            if len(sleeps) == 2:
                raise StopIteration

        out = io.StringIO()
        with mock.patch.dict(os.environ, {"HASC_DB_PATH": str(self.db_path), config.ENV_VAR: str(env),
                                          "HASC_KNOWN_NAMES": ""}), redirect_stdout(out):
            with self.assertRaises(StopIteration):
                main([], reader_factory=NoReader, photos_dir=self.root, clock=lambda: clock, sleep=sleep)
        rows = self.conn.execute("SELECT id, source, status, lines_standard, plan_time_source FROM plan_files ORDER BY id")
        self.assertEqual([tuple(r) for r in rows], [(uploaded, "web", "imported", 1, "received"),
                                                    (2, "folder", "imported", 2, "saved")])
        self.assertEqual(self.line_count(uploaded), 1)
        self.assertEqual(self.line_count(2), 2)
        self.assertIn("Plan folder: 1 new file(s) stored", out.getvalue())
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM ai_calls").fetchone()[0], 0)


class CurrentLineCases(PlanDb):
    """Criterion 12."""

    AT = datetime(2026, 12, 20, tzinfo=UTC)

    def current(self, customer="ACME", thickness=45, width=1200, at=None, aliases=None):
        return current_plan_line(self.conn, customer, thickness, width, at or self.AT,
                                 aliases if aliases is not None else {})

    def target(self, **kw):
        found = self.current(**kw)
        return found.target if isinstance(found, CurrentLine) else found

    def test_criterion_12_the_second_row_of_a_merged_customer_is_found_by_that_customer(self):
        file_id = self.import_plan(
            standard(numbers=GOOD),
            standard(machine="T2", customer=None, numbers=numbers(thickness=50, width=1000, kl=Formula(KL_FORMULA, 45.3))),
            merges={"KHSX 12.26": ["B12:B13"]})
        found = self.current(thickness=50, width=1000)
        self.assertEqual((found.file_id, found.sheet, found.row, found.target), (file_id, "KHSX 12.26", 13, 45.3))
        self.assertEqual(self.current(thickness=45, width=1200).row, 12)

    def test_criterion_12_a_song_sao_row_whose_thickness_is_in_the_row_above_is_found_by_it(self):
        self.import_plan(standard(), merges={"khsx song sao": ["B12:B13"]}, song_sao_lines=[
            song_sao(customer="ACME", numbers=(70, 1000, 1, 1000, 2, Formula("=G12*I12*0.93*N12*0.000001", 65.1), 130.2)),
            song_sao(machine="T7", customer=None, numbers=(None, 800, 1, 1000, 2, Formula("=G12*I13*0.93*N13*0.000001", 52.08), 104.16))])
        found = self.current(thickness=70, width=800)
        self.assertEqual((found.sheet, found.row, found.target), ("khsx song sao", 13, 52.08))

    def test_r3_02_a_save_time_under_another_xml_prefix_still_orders_the_versions(self):
        newer = self.import_plan(standard(numbers=numbers(kl=49.9, total_kl=499)), saved=vn("05/12/2026 08:00"))
        older = self.import_plan(standard(numbers=GOOD), saved=vn("01/12/2026 08:00"), now=T0 + timedelta(hours=1),
                                 rewrite=lambda book: rewrite(book, "docProps/core.xml",
                                                              lambda xml: xml.replace("dcterms:", "d:").replace("xmlns:dcterms", "xmlns:d")))
        self.assertEqual(self.conn.execute("SELECT plan_time_source FROM plan_files WHERE id = ?", (older,)).fetchone()[0],
                         "saved")
        found = self.current()
        self.assertEqual((found.file_id, found.target), (newer, 49.9))

    def test_r3_01_a_foreign_sheet_a_string_or_a_range_never_replaces_the_target_of_another_row(self):
        held = self.import_plan(standard(numbers=numbers(thickness=70, width=1000, kl=Formula(KL_FORMULA, 64.4))),
                                saved=vn("01/12/2026 08:00"))
        formulas = ("=Đơ!G12*I13*0.93*N13*0.000001", '=LEN("G12")*I13*0.93*N13*0.000001',
                    "=SUM(G12:G13)*I13*0.93*N13*0.000001")
        for number, formula in enumerate(formulas):
            with self.subTest(formula):
                self.import_plan(standard(), saved=vn(f"0{2 + number}/12/2026 08:00"), song_sao_lines=[
                    song_sao(customer="ACME", numbers=(70, 800, 1, 1000, 2, Formula("=G12*I12*0.93*N12*0.000001", 52.08), 104.16)),
                    song_sao(machine="T7", customer="ACME", numbers=(35, 1000, 1, 1000, 2, Formula(formula, 65.1), 130.2))])
                found = self.current(thickness=70, width=1000)
                self.assertEqual((found.file_id, found.target), (held, 64.4))

    def test_r4_01_a_whole_row_or_whole_column_range_never_replaces_the_target_of_another_row(self):
        held = self.import_plan(standard(numbers=numbers(thickness=70, width=1000, kl=Formula(KL_FORMULA, 64.4))),
                                saved=vn("01/12/2026 08:00"))
        formulas = ("=G12*0+65.1+0*SUM(10:10)", "=G12*0+65.1+0*SUM($10:$12)", "=G12*0+65.1+0*SUM(G:G)",
                    "=G12*0+65.1+0*SUM(G10:G10)")
        for number, formula in enumerate(formulas):
            with self.subTest(formula):
                self.import_plan(standard(), saved=vn(f"0{2 + number}/12/2026 08:00"), song_sao_lines=[
                    song_sao(customer="ACME", numbers=(70, 800, 1, 1000, 2, Formula("=G12*I12*0.93*N12*0.000001", 52.08), 104.16)),
                    song_sao(machine="T7", customer="ACME", numbers=(35, 1000, 1, 1000, 2, Formula(formula, 65.1), 130.2))])
                found = self.current(thickness=70, width=1000)
                self.assertEqual((found.file_id, found.target), (held, 64.4))

    def test_criterion_12_the_newest_plan_time_wins_per_key(self):
        self.import_plan(standard(numbers=GOOD), saved=vn("01/12/2026 08:00"))
        newer = self.import_plan(standard(numbers=numbers(kl=49.9, total_kl=499)),
                                 saved=vn("05/12/2026 08:00"))
        found = self.current()
        self.assertEqual((found.file_id, found.target), (newer, 49.9))
        self.import_plan(standard(numbers=numbers(kl=50.0, total_kl=500)),
                         saved=vn("03/12/2026 08:00"))  # received later but planned earlier
        self.assertEqual(self.current().file_id, newer)

    def test_criterion_12_equal_plan_times_the_later_received_wins(self):
        self.import_plan(standard(numbers=GOOD), saved=vn("05/12/2026 08:00"), now=T0)
        later = self.import_plan(standard(numbers=numbers(kl=49.9, total_kl=499)),
                                 saved=vn("05/12/2026 08:00"), now=T0 + timedelta(hours=1))
        self.assertEqual(self.current().file_id, later)
        same_second = self.import_plan(standard(numbers=numbers(kl=49.8, total_kl=498)),
                                       saved=vn("05/12/2026 08:00"), now=T0 + timedelta(hours=1))
        self.assertEqual(self.current().file_id, same_second)  # then the higher id

    def test_criterion_12_a_key_only_an_older_file_has_still_answers(self):
        old = self.import_plan(standard(numbers=GOOD), standard(customer="OTHER", numbers=GOOD), saved=vn("01/12/2026 08:00"))
        self.import_plan(standard(customer="OTHER", numbers=GOOD), saved=vn("09/12/2026 08:00"))
        self.assertEqual(self.current().file_id, old)
        self.assertEqual(self.current(customer="OTHER").file_id, old + 1)

    def test_criterion_12_withdrawn_files_are_ignored_and_a_restore_brings_them_back(self):
        old = self.import_plan(standard(numbers=GOOD), saved=vn("01/12/2026 08:00"))
        new = self.import_plan(standard(numbers=OFF), saved=vn("05/12/2026 08:00"))
        plan_store.withdraw(self.conn, new, self.user_id, T0)
        self.assertEqual(self.current().file_id, old)
        plan_store.withdraw(self.conn, old, self.user_id, T0)
        self.assertIsNone(self.current())
        plan_store.restore(self.conn, new)
        self.assertEqual(self.current().file_id, new)

    def test_criterion_12_a_plan_time_at_or_after_at_is_ignored(self):
        old = self.import_plan(standard(numbers=GOOD), saved=vn("01/12/2026 08:00"))
        new = self.import_plan(standard(numbers=OFF), saved=vn("05/12/2026 08:00"))
        five = datetime(2026, 12, 5, 8, 0, tzinfo=timezone(timedelta(hours=7)))
        self.assertEqual(self.current(at=five).file_id, old)  # exactly the plan time: not before
        self.assertEqual(self.current(at=five + timedelta(minutes=1)).file_id, new)
        self.assertIsNone(self.current(at=datetime(2026, 11, 1, tzinfo=UTC)))
        self.assertEqual(self.current(at=datetime(2026, 12, 6)).file_id, new)  # a naive time counts as UTC

    def test_criterion_12_two_lines_with_different_targets_conflict_equal_targets_give_the_first(self):
        file_id = self.import_plan(standard(numbers=GOOD), standard(numbers=numbers(kl=49.9, total_kl=499)),
                                   saved=vn("05/12/2026 08:00"))
        found = self.current()
        ids = [r[0] for r in self.conn.execute("SELECT id FROM plan_lines ORDER BY id")]
        self.assertEqual(found, Conflict(file_id, tuple(ids)))
        second = self.import_plan(standard(numbers=GOOD), standard(numbers=GOOD), saved=vn("06/12/2026 08:00"))
        found = self.current()
        self.assertIsInstance(found, CurrentLine)
        self.assertEqual((found.file_id, found.sheet, found.row, found.target), (second, "KHSX 12.26", 12, 49.7))
        self.assertEqual(found.version, 1)

    def test_criterion_12_an_open_ask_line_gives_target_none_and_an_edit_gives_a_target(self):
        self.import_plan(standard(numbers=OFF), saved=vn("05/12/2026 08:00"))
        found = self.current()
        self.assertIsInstance(found, CurrentLine)
        self.assertIsNone(found.target)
        plan_targets.keep_printed(self.conn, found.line_id, found.version, self.user_id, T0)
        self.assertEqual(self.current().target, 60.0)
        again = self.current()
        plan_targets.correct(self.conn, again.line_id, again.version, self.user_id, T0, "48,8")
        self.assertEqual(self.current().target, 48.8)

    def test_criterion_12_two_ask_lines_with_no_target_conflict(self):
        file_id = self.import_plan(standard(numbers=OFF), standard(numbers=OFF), saved=vn("05/12/2026 08:00"))
        self.assertIsInstance(self.current(), Conflict)
        self.assertEqual(self.current().file_id, file_id)

    def test_criterion_12_aliases_from_the_known_names_map_match(self):
        names = self.root / "names.json"
        names.write_text(json.dumps({"customers": {"VinFast": ["VINFAST", "Vin Fast"]}, "products": {}}),
                         encoding="utf-8")
        with mock.patch.dict(os.environ, {"HASC_KNOWN_NAMES": str(names)}):
            self.import_plan(standard(customer="Vin Fast", numbers=GOOD), saved=vn("05/12/2026 08:00"))
            for written in ("VINFAST", "vinfast", "Vin  Fast", "VinFast"):
                with self.subTest(written):
                    self.assertEqual(current_plan_line(self.conn, written, 45, 1200, self.AT).target, 49.7)
            self.assertIsNone(current_plan_line(self.conn, "Other", 45, 1200, self.AT))
        self.assertEqual(self.current(customer="vin fast", aliases={"vin fast": "VinFast"}).target, 49.7)

    def test_criterion_12_a_null_customer_or_number_never_matches(self):
        self.import_plan(standard(customer=None, numbers=GOOD), standard(numbers=GOOD), saved=vn("05/12/2026 08:00"))
        for customer in (None, "", "   "):
            self.assertIsNone(self.current(customer=customer))
        self.assertIsNone(self.current(thickness=None))
        self.assertIsNone(self.current(width=None))
        self.assertIsNotNone(self.current())

    def test_criterion_12_a_line_with_an_unreadable_operand_never_matches_and_a_song_sao_line_does(self):
        self.import_plan(standard(numbers=numbers(width="khổ ?")), standard(customer="SONG"),
                         song_sao_lines=[song_sao(customer="SONG2", numbers=(30, 1000, 1, 1000, 2, 27.5, 55))],
                         saved=vn("05/12/2026 08:00"))
        self.assertIsNone(self.current(width=None))
        self.assertIsNone(self.current())  # ACME's only line has no readable width
        self.assertEqual(self.current(customer="SONG2", thickness=30, width=1000).target, 27.5)

    def test_criterion_12_plan_time_source_saved_or_received_and_the_name_never_counts(self):
        saved = self.import_plan(standard(), name="KHSX 01.01.xlsx", saved=vn("05/12/2026 08:00"))
        named = self.import_plan(standard(), name="KHSX 12.11.xlsx")  # no saved time: not the date in the name
        received = self.import_plan(standard(), name="abc.xlsx", now=datetime(2026, 12, 11, 3, 0, tzinfo=UTC))
        rows = {r["id"]: (r["plan_time"], r["plan_time_source"])
                for r in self.conn.execute("SELECT id, plan_time, plan_time_source FROM plan_files")}
        self.assertEqual(rows[saved], ("2026-12-05T01:00:00.000000+00:00", "saved"))
        self.assertEqual(rows[named], ("2026-12-11T03:00:00.000000+00:00", "received"))
        self.assertEqual(rows[received], ("2026-12-11T03:00:00.000000+00:00", "received"))


    def test_f02_a_lookup_between_two_receipts_a_fraction_of_a_second_apart_returns_the_earlier_file(self):
        first = self.import_plan(standard(numbers=GOOD), now=T0 + timedelta(milliseconds=100))
        second = self.import_plan(standard(numbers=numbers(kl=49.9, total_kl=499)),
                                  now=T0 + timedelta(milliseconds=900))
        rows = self.conn.execute("SELECT received_at, plan_time FROM plan_files ORDER BY id").fetchall()
        self.assertEqual([tuple(r) for r in rows], [("2026-12-11T03:00:00.100000+00:00",) * 2,
                                                    ("2026-12-11T03:00:00.900000+00:00",) * 2])
        found = self.current(at=T0 + timedelta(milliseconds=500))
        self.assertEqual((found.file_id, found.target), (first, 49.7))
        self.assertEqual(self.current(at=T0 + timedelta(seconds=1)).file_id, second)
        self.assertIsNone(self.current(at=T0 + timedelta(milliseconds=50)))

    def test_f02_two_files_received_in_the_same_second_tie_on_the_exact_microsecond(self):
        self.import_plan(standard(numbers=GOOD), saved=vn("05/12/2026 08:00"), now=T0 + timedelta(milliseconds=100))
        later = self.import_plan(standard(numbers=numbers(kl=49.9, total_kl=499)),
                                 saved=vn("05/12/2026 08:00"), now=T0 + timedelta(milliseconds=900))
        self.assertEqual(self.current().file_id, later)

    def test_f09_an_alias_added_after_the_import_finds_the_newest_files_target(self):
        older = self.import_plan(standard(customer="ACME", numbers=GOOD), saved=vn("01/12/2026 08:00"))
        newer = self.import_plan(standard(customer="ALT", numbers=numbers(kl=51, total_kl=510)),
                                 saved=vn("05/12/2026 08:00"))
        self.assertEqual(self.current(customer="ALT", aliases={}).file_id, newer)
        self.assertEqual(self.current(customer="ACME", aliases={}).file_id, older)  # no alias yet: two customers
        aliases = {"alt": "ACME", "acme": "ACME"}
        for written in ("ALT", "alt", "ACME", "Acme"):
            with self.subTest(written):
                found = self.current(customer=written, aliases=aliases)
                self.assertEqual((found.file_id, found.target), (newer, 51))

    def test_f09_removing_an_alias_after_the_import_separates_the_spellings_again(self):
        older = self.import_plan(standard(customer="ACME", numbers=GOOD), saved=vn("01/12/2026 08:00"))
        newer = self.import_plan(standard(customer="ALT", numbers=numbers(kl=51, total_kl=510)),
                                 saved=vn("05/12/2026 08:00"))
        self.assertEqual(self.current(customer="ALT", aliases={"alt": "ACME", "acme": "ACME"}).file_id, newer)
        self.assertEqual(self.current(customer="ALT", aliases={}).file_id, newer)
        self.assertEqual(self.current(customer="ACME", aliases={}).file_id, older)

    def test_f09_the_alias_map_is_read_at_lookup_time_not_at_import_time(self):
        names = self.root / "names.json"
        names.write_text(json.dumps({"customers": {"ACME": ["ALT"]}, "products": {}}), encoding="utf-8")
        with mock.patch.dict(os.environ, {"HASC_KNOWN_NAMES": ""}):
            self.import_plan(standard(customer="ACME", numbers=GOOD), saved=vn("01/12/2026 08:00"))
            newer = self.import_plan(standard(customer="ALT", numbers=numbers(kl=51, total_kl=510)),
                                     saved=vn("05/12/2026 08:00"))
        with mock.patch.dict(os.environ, {"HASC_KNOWN_NAMES": str(names)}):
            self.assertEqual(current_plan_line(self.conn, "ALT", 45, 1200, self.AT).file_id, newer)
            self.assertEqual(current_plan_line(self.conn, "acme", 45, 1200, self.AT).file_id, newer)


if __name__ == "__main__":
    unittest.main()
