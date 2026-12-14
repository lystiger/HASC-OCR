"""Weight check, slice 1: transactions, crashes and failure isolation (spec K11, K12, K14 d; acceptance 6, 7, 9, 12).

Two real connections to one file-backed database, a connection that dies at a chosen statement or commit, and a worker
that keeps reading when a check fails. A fake clock and a fake reader: no network and no paid call.
"""
import io
import threading
import unittest
from datetime import timedelta
from unittest import mock

from PIL import Image

from hasc import weight_check, weight_runner
from hasc.db import create_photo, create_read_job, create_sheet, create_user, get_read_job_by_id, get_sheet_by_id
from hasc.excel.correction import normalise
from hasc.excel.page import COLUMNS
from hasc.web.corrections import apply_values
from hasc.web.review import review_table
from hasc.worker import jobs
from hasc.worker.__main__ import Loop
from hasc.worker.config import WorkerSettings
from tests.test_worker import FakeReader, result, row
from tests.weight_kit import NOW, SENT, WeightDb


class Crash(BaseException):
    """A process killed: nothing after it runs, and a BaseException is not caught by `except Exception`."""


class DyingConnection:
    """A connection that dies at the first statement starting with `before` or at the finalizing commit, before or
    after SQLite commits it. Everything else goes to the real connection."""

    def __init__(self, conn, before=None, commit=None):
        self.real, self.before, self.commit_mode, self.dead = conn, before, commit, False

    def execute(self, sql, *args):
        if self.before and sql.lstrip().startswith(self.before):
            self.dead = True
            raise Crash(sql[:30])
        return self.real.execute(sql, *args)

    def commit(self):
        if self.commit_mode == "before":
            raise Crash("before commit")
        self.real.commit()
        if self.commit_mode == "after":
            raise Crash("after commit")

    def __getattr__(self, name):
        return getattr(self.real, name)

    def __enter__(self):
        return self.real.__enter__()

    def __exit__(self, *exc):
        return self.real.__exit__(*exc)


def save_values(conn, sheet_id, changes):
    """What the review screen posts: every row's displayed values, with `changes` {row index: {field: value}}."""
    rows = review_table(conn, sheet_id)["rows"]
    keys = [r["row_key"] for r in rows]
    values = []
    for index, r in enumerate(rows):
        shown = {c["field"]: c["value"] for c in r["cells"]}
        shown.update(changes.get(index, {}))
        values.append({field: normalise(field, shown.get(field) or None) for _, _, field in COLUMNS})
    return keys, values


class Locks(WeightDb):
    """Acceptance 6 (K11): a check and an apply_values save, both lock orders."""

    def setUp(self):
        super().setUp()
        self.user = create_user(self.conn, "office", "x", "employee")
        self.plan({"kl": 49.7})
        self.sheet_id, (self.row_id,) = self.sheet({"net_kg": "49.7"})
        self.saver = self.connect(check_same_thread=False)
        self.checker = self.connect(check_same_thread=False)

    def save(self, net):
        sheet = get_sheet_by_id(self.saver, self.sheet_id)
        keys, values = save_values(self.saver, self.sheet_id, {0: {"net_kg": net}})
        return apply_values(self.saver, sheet, {"id": self.user}, sheet["version"], keys, values, finish=False,
                            action="web_save")

    def net(self):
        return self.conn.execute("SELECT value FROM cells WHERE row_id = ? AND field = 'net_kg'", (self.row_id,)).fetchone()[0]

    def test_a6_a_check_in_progress_makes_the_save_wait_and_neither_loses_its_write(self):
        inside, release, real = threading.Event(), threading.Event(), weight_check.compute

        def slow(record):
            inside.set()
            release.wait(10)
            return real(record)

        saver_started = threading.Event()
        self.saver.set_trace_callback(lambda sql: saver_started.set() if sql.lstrip().startswith("UPDATE sheets SET version") else None)
        outcome = {}
        with mock.patch.object(weight_check, "compute", slow):
            check = threading.Thread(target=lambda: outcome.update(check=self.check(self.sheet_id, conn=self.checker)))
            check.start()
            self.assertTrue(inside.wait(10))  # the check holds the write lock
            save = threading.Thread(target=lambda: outcome.update(save=self.save("40")))
            save.start()
            self.assertTrue(saver_started.wait(10))
            save.join(0.3)
            self.assertTrue(save.is_alive(), "the save should wait for the check's lock")
            release.set()
            check.join(10)
            save.join(10)
        self.assertEqual(outcome["check"].written, 1)
        self.assertEqual(outcome["save"]["changed"], 1)
        self.assertEqual(self.net(), "40")
        self.assertEqual(self.drain().written, 1)  # the save queued its recheck; the worker's pass writes it
        checks = self.checks(self.row_id)
        self.assertEqual([c["net_kg"] for c in checks], [49.7, 40.0])  # the old check, then the save's own
        self.assertEqual([c["status"] for c in checks], ["ok", "over_limit"])

    def test_a6_a_save_in_progress_makes_the_check_time_out_and_only_the_check_rolls_back(self):
        holding, release = threading.Event(), threading.Event()

        def hold(sql):
            if sql.lstrip().startswith("INSERT INTO cells"):  # inside the save's write transaction
                holding.set()
                release.wait(10)

        self.saver.set_trace_callback(hold)
        outcome = {}
        save = threading.Thread(target=lambda: outcome.update(save=self.save("40")))
        save.start()
        self.assertTrue(holding.wait(10))
        self.checker.execute("PRAGMA busy_timeout = 150")
        with self.assertLogs("hasc.weight_runner", "WARNING") as logged:
            counts = self.check(self.sheet_id, conn=self.checker)
        self.assertEqual((counts.written, counts.failed), (0, 1))
        self.assertIn("not run", logged.output[0])
        self.assertFalse(self.checker.in_transaction)
        self.assertEqual(self.count_checks(), 0)  # the check wrote nothing
        release.set()
        save.join(10)
        self.assertEqual(outcome["save"]["changed"], 1)  # the save was not undone
        self.assertEqual(self.net(), "40")
        self.assertEqual(self.queued(), [self.sheet_id])  # the save's recheck waits for the worker
        self.assertEqual(self.drain().written, 1)
        self.assertEqual([c["status"] for c in self.checks(self.row_id)], ["over_limit"])

    def test_a6_the_check_refuses_to_run_inside_a_callers_transaction(self):
        self.conn.execute("BEGIN IMMEDIATE")
        with self.assertLogs("hasc.weight_runner", "ERROR"):
            counts = self.check(self.sheet_id)
        self.assertEqual((counts.written, counts.failed), (0, 1))
        self.assertTrue(self.conn.in_transaction)  # the caller's transaction is left alone
        self.conn.rollback()

    def test_a6_a_failed_row_rolls_back_to_its_savepoint_and_the_other_rows_still_commit(self):
        sheet, (good, bad) = self.sheet({}, {"customer": "OTHER"}, shift=2)
        real = weight_check.compute

        def picky(record):
            if record["cells"]["customer"][0] == "OTHER":
                raise RuntimeError("bad row")
            return real(record)

        with mock.patch.object(weight_check, "compute", picky), self.assertLogs("hasc.weight_runner", "WARNING"):
            counts = self.check(sheet)
        self.assertEqual((counts.written, counts.failed), (1, 1))
        self.assertEqual((self.current(good)["status"], self.current(bad)), ("ok", None))
        self.assertFalse(self.conn.in_transaction)


class Recheck(WeightDb):
    """F3 (K14 b as amended): a save queues its recheck in its own transaction; only a committed check dequeues it."""

    def test_f3_a_post_save_lock_timeout_keeps_the_queue_row_and_the_next_drain_checks_a_46_day_old_sheet(self):
        user = create_user(self.conn, "office", "x", "employee")
        self.plan({"kl": 49.7}, plan_time=NOW - timedelta(days=60))
        sheet_id, (row_id,) = self.sheet({"net_kg": "49.7"}, sent=NOW - timedelta(days=46))
        self.check(sheet_id)
        saver, holder, worker = (self.connect(check_same_thread=False) for _ in range(3))
        for conn in (saver, worker):
            conn.execute("PRAGMA busy_timeout = 150")
        armed = []

        def take_lock_after_commit(sql):
            if sql.lstrip().startswith("COMMIT"):
                armed.append(1)
            elif armed and not holder.in_transaction:
                holder.execute("BEGIN IMMEDIATE")

        saver.set_trace_callback(take_lock_after_commit)
        sheet = get_sheet_by_id(saver, sheet_id)
        keys, values = save_values(saver, sheet_id, {0: {"net_kg": "40"}})
        saved = apply_values(saver, sheet, {"id": user}, sheet["version"], keys, values, finish=False, action="web_save")
        saver.set_trace_callback(None)
        if not holder.in_transaction:
            holder.execute("BEGIN IMMEDIATE")  # the lock is still there when the worker comes by
        self.assertEqual(saved["changed"], 1)
        net = self.conn.execute("SELECT value FROM cells WHERE row_id = ? AND field = 'net_kg'", (row_id,)).fetchone()[0]
        self.assertEqual(net, "40")
        self.assertEqual(self.queued(), [sheet_id])  # the save's recheck committed with the save
        loop = Loop(worker, FakeReader(), self.root, self.root, WorkerSettings(), lambda: NOW)
        with self.assertLogs("hasc.weight_runner", "WARNING"):
            loop._weight_drain(NOW)  # the drain hits the lock timeout; the read pass would too, and is not what is tested
        self.assertEqual((self.queued(), len(self.checks(row_id))), ([sheet_id], 1))
        holder.rollback()
        loop.step()  # the sweep is not due and would skip a 46-day-old sheet anyway: only the drain can write this
        self.assertEqual(self.queued(), [])
        self.assertEqual((self.current(row_id)["status"], self.current(row_id)["net_kg"]), ("over_limit", 40.0))

    def test_f3_a_committed_check_dequeues_its_sheet_even_when_one_row_failed(self):
        self.plan({"kl": 49.7})
        sheet_id, (first, second) = self.sheet({"net_kg": "49.7"}, {"net_kg": "30"})
        self.conn.execute("INSERT INTO weight_recheck (sheet_id, requested_at) VALUES (?, ?)", (sheet_id, NOW.isoformat()))
        self.conn.commit()
        real = weight_runner._check_row

        def fail_second(conn, sheet, raw_row, *args):
            if raw_row["id"] == second:
                raise ValueError("boom")
            return real(conn, sheet, raw_row, *args)

        with mock.patch.object(weight_runner, "_check_row", fail_second), self.assertLogs("hasc.weight_runner", "WARNING"):
            counts = self.drain()
        self.assertEqual((counts.written, counts.failed, counts.aborted), (1, 1, 0))
        self.assertEqual(self.queued(), [])  # the transaction committed; the 45-day sweep retries the failed row
        self.assertEqual((len(self.checks(first)), len(self.checks(second))), (1, 0))


    def test_f4_a_save_during_a_drain_with_the_same_timestamp_keeps_its_recheck(self):
        """TEST r2 F4: two saves can share a timestamp; the drain dequeues by request id, so the newer save stays."""
        user = create_user(self.conn, "office", "x", "employee")
        self.plan({"kl": 49.7}, plan_time=NOW - timedelta(days=60))
        sheet_id, (row_id,) = self.sheet({"net_kg": "49.7"}, sent=NOW - timedelta(days=46))
        saver = self.connect()

        def save(net):
            sheet = get_sheet_by_id(saver, sheet_id)
            keys, values = save_values(saver, sheet_id, {0: {"net_kg": net}})
            apply_values(saver, sheet, {"id": user}, sheet["version"], keys, values, finish=False, action="web_save")

        real = weight_runner.check_sheet

        def check_then_save(conn, *args, **kw):
            counts = real(conn, *args, **kw)
            save("65")  # commits after the check and before the dequeue, at the same clock value
            return counts

        with mock.patch("hasc.web.corrections.security.now", return_value=NOW):
            save("50")
            with mock.patch.object(weight_runner, "check_sheet", check_then_save):
                self.drain()
            self.assertEqual(self.queued(), [sheet_id])  # the newer save's recheck survived
            self.drain()
        self.assertEqual(self.queued(), [])
        self.assertEqual((self.current(row_id)["status"], self.current(row_id)["net_kg"]), ("over_limit", 65.0))

    def test_f7_a_drain_that_overlaps_another_does_not_delete_a_save_queued_after_it(self):
        """TEST r3 F7: drain B clears the row, a save queues the sheet again, then drain A dequeues: the save stays."""
        user = create_user(self.conn, "office", "x", "employee")
        self.plan({"kl": 49.7}, plan_time=NOW - timedelta(days=60))
        sheet_id, (row_id,) = self.sheet({"net_kg": "49.7"}, sent=NOW - timedelta(days=46))
        saver, other = self.connect(), self.connect()

        def save(net):
            sheet = get_sheet_by_id(saver, sheet_id)
            keys, values = save_values(saver, sheet_id, {0: {"net_kg": net}})
            apply_values(saver, sheet, {"id": user}, sheet["version"], keys, values, finish=False, action="web_save")

        real, inside = weight_runner.check_sheet, []

        def overlap(conn, *args, **kw):
            counts = real(conn, *args, **kw)
            if not inside:
                inside.append(1)
                weight_runner.drain(other, NOW, aliases={})  # drain B checks and clears the same request
                save("65")  # a new request for the sheet, after B and before A dequeues
            return counts

        save("50")
        with mock.patch.object(weight_runner, "check_sheet", overlap):
            self.drain()
        self.assertEqual(self.queued(), [sheet_id])
        self.drain()
        self.assertEqual(self.queued(), [])
        self.assertEqual((self.current(row_id)["status"], self.current(row_id)["net_kg"]), ("over_limit", 65.0))

class ReadFinalization(WeightDb):
    """Acceptance 7 (K12): a crash before or after the finalization commit."""

    def setUp(self):
        super().setUp()
        self.scratch = self.root / "scratch"
        self.scratch.mkdir()
        self.sheet_id = create_sheet(self.conn, form="BMMT01-2022/HASC", machine="T6", production_date="2026-12-13",
                                     shift=1)
        photo = self.root / "photo.jpg"
        out = io.BytesIO()
        Image.new("RGB", (200, 100), "white").save(out, "JPEG")
        photo.write_bytes(out.getvalue())
        self.photo_id = create_photo(self.conn, sheet_id=self.sheet_id, path=str(photo), sha256="h")
        self.job_id = create_read_job(self.conn, photo_id=self.photo_id)
        self.read = result(row(roll_code="1", customer="ACME", film_type="PE", thickness_mic=45, width_mm=1200,
                               length_mm=1000, net_kg=49.7),
                           row(roll_code="2", gross_kg=51))
        self.plan({"kl": 49.7}, plan_time=SENT - timedelta(days=5))
        self.conn.execute("INSERT INTO zalo_inbox (chat_id, chat_type, message_id, staging, command, sent_at, "
                          "received_at, status, photo_id, sheet_id) VALUES ('c', 'GROUP', 'm', 0, 0, ?, ?, 'filed', ?, ?)",
                          (SENT.isoformat(), SENT.isoformat(), self.photo_id, self.sheet_id))
        self.conn.commit()

    def reader(self):
        return FakeReader(self.read, self.read)

    def rolls(self):
        return [r[0] for r in self.conn.execute("SELECT row_key FROM rows WHERE sheet_id = ? ORDER BY position", (self.sheet_id,))]

    def sheet_status(self):
        return get_sheet_by_id(self.conn, self.sheet_id)["status"]

    def job(self):
        return get_read_job_by_id(self.conn, self.job_id)

    def restart(self, reader):
        """A new process: a fresh connection, the stuck job requeued, then the queue worked."""
        fresh = self.connect()
        jobs.recover_running_jobs(fresh)
        jobs.run_pending(fresh, reader, self.scratch, clock=lambda: NOW)
        return fresh

    def run_dying(self, **dies):
        reader = self.reader()
        with self.assertRaises(Crash):
            jobs.run_pending(DyingConnection(self.conn, **dies), reader, self.scratch, clock=lambda: NOW)
        self.conn.rollback()  # what the OS does for a process that is gone: an open transaction is dropped
        return reader

    def test_a7_a_crash_after_the_rows_are_written_but_before_the_job_is_done_leaves_nothing(self):
        reader = self.run_dying(before="UPDATE read_jobs SET reader_name")
        self.assertEqual((self.rolls(), self.job()["status"]), ([], "running"))
        self.restart(reader)
        self.assertEqual((self.rolls(), self.job()["status"], self.sheet_status()), (["1", "2"], "done", "needs_review"))
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM events WHERE action = 'read_done'").fetchone()[0], 1)

    def test_a7_a_crash_before_the_commit_leaves_nothing_and_the_rerun_writes_each_roll_once(self):
        reader = self.run_dying(commit="before")
        self.assertEqual((self.rolls(), self.job()["status"]), ([], "running"))
        self.assertEqual(get_sheet_by_id(self.conn, self.sheet_id)["version"], 1)
        self.restart(reader)
        self.assertEqual((self.rolls(), self.job()["status"], self.job()["attempts"]), (["1", "2"], "done", 2))
        self.assertEqual((self.sheet_status(), get_sheet_by_id(self.conn, self.sheet_id)["version"]), ("needs_review", 2))
        cells = self.conn.execute("SELECT COUNT(*) FROM cells WHERE source_photo_id = ?", (self.photo_id,)).fetchone()[0]
        self.assertEqual(cells, 14)  # 7 written by the reader on roll 1, 2 on roll 2 and 5 carried down

    def test_a7_a_crash_after_the_commit_leaves_a_finished_job_and_no_second_read(self):
        reader = self.run_dying(commit="after")
        self.assertEqual((self.rolls(), self.job()["status"], self.sheet_status()), (["1", "2"], "done", "needs_review"))
        self.assertEqual(self.count_checks(), 0)  # the check died with the process
        fresh = self.restart(reader)
        self.assertEqual((self.rolls(), len(reader.paths)), (["1", "2"], 1))  # the rerun found nothing to read
        counts = weight_runner.sweep(fresh, NOW, aliases={})  # the startup sweep covers a crash between rows and check
        self.assertEqual(counts.written, 2)
        self.assertEqual(self.sheet_status(), "needs_review")

    def test_a7_a_crash_in_the_last_attempt_fails_the_sheet_instead_of_leaving_it_reading(self):
        self.conn.execute("UPDATE read_jobs SET attempts = 2 WHERE id = ?", (self.job_id,))
        self.conn.commit()
        reader = self.run_dying(commit="before")
        fresh = self.connect()
        jobs.recover_running_jobs(fresh)
        self.assertEqual((self.job()["status"], self.sheet_status(), self.rolls()), ("failed", "failed", []))

    def test_a7_an_error_while_saving_the_read_fails_the_attempt_and_leaves_no_rows(self):
        class Refusing(DyingConnection):
            def commit(self):
                raise OSError("disk full")

        reader = self.reader()
        outcome = jobs.process_job(Refusing(self.conn), jobs.claim_job(self.conn), reader, self.scratch)
        self.assertEqual((outcome, self.rolls(), self.job()["status"]), ("queued", [], "queued"))
        self.assertIn("OSError", self.job()["last_error"])
        self.assertNotIn("disk full", self.job()["last_error"])
        self.assertFalse(self.conn.in_transaction)
        self.restart(reader)
        self.assertEqual((self.rolls(), self.sheet_status()), (["1", "2"], "needs_review"))

    def test_a7_the_finalization_keeps_the_old_behaviour_for_the_job_the_sheet_and_the_read_error(self):
        read = {**self.read, "fallback_reason": "primary: HTTP 502", "page": {"day": {"value": 13, "doubt": True}}}
        jobs.run_pending(self.conn, FakeReader(read), self.scratch, clock=lambda: NOW)
        job = self.job()
        self.assertEqual((job["status"], job["reader_name"], job["last_error"]), ("done", "fake-model", "primary: HTTP 502"))
        self.assertIsNotNone(job["finished_at"])
        sheet = get_sheet_by_id(self.conn, self.sheet_id)
        self.assertEqual((sheet["status"], sheet["layout"], sheet["picked_up_by"]), ("needs_review", "form_a", None))
        page = self.conn.execute("SELECT value, flag, source_photo_id FROM page_values WHERE field = 'day'").fetchone()
        self.assertEqual(tuple(page), ("13", "doubt", self.photo_id))
        self.assertEqual(self.conn.execute("SELECT detail FROM events WHERE action = 'read_done'").fetchone()[0],
                         "fake-model rows=2 flagged=0")

    def test_a7_a_read_commits_its_rows_then_the_check_writes_in_its_own_transaction(self):
        reader = self.reader()
        jobs.run_pending(self.conn, reader, self.scratch, clock=lambda: NOW)
        row_ids = [r[0] for r in self.conn.execute("SELECT id FROM rows WHERE sheet_id = ? ORDER BY position", (self.sheet_id,))]
        first, second = (self.current(r) for r in row_ids)
        self.assertEqual((first["status"], first["target_kg"], first["photo_time"]), ("ok", 49.7, SENT.isoformat()))
        # row 2 carries nothing down for the net weight: it only has a gross weight
        self.assertEqual((second["status"], second["reason"]), ("incomplete", "net_kg"))


class FailureIsolation(WeightDb):
    """Acceptance 12 and K14 d: reading goes on when a check fails; the sweep runs at start and every 10 minutes."""

    def setUp(self):
        super().setUp()
        self.scratch = self.root / "scratch"
        self.scratch.mkdir()

    def queue(self, shift):
        sheet_id = create_sheet(self.conn, form="BMMT01-2022/HASC", machine="T6", production_date="2026-12-13", shift=shift)
        photo = self.root / f"photo{shift}.jpg"
        out = io.BytesIO()
        Image.new("RGB", (200, 100), "white").save(out, "JPEG")
        photo.write_bytes(out.getvalue())
        photo_id = create_photo(self.conn, sheet_id=sheet_id, path=str(photo), sha256=f"h{shift}", uploaded_at=SENT.isoformat())
        create_read_job(self.conn, photo_id=photo_id)
        return sheet_id

    def read(self):
        return result(row(roll_code="1", customer="ACME", film_type="PE", thickness_mic=45, width_mm=1200,
                          length_mm=1000, net_kg=49.7))

    def test_a12_photo_reading_continues_when_a_check_fails_and_the_failure_is_logged_and_counted(self):
        self.plan({"kl": 49.7}, plan_time=SENT - timedelta(days=5))
        first, second = self.queue(1), self.queue(2)
        real, calls = weight_check.compute, []

        def broken_once(record):
            calls.append(1)
            if len(calls) == 1:
                raise RuntimeError("check broke")
            return real(record)

        weight = weight_runner.Counts()
        with mock.patch.object(weight_check, "compute", broken_once), self.assertLogs("hasc.weight_runner", "WARNING") as log:
            claimed = jobs.run_pending(self.conn, FakeReader(self.read(), self.read()), self.scratch, clock=lambda: NOW,
                                       weight=weight)
        self.assertEqual(claimed, 2)
        self.assertEqual([get_sheet_by_id(self.conn, s)["status"] for s in (first, second)], ["needs_review"] * 2)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM rows").fetchone()[0], 2)
        self.assertEqual((weight.failed, weight.written), (1, 1))
        self.assertIn("RuntimeError", log.output[0])
        self.assertNotIn("check broke", log.output[0])  # the type only: a message can hold a customer's name
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM weight_checks").fetchone()[0], 1)

    def test_a12_a_sweep_that_fails_does_not_stop_the_loop_from_reading(self):
        self.plan({"kl": 49.7}, plan_time=SENT - timedelta(days=5))
        sheet = self.queue(1)
        loop = Loop(self.conn, FakeReader(self.read()), self.scratch, self.root, WorkerSettings(), lambda: NOW)
        with mock.patch.object(weight_runner, "sweep", side_effect=OSError("disk")), \
                mock.patch("builtins.print") as printed:
            self.assertTrue(loop.step())
        self.assertEqual(get_sheet_by_id(self.conn, sheet)["status"], "needs_review")
        self.assertEqual(loop.weight.failed, 1)
        self.assertIn("Weight sweep failed: OSError", printed.call_args.args[0])

    def test_a9_the_worker_sweeps_at_start_then_not_before_ten_minutes_have_passed(self):
        self.plan({"kl": 49.7}, plan_time=SENT - timedelta(days=5))
        sheet, (row_id,) = self.sheet({})
        clock = [NOW]
        loop = Loop(self.conn, FakeReader(), self.scratch, self.root, WorkerSettings(), lambda: clock[0])
        with mock.patch.object(weight_runner, "sweep", wraps=weight_runner.sweep) as sweep:
            loop.step()
            self.assertEqual((sweep.call_count, self.current(row_id)["status"]), (1, "ok"))  # at startup
            self.set_cell(row_id, "net_kg", "40")
            clock[0] = NOW + timedelta(minutes=9, seconds=59)
            loop.step()
            self.assertEqual((sweep.call_count, len(self.checks(row_id))), (1, 1))
            clock[0] = NOW + timedelta(minutes=10)
            loop.step()
            self.assertEqual((sweep.call_count, self.current(row_id)["status"]), (2, "over_limit"))
            self.assertEqual(len(self.checks(row_id)), 2)


if __name__ == "__main__":
    unittest.main()
