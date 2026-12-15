"""Bot replies, slice 2 (spec 012 criteria 1, 2, 3, 4, 9, 10, 11): the receipt window, the count, B9 duplicates, C4
download failures, atomic queueing, outbox ownership and the HASC_BOT_REPLIES switch.

File-backed database, fake clock, fake Zalo server. Test names carry the criterion number.
"""
from datetime import timedelta
import gc
import os
from pathlib import Path
import shutil
import tempfile
import threading
import unittest
from unittest import mock

from hasc import notify
from hasc.db import get_connection
from hasc.db.migrations import get_migrations_dir, migrate
from hasc.zalo import __main__ as zalo_main
from hasc.zalo.receiver import ZaloError, deliver_pending, store_event
from hasc.zalo.replies import DUPLICATE, FAILED, Replies, mode_from, receipt_text
from tests.replies_kit import TOKEN, Clock, FakeZalo, Kill, error, jpeg, patch_clock, photo_event

PILOT, PILOT2, STAGING, GROUP = "u-pilot-1", "u-pilot-2", "u-staging-1", "g-1"
SOURCES = {("PRIVATE", PILOT): 0, ("PRIVATE", PILOT2): 0, ("PRIVATE", STAGING): 1, ("GROUP", GROUP): 0}


class ReceiptCase(unittest.TestCase):
    mode = "1"

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.addCleanup(gc.collect)
        self.root = Path(tmp.name)
        self.clock, self.zalo = Clock(), FakeZalo()
        self.start = self.clock.now
        patch_clock(self, self.clock)
        self.files = {}  # photo url -> bytes, or an exception to raise
        self.conn = self.reopen()
        self.replies = self.new_replies()

    def reopen(self):
        conn = get_connection(self.root / "hasc.db")
        self.addCleanup(conn.close)
        return conn

    def new_replies(self, mode=None):
        return Replies(mode or self.mode, dict(SOURCES), self.clock)

    def restart(self, mode=None):
        self.conn = self.reopen()
        self.replies = self.new_replies(mode)

    def at(self, seconds):
        self.clock.now = self.start + timedelta(seconds=seconds)

    def fetch(self, url):
        answer = self.files[url]
        if isinstance(answer, Exception):
            raise answer
        return answer

    def arrive(self, seconds, mid, sender=PILOT, shade=None, answer=None, chat_type="PRIVATE", chat_id=None):
        """A photo event stored at `seconds` after the start; its bytes are unique unless `shade` repeats one."""
        self.at(seconds)
        url = f"https://zalo.example/{mid}"
        shade = shade if shade is not None else len(self.files) + 1
        self.files[url] = answer if answer is not None else jpeg((shade * 7 % 256, shade * 13 % 256, shade))
        event = photo_event(sender, mid=mid, url=url, chat_type=chat_type, chat_id=chat_id)
        return store_event(self.conn, event, SOURCES, replies=self.replies)

    def tick(self, seconds):
        """The receiver's loop pass at `seconds`: download what waits, close windows, send what is due."""
        self.at(seconds)
        deliver_pending(self.conn, self.root / "photos", self.fetch, self.replies)
        self.replies.step(self.conn, TOKEN, self.zalo)

    def rows(self, where="1"):
        return [dict(r) for r in self.conn.execute(f"SELECT * FROM notifications WHERE {where} ORDER BY id")]

    def ids(self, mid):
        return self.conn.execute("SELECT id FROM zalo_inbox WHERE message_id = ?", (mid,)).fetchone()["id"]

    def texts(self, chat_id=PILOT):
        return self.zalo.texts(chat_id)


class TestCriterion1Window(ReceiptCase):
    def test_criterion_01_one_photo_gets_one_receipt_after_30_seconds_of_quiet(self):
        self.arrive(0, "a")
        self.tick(1)
        self.tick(29)
        self.assertEqual(self.texts(), [], "the window is still open")
        self.tick(30)
        self.assertEqual(self.texts(), ["Đã nhận ảnh ✓"])
        self.tick(300)
        self.assertEqual(self.texts(), ["Đã nhận ảnh ✓"], "the receipt is sent once")

    def test_criterion_01_three_photos_within_30_seconds_give_one_receipt_for_three(self):
        for second, mid in ((0, "a"), (12, "b"), (25, "c")):
            self.arrive(second, mid)
            self.tick(second)
        self.tick(54)
        self.assertEqual(self.texts(), [])
        self.tick(55)
        self.assertEqual(self.texts(), ["Đã nhận 3 ảnh ✓"])

    def test_criterion_01_a_photo_at_exactly_30_seconds_joins_and_at_30_001_starts_a_new_window(self):
        self.arrive(0, "a")
        self.arrive(30, "b")
        self.arrive(60.001, "c")
        self.tick(130)
        self.assertEqual(self.texts(), ["Đã nhận 2 ảnh ✓", "Đã nhận ảnh ✓"])
        self.assertEqual([r["key"] for r in self.rows()],
                         [f"reply:receipt:{self.ids('a')}", f"reply:receipt:{self.ids('c')}"])

    def test_criterion_01_a_photo_30_001_seconds_after_the_last_starts_its_own_window(self):
        self.arrive(0, "a")
        self.arrive(30.001, "b")
        self.tick(100)
        self.assertEqual(self.texts(), ["Đã nhận ảnh ✓", "Đã nhận ảnh ✓"])

    def test_criterion_01_photos_every_20_seconds_the_one_at_exactly_120_starts_a_new_window(self):
        for n in range(8):  # 0, 20, ... 140
            self.arrive(20 * n, f"p{n}")
        self.tick(200)
        self.assertEqual(self.texts(), ["Đã nhận 6 ảnh ✓", "Đã nhận 2 ảnh ✓"])
        self.assertEqual([r["key"] for r in self.rows()],
                         [f"reply:receipt:{self.ids('p0')}", f"reply:receipt:{self.ids('p6')}"])

    def test_criterion_01_a_window_is_closed_120_seconds_after_its_first_photo_even_if_photos_keep_coming(self):
        for n in range(6):  # 0 ... 100
            self.arrive(20 * n, f"p{n}")
            self.tick(20 * n)
        self.tick(119)
        self.assertEqual(self.texts(), [])
        self.tick(120)
        self.assertEqual(self.texts(), ["Đã nhận 6 ảnh ✓"])

    def test_criterion_01_a_delayed_batch_with_the_same_received_at_gives_one_receipt(self):
        for mid in ("a", "b", "c"):
            self.arrive(5, mid)
        self.tick(36)
        self.assertEqual(self.texts(), ["Đã nhận 3 ảnh ✓"])

    def test_criterion_01_two_chats_interleaved_get_separate_receipts(self):
        for second, sender, mid in ((0, PILOT, "a1"), (5, PILOT2, "b1"), (10, PILOT, "a2"), (15, PILOT2, "b2"),
                                    (20, PILOT, "a3")):
            self.arrive(second, mid, sender)
        self.tick(60)
        self.assertEqual((self.texts(PILOT), self.texts(PILOT2)), (["Đã nhận 3 ảnh ✓"], ["Đã nhận 2 ảnh ✓"]))

    def test_criterion_01_a_zalo_redelivery_of_the_same_message_does_not_move_the_window(self):
        self.arrive(0, "a")
        self.assertEqual(self.arrive(25, "a"), "redelivered")
        self.tick(30)
        self.assertEqual(self.texts(), ["Đã nhận ảnh ✓"], "the redelivery at 25 s did not extend the window")

    def test_criterion_01_the_receipt_waits_for_a_slow_download_and_goes_on_the_first_pass_after(self):
        self.arrive(0, "a")
        self.arrive(5, "b")
        self.files["https://zalo.example/b"] = ZaloError("tải ảnh: không kết nối được")
        self.tick(100)
        self.assertEqual(self.texts(), [], "photo b is still `received`: its window is not ready")
        self.files["https://zalo.example/b"] = jpeg((1, 2, 3))
        self.tick(110)
        self.assertEqual(self.texts(), ["Đã nhận 2 ảnh ✓"])


class TestCriterion2Count(ReceiptCase):
    def test_criterion_02_filed_and_not_form_photos_still_count_failed_and_rejected_do_not(self):
        for second, mid in ((0, "filed"), (3, "form"), (6, "bad"), (9, "big")):
            self.arrive(second, mid)
        self.files["https://zalo.example/bad"] = b"not an image"
        self.files["https://zalo.example/big"] = ZaloError("tải ảnh: HTTP 404")
        self.tick(10)
        self.conn.execute("UPDATE zalo_inbox SET status = 'filed' WHERE message_id = 'filed'")
        self.conn.execute("UPDATE zalo_inbox SET status = 'not_form', outcome = 'not_form' WHERE message_id = 'form'")
        self.conn.commit()
        self.tick(11)
        self.tick(12)
        self.tick(60)
        statuses = {r["message_id"]: r["status"] for r in self.conn.execute("SELECT message_id, status FROM zalo_inbox")}
        self.assertEqual(statuses, {"filed": "filed", "form": "not_form", "bad": "rejected", "big": "failed"})
        self.assertEqual(sorted(self.texts()), sorted([FAILED, FAILED, "Đã nhận 2 ảnh ✓"]))
        keys = sorted(r["key"] for r in self.rows())
        self.assertEqual(keys, sorted([f"reply:failed:{self.ids('bad')}", f"reply:failed:{self.ids('big')}",
                                       f"reply:receipt:{self.ids('filed')}"]))

    def test_criterion_02_a_window_of_only_failed_photos_queues_no_receipt(self):
        self.arrive(0, "x", answer=ZaloError("tải ảnh: HTTP 404"))
        self.arrive(2, "y", answer=b"%PDF not an image")
        for second in (3, 4, 5, 90):
            self.tick(second)
        self.assertEqual(self.texts(), [FAILED, FAILED])
        self.assertEqual([r["key"] for r in self.rows() if "receipt" in r["key"]], [])
        self.assertEqual({r["receipt_key"] for r in self.conn.execute("SELECT receipt_key FROM zalo_inbox")},
                         {f"reply:receipt:{self.ids('x')}"}, "the window is still closed, so it is not grouped again")


class TestCriterion3Duplicates(ReceiptCase):
    def test_criterion_03_two_new_photos_and_two_same_chat_repeats_give_the_count_and_one_b9(self):
        self.arrive(0, "a", shade=1)
        self.arrive(2, "b", shade=2)
        self.arrive(4, "a2", shade=1)
        self.arrive(6, "b2", shade=2)
        self.tick(40)
        self.assertEqual(self.texts(), ["Đã nhận 2 ảnh ✓", DUPLICATE])
        self.assertEqual([r["key"] for r in self.rows()],
                         [f"reply:receipt:{self.ids('a')}", f"reply:dup:{self.ids('a')}"])

    def test_criterion_03_a_window_of_only_repeats_gets_only_b9(self):
        self.arrive(0, "a", shade=1)
        self.tick(40)
        self.arrive(100, "a2", shade=1)
        self.arrive(105, "a3", shade=1)
        self.tick(150)
        self.assertEqual(self.texts(), ["Đã nhận ảnh ✓", DUPLICATE])
        self.assertEqual(self.rows()[1]["key"], f"reply:dup:{self.ids('a2')}")

    def test_criterion_03_the_same_bytes_from_another_chat_count_for_that_chat_and_its_own_repeat_gets_b9(self):
        self.arrive(0, "x1", sender=PILOT, shade=1)
        self.tick(40)
        self.arrive(100, "y1", sender=PILOT2, shade=1)
        self.tick(140)
        self.assertEqual(self.conn.execute("SELECT status FROM zalo_inbox WHERE message_id = 'y1'").fetchone()[0],
                         "duplicate", "not filed again")
        self.assertEqual(self.texts(PILOT2), ["Đã nhận ảnh ✓"])
        self.arrive(200, "y2", sender=PILOT2, shade=1)
        self.tick(240)
        self.assertEqual(self.texts(PILOT2), ["Đã nhận ảnh ✓", DUPLICATE])
        self.assertEqual(self.texts(PILOT), ["Đã nhận ảnh ✓"])

    def test_criterion_03_a_redelivery_of_the_same_message_id_adds_nothing(self):
        self.arrive(0, "a", shade=1)
        self.tick(40)
        self.arrive(60, "a", shade=1)
        self.tick(120)
        self.assertEqual(self.texts(), ["Đã nhận ảnh ✓"])
        self.assertEqual(len(self.rows()), 1)

    def test_criterion_03_a_repeat_of_a_duplicate_row_still_counts_as_a_repeat(self):
        self.arrive(0, "a", shade=1)
        self.tick(40)
        self.arrive(100, "a2", shade=1)
        self.tick(140)
        self.arrive(200, "a3", shade=1)
        self.tick(240)
        self.assertEqual(self.texts(), ["Đã nhận ảnh ✓", DUPLICATE, DUPLICATE])

    def test_criterion_03_a_pre_upgrade_inbox_gets_no_receipt_no_c4_and_no_b8(self):
        old = Path(self.root) / "old"
        old.mkdir()
        old_migrations = old / "migrations"
        old_migrations.mkdir()
        for file in get_migrations_dir().glob("*.sql"):
            if file.name < "013":
                shutil.copy(file, old_migrations / file.name)
        conn = get_connection(old / "hasc.db", auto_migrate=False)
        self.addCleanup(conn.close)
        migrate(conn, old_migrations)
        for n, status in enumerate(("delivered", "filed", "failed", "received", "not_form"), 1):
            conn.execute("""INSERT INTO zalo_inbox (chat_id, chat_type, message_id, sender_id, staging, command,
                            received_at, status, sha256, photo_url) VALUES (?, 'PRIVATE', ?, ?, 0, 0, ?, ?, ?, ?)""",
                         (PILOT, f"m{n}", PILOT, self.start.isoformat(), status, f"{n:064d}", "https://zalo.example/old"))
        conn.commit()
        self.assertEqual(migrate(conn), ["013_bot_replies.sql", "014_plan_import.sql", "015_weight_checks.sql", "016_weight_recheck.sql", "017_tour.sql", "018_pad_sheet_dates.sql"])
        self.assertEqual({r[0] for r in conn.execute("SELECT receipt_key FROM zalo_inbox")}, {"pre-release"})
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM zalo_inbox").fetchone()[0], 5)
        self.conn = conn
        self.files["https://zalo.example/old"] = ZaloError("tải ảnh: HTTP 404")
        for second in (400, 401, 402, 800):
            self.tick(second)
        self.assertEqual(self.zalo.sent, [])
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM notifications").fetchone()[0], 0)
        self.assertEqual(conn.execute("SELECT status FROM zalo_inbox WHERE message_id = 'm4'").fetchone()[0], "failed")


class TestCriterion4Atomic(ReceiptCase):
    def test_criterion_04_a_kill_after_a_download_commits_and_before_the_window_closes_queues_the_receipt_once(self):
        self.arrive(0, "a")
        self.arrive(5, "b")
        self.at(6)
        deliver_pending(self.conn, self.root / "photos", self.fetch, self.replies)
        self.restart()
        self.tick(20)
        self.assertEqual(self.zalo.sent, [])
        self.restart()
        self.tick(40)
        self.restart()
        self.tick(41)
        self.assertEqual(self.texts(), ["Đã nhận 2 ảnh ✓"])
        self.assertEqual(len(self.rows()), 1)

    def test_criterion_04_a_kill_while_the_window_closes_leaves_nothing_half_done(self):
        self.arrive(0, "a", shade=1)
        self.arrive(1, "a2", shade=1)
        self.at(2)
        deliver_pending(self.conn, self.root / "photos", self.fetch, self.replies)
        real_queue, calls = notify.queue, []

        def kill_on_the_second_row(*args, **kwargs):
            calls.append(args[2])
            real_queue(*args, **kwargs)
            if len(calls) == 2:
                raise Kill()

        self.at(60)
        with mock.patch.object(notify, "queue", kill_on_the_second_row), self.assertRaises(Kill):
            self.replies.close_windows(self.conn, self.clock())
        self.conn.rollback()
        self.assertEqual((self.rows(), self.conn.execute("SELECT COUNT(*) FROM zalo_inbox WHERE receipt_key IS NOT NULL").fetchone()[0]), ([], 0))
        self.restart()
        self.tick(61)
        self.assertEqual(self.texts(), ["Đã nhận ảnh ✓", DUPLICATE])

    def test_criterion_04_every_failed_or_rejected_transition_has_its_c4_row_in_the_same_commit(self):
        cases = {
            "fetch": ZaloError("tải ảnh: HTTP 404"),
            "big": jpeg() + b"\0" * (20 * 1024 * 1024),
            "notimage": b"hello",
            "save": jpeg((9, 9, 9)),
        }
        for n, (mid, answer) in enumerate(cases.items()):
            self.arrive(n, mid, answer=answer)
        self.conn.execute("UPDATE zalo_inbox SET attempts = 2 WHERE message_id = 'fetch'")
        self.conn.execute("UPDATE zalo_inbox SET attempts = 2 WHERE message_id = 'save'")
        self.conn.commit()
        with mock.patch("hasc.zalo.receiver.save_photo_file", side_effect=OSError("disk full")):
            self.at(5)
            deliver_pending(self.conn, self.root / "photos", self.fetch, self.replies)
        statuses = {r["message_id"]: r["status"] for r in self.conn.execute("SELECT message_id, status FROM zalo_inbox")}
        self.assertEqual(statuses, {"fetch": "failed", "big": "rejected", "notimage": "rejected", "save": "failed"})
        self.assertEqual(sorted(r["key"] for r in self.rows()), sorted(f"reply:failed:{self.ids(m)}" for m in cases))

    def test_criterion_04_a_kill_while_a_download_ends_failed_leaves_the_photo_received_not_failed_without_c4(self):
        self.arrive(0, "a", answer=b"hello")
        with mock.patch.object(notify, "queue", side_effect=Kill), self.assertRaises(Kill):
            self.at(1)
            deliver_pending(self.conn, self.root / "photos", self.fetch, self.replies)
        self.conn.rollback()
        self.assertEqual(self.conn.execute("SELECT status FROM zalo_inbox").fetchone()[0], "received")
        self.restart()
        self.tick(2)
        self.assertEqual((self.conn.execute("SELECT status FROM zalo_inbox").fetchone()[0], self.texts()),
                         ("rejected", [FAILED]))

    def test_criterion_04_the_c4_text_is_sent_once_even_if_the_download_is_tried_again_later(self):
        self.arrive(0, "a", answer=b"hello")
        self.tick(1)
        self.tick(2)
        self.restart()
        self.tick(3)
        self.assertEqual(self.texts(), [FAILED])


class TestCriterion9MidWindowRestart(ReceiptCase):
    def test_criterion_09_a_receipt_claimed_and_killed_is_failed_not_resent_and_the_resend_gets_b9(self):
        self.arrive(0, "a", shade=1)
        self.tick(31)
        key = f"reply:receipt:{self.ids('a')}"
        self.assertEqual(self.zalo.sent, [(PILOT, "Đã nhận ảnh ✓")])
        self.conn.execute("UPDATE notifications SET status = 'sending', sent_at = NULL WHERE key = ?", (key,))
        self.conn.commit()
        self.zalo.sent.clear()
        self.restart()
        self.tick(32)
        self.assertEqual((self.zalo.sent, self.rows()[0]["status"]), ([], "failed"))
        self.arrive(100, "a2", shade=1)
        self.tick(140)
        self.assertEqual(self.texts(), [DUPLICATE], "the worker resends and is told it is a duplicate")


class TestCriterion10Ownership(ReceiptCase):
    def queue(self, conn, key, chat_id="chat"):
        with conn:
            notify.queue(conn, chat_id, key, f"text of {key}", self.clock(), self.clock() + timedelta(hours=2))

    def test_criterion_10_the_receiver_mid_send_and_the_watchdog_draining_never_touch_each_others_rows(self):
        self.queue(self.conn, "reply:welcome:u1")
        self.queue(self.conn, "health:disk:broken")
        reached, release = threading.Barrier(2, timeout=10), threading.Barrier(2, timeout=10)
        receiver_zalo, watchdog_zalo = FakeZalo(), FakeZalo()
        receiver_zalo.during = lambda: (reached.wait(), release.wait())
        failures = []

        def receiver():
            conn = get_connection(self.root / "hasc.db")
            try:
                self.replies.mode = "1"
                self.replies.sources = {}
                with mock.patch.object(Replies, "allowed", return_value=True):
                    self.replies.drain(conn, TOKEN, receiver_zalo)
            except BaseException as caught:
                failures.append(caught)
                reached.abort()
            finally:
                conn.close()

        thread = threading.Thread(target=receiver)
        thread.start()
        reached.wait()
        self.assertEqual(self.rows("key = 'reply:welcome:u1'")[0]["status"], "sending")
        self.clock.advance(minutes=30)  # old enough that any recovery that ignored the scope would fail the claim
        notify.send_due(self.conn, TOKEN, call=watchdog_zalo, clock=self.clock, scope=notify.OTHERS)
        self.assertEqual(self.rows("key = 'reply:welcome:u1'")[0]["status"], "sending")
        self.assertEqual(watchdog_zalo.texts(), ["text of health:disk:broken"])
        release.wait()
        thread.join(10)
        self.assertEqual(failures, [])
        self.assertEqual(receiver_zalo.texts(), ["text of reply:welcome:u1"])
        self.assertEqual([r["status"] for r in self.rows()], ["sent", "sent"])

    def test_criterion_10_the_watchdog_mid_send_is_not_recovered_or_sent_by_the_receiver(self):
        self.queue(self.conn, "health:disk:broken")
        self.queue(self.conn, "reply:welcome:u1")
        reached, release = threading.Barrier(2, timeout=10), threading.Barrier(2, timeout=10)
        watchdog_zalo, receiver_zalo = FakeZalo(), FakeZalo()
        watchdog_zalo.during = lambda: (reached.wait(), release.wait())
        failures = []

        def watchdog():
            conn = get_connection(self.root / "hasc.db")
            try:
                notify.send_due(conn, TOKEN, call=watchdog_zalo, clock=self.clock, scope=notify.OTHERS)
            except BaseException as caught:
                failures.append(caught)
                reached.abort()
            finally:
                conn.close()

        thread = threading.Thread(target=watchdog)
        thread.start()
        reached.wait()
        self.assertEqual(self.rows("key LIKE 'health:%'")[0]["status"], "sending")
        self.clock.advance(minutes=30)
        with mock.patch.object(Replies, "allowed", return_value=True):
            self.replies.drain(self.conn, TOKEN, receiver_zalo)
        self.assertEqual(self.rows("key LIKE 'health:%'")[0]["status"], "sending")
        self.assertEqual(receiver_zalo.texts(), ["text of reply:welcome:u1"])
        release.wait()
        thread.join(10)
        self.assertEqual(failures, [])
        self.assertEqual(watchdog_zalo.texts(), ["text of health:disk:broken"])
        self.assertEqual([r["status"] for r in self.rows()], ["sent", "sent"])


class TestCriterion11Switch(ReceiptCase):
    def test_criterion_11_the_mode_setting_reads_0_staging_1_and_defaults_to_0(self):
        self.assertEqual([mode_from(v) for v in (None, "", "0", "staging", " STAGING ", "1", "2", "on")],
                         ["0", "0", "0", "staging", "staging", "1", "0", "0"])

    def test_criterion_11_staging_replies_only_to_the_staging_sender_and_never_in_a_group(self):
        self.restart("staging")
        self.arrive(0, "p1", sender=PILOT)
        self.arrive(1, "s1", sender=STAGING)
        self.arrive(2, "g1", sender=PILOT, chat_type="GROUP", chat_id=GROUP)
        self.arrive(3, "bad", sender=PILOT, answer=b"hello")
        self.arrive(4, "sbad", sender=STAGING, answer=b"hello")
        self.tick(5)
        self.tick(60)
        self.assertEqual((self.texts(PILOT), self.texts(GROUP)), ([], []))
        self.assertEqual(self.texts(STAGING), [FAILED, "Đã nhận ảnh ✓"])
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM zalo_inbox WHERE chat_type = 'GROUP'").fetchone()[0], 1,
                         "the group photo is still stored")

    def test_criterion_11_under_1_pilot_and_database_approved_senders_get_replies_and_groups_do_not(self):
        self.conn.execute("INSERT INTO zalo_senders (sender_id, active, joined_at) VALUES ('u-db', 1, ?)", (self.start.isoformat(),))
        self.conn.commit()
        self.arrive(0, "p1", sender=PILOT)
        self.arrive(1, "g1", sender=PILOT, chat_type="GROUP", chat_id=GROUP)
        self.at(2)
        store_event(self.conn, photo_event("u-db", mid="d1", url="https://zalo.example/d1"), {}, replies=self.replies)
        self.files["https://zalo.example/d1"] = jpeg((5, 5, 5))
        self.tick(60)
        self.assertEqual((self.texts(PILOT), self.texts("u-db"), self.texts(GROUP)),
                         (["Đã nhận ảnh ✓"], ["Đã nhận ảnh ✓"], []))

    def test_criterion_11_under_0_and_unset_nothing_is_queued(self):
        for mode in ("0", mode_from(None)):
            self.restart(mode)
            self.arrive(0, f"a-{mode}", sender=PILOT, shade=3)
            self.arrive(1, f"b-{mode}", sender=PILOT, answer=b"hello")
            self.tick(2)
            self.tick(100)
        self.assertEqual((self.rows(), self.zalo.sent), ([], []))
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM zalo_inbox WHERE receipt_key IS NULL").fetchone()[0], 0,
                         "closed windows are still marked, so turning replies on later does not send old receipts")

    def test_criterion_11_a_reply_queued_under_1_is_skipped_after_a_restart_under_0(self):
        self.arrive(0, "a")
        self.at(2)
        deliver_pending(self.conn, self.root / "photos", self.fetch, self.replies)
        self.at(40)
        self.replies.close_windows(self.conn, self.clock())
        self.assertEqual(self.rows()[0]["status"], "queued")
        self.restart("0")
        self.tick(41)
        self.assertEqual((self.rows()[0]["status"], self.zalo.sent), ("skipped", []))

    def test_criterion_11_a_sender_removed_from_the_staging_list_has_the_queued_reply_skipped(self):
        self.restart("staging")
        self.arrive(0, "s1", sender=STAGING)
        self.at(2)
        deliver_pending(self.conn, self.root / "photos", self.fetch, self.replies)
        self.at(40)
        self.replies.close_windows(self.conn, self.clock())
        self.assertEqual(self.rows()[0]["status"], "queued")
        self.conn = self.reopen()
        self.replies = Replies("staging", {k: v for k, v in SOURCES.items() if k[1] != STAGING}, self.clock)
        self.tick(41)
        self.assertEqual((self.rows()[0]["status"], self.zalo.sent), ("skipped", []))

    def test_criterion_11_a_sender_who_is_no_longer_allowed_under_1_is_skipped(self):
        self.arrive(0, "a")
        self.at(2)
        deliver_pending(self.conn, self.root / "photos", self.fetch, self.replies)
        self.at(40)
        self.replies.close_windows(self.conn, self.clock())
        self.replies = Replies("1", {}, self.clock)
        self.tick(41)
        self.assertEqual((self.rows()[0]["status"], self.zalo.sent), ("skipped", []))


class TestSlice2EndToEnd(unittest.TestCase):
    """Slice 2's story through the real receiver loop: one `python -m hasc.zalo --once` per poll."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.addCleanup(gc.collect)
        self.root = Path(tmp.name)
        self.clock, self.zalo = Clock(), FakeZalo()
        self.start = self.clock.now
        patch_clock(self, self.clock)
        env = mock.patch.dict(os.environ, {"HASC_DB_PATH": str(self.root / "hasc.db")})
        env.start()
        self.addCleanup(env.stop)
        self.conn = get_connection(self.root / "hasc.db")
        self.addCleanup(self.conn.close)
        self.files = {}

    def fetch(self, url):
        answer = self.files[url]
        if isinstance(answer, Exception):
            raise answer
        return answer

    def run_receiver(self, seconds, *events, mode="1"):
        self.clock.now = self.start + timedelta(seconds=seconds)
        self.zalo.updates = list(events)
        with mock.patch("builtins.print"):
            code = zalo_main.main(["--once", "--photos-dir", str(self.root / "photos")],
                                  settings=(TOKEN, {("PRIVATE", PILOT): 0}, None), call=self.zalo, fetch=self.fetch,
                                  clock=self.clock, mode=mode)
        self.assertEqual(code, 0)

    def photo(self, mid, shade=None, answer=None):
        url = f"https://zalo.example/{mid}"
        self.files[url] = answer if answer is not None else jpeg((shade, shade, shade))
        return photo_event(PILOT, mid=mid, url=url)

    def test_e2e_slice_2_three_photos_a_resend_and_a_failing_url_give_one_receipt_one_b9_one_c4(self):
        self.run_receiver(0, self.photo("a", 10))
        self.run_receiver(10, self.photo("b", 20))
        self.run_receiver(20, self.photo("c", 30))
        self.run_receiver(25, self.photo("a-again", 10))
        self.run_receiver(27, self.photo("broken", answer=ZaloError("tải ảnh: HTTP 403")))
        self.assertEqual(self.zalo.texts(PILOT), [], "the window is open: nothing yet")
        self.run_receiver(28)
        self.run_receiver(29)  # third failed try: C4
        self.assertEqual(self.zalo.texts(PILOT), [FAILED])
        self.run_receiver(54)
        self.assertEqual(self.zalo.texts(PILOT), [FAILED])
        self.run_receiver(60)  # restart: a new process; 27 + 30 s have passed
        self.assertEqual(self.zalo.texts(PILOT), [FAILED, "Đã nhận 3 ảnh ✓", DUPLICATE])
        self.run_receiver(61)
        self.run_receiver(500)
        self.assertEqual(self.zalo.texts(PILOT), [FAILED, "Đã nhận 3 ảnh ✓", DUPLICATE], "each text is sent once")
        self.assertEqual([r[0] for r in self.conn.execute("SELECT status FROM notifications")], ["sent"] * 3)

    def test_e2e_slice_2_a_restart_mid_window_queues_the_receipt_once_and_switch_0_skips_a_queued_one(self):
        self.run_receiver(0, self.photo("a", 10))
        self.run_receiver(5, self.photo("b", 20))
        self.run_receiver(6)
        self.run_receiver(7)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM notifications").fetchone()[0], 0, "window still open")
        self.zalo.errors = [error()]  # the first send fails, so the receipt waits in the outbox
        self.run_receiver(40)
        self.assertEqual(self.conn.execute("SELECT key, status FROM notifications").fetchall()[0][1], "waiting")
        self.run_receiver(41, mode="0")  # replies switched off and the service restarted
        self.assertEqual([tuple(r) for r in self.conn.execute("SELECT status FROM notifications")], [("skipped",)])
        self.run_receiver(200, mode="1")
        self.assertEqual((self.zalo.sent, self.conn.execute("SELECT COUNT(*) FROM notifications").fetchone()[0]), ([], 1))


if __name__ == "__main__":
    unittest.main()
