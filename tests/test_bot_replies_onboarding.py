"""Bot replies, slice 1 (spec 012 criteria 6, 7, 8, 9): welcome, join confirm, revoked senders, outbox crash rules.

File-backed database, fake clock, fake Zalo server. Test names carry the criterion number.
"""
from datetime import timedelta
import gc
import io
import os
from pathlib import Path
import tempfile
import unittest
from unittest import mock

from hasc import notify
from hasc.db import create_user, get_connection
from hasc.web.security import hash_password
from hasc.zalo import __main__ as zalo_main, receiver
from hasc.zalo.join import is_approved_sender, restore_sender, revoke_sender, set_join_code, try_join
from hasc.zalo.receiver import poll_once, store_event
from hasc.zalo.replies import Replies, joined_text, welcome_text
from tests.replies_kit import (
    TOKEN, Clock, FakeZalo, Kill, error, jpeg, patch_clock, photo_event, text_event,
)

NEW = "u-worker-88881"
OTHER = "u-worker-88882"
CODE = "HASC2026"


class RepliesCase(unittest.TestCase):
    mode = "1"
    sources = None

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.addCleanup(gc.collect)
        self.root = Path(tmp.name)
        self.clock, self.zalo = Clock(), FakeZalo()
        patch_clock(self, self.clock)
        self.conn = self.reopen()
        self.admin = create_user(self.conn, "admin_u", hash_password("pass"), role="admin", active=1, is_owner=1)
        set_join_code(self.conn, CODE, self.admin, self.clock.iso())
        self.replies = self.new_replies()

    def reopen(self):
        conn = get_connection(self.root / "hasc.db")
        self.addCleanup(conn.close)
        return conn

    def new_replies(self):
        return Replies(self.mode, dict(self.sources or {}), self.clock)

    def restart(self):
        """The receiver process dies and starts again: a new connection, new settings, empty memory."""
        self.conn = self.reopen()
        self.replies = self.new_replies()

    def poll(self, *events, limiter=None):
        self.zalo.updates = list(events)
        poll_once(self.conn, TOKEN, self.replies.sources, self.root / "photos", call=self.zalo,
                  fetch=lambda url: jpeg(), limiter=limiter, replies=self.replies)

    def rows(self, where="1"):
        return [dict(r) for r in self.conn.execute(f"SELECT * FROM notifications WHERE {where} ORDER BY id")]

    def status_of(self, key):
        return self.conn.execute("SELECT status FROM notifications WHERE key = ?", (key,)).fetchone()["status"]


class TestCriterion6Welcome(RepliesCase):
    def test_criterion_06_welcome_by_text_with_name_once_and_never_again(self):
        self.poll(text_event(NEW, "xin chào", name="Anh Hùng"))
        self.assertEqual(self.zalo.sent, [(NEW, welcome_text("Anh Hùng"))])
        self.assertIn("Xin chào Anh Hùng! 👋", self.zalo.sent[0][1])
        self.assertNotIn(CODE, self.zalo.sent[0][1])
        self.poll(text_event(NEW, "alo", mid="t2"), text_event(NEW, "sai-ma", mid="t3"), photo_event(NEW, mid="p1"))
        self.restart()
        self.poll(text_event(NEW, "alo", mid="t4"))
        self.assertEqual(len(self.zalo.sent), 1)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM zalo_inbox").fetchone()[0], 0, "a photo before joining is not stored")

    def test_criterion_06_welcome_by_photo_without_a_display_name(self):
        self.poll(photo_event(NEW, name=""))
        self.assertEqual(self.zalo.sent, [(NEW, welcome_text(None))])
        self.assertTrue(self.zalo.sent[0][1].startswith("Xin chào! 👋 Đây là trợ lý nhận ảnh báo cáo sản xuất của HASC."))

    def test_criterion_06_welcome_ends_once_even_when_it_failed(self):
        self.zalo.errors = [error("uncertain")]
        self.poll(text_event(NEW, "xin chào"))
        self.assertEqual(self.zalo.sent, [])
        self.assertEqual(self.status_of(f"reply:welcome:{NEW}"), "failed")
        self.clock.advance(minutes=30)
        self.poll(text_event(NEW, "alo", mid="t2"))
        self.assertEqual(self.zalo.sent, [])
        self.assertEqual(len(self.rows()), 1)

    def test_criterion_06_no_welcome_when_joining_is_off_or_for_known_senders(self):
        stickers = {"event_name": "message.sticker.received", "message": text_event(NEW, "")["message"]}
        self.poll(stickers)
        self.assertEqual(self.rows(), [], "only a text or a photo earns the welcome")
        set_join_code(self.conn, "", self.admin, self.clock.iso())
        self.poll(text_event(NEW, "xin chào"))
        self.assertEqual(self.rows(), [], "A8: joining off, no welcome")
        set_join_code(self.conn, CODE, self.admin, self.clock.iso())
        self.replies.sources.update({("PRIVATE", "u-staging"): 1, ("PRIVATE", "u-pilot"): 0})
        self.poll(text_event("u-staging", "alo"), text_event("u-pilot", "alo"), photo_event("u-pilot", mid="p9"))
        self.assertEqual([r["key"] for r in self.rows() if "welcome" in r["key"]], [])
        self.poll(text_event(NEW, CODE, mid="t-join"))  # NEW is approved now
        self.poll(text_event(NEW, "alo", mid="t2"))
        revoke_sender(self.conn, self.conn.execute("SELECT id FROM zalo_senders").fetchone()["id"], self.admin, self.clock.iso())
        self.poll(text_event(NEW, "alo", mid="t3"), photo_event(NEW, mid="p2"))
        self.assertEqual([r["key"] for r in self.rows() if "welcome" in r["key"]], [], "approved and revoked senders get none")

    def test_criterion_06_first_message_with_the_right_code_gets_the_confirm_only(self):
        self.poll(text_event(NEW, CODE, name="Anh Hùng"))
        self.assertEqual(self.zalo.sent, [(NEW, joined_text("Anh Hùng"))])
        self.poll(text_event(NEW, "alo", mid="t2"))
        self.assertEqual(len(self.zalo.sent), 1)

    def test_criterion_06_welcome_ends_skipped_when_the_sender_joins_before_the_drain(self):
        store_event(self.conn, text_event(NEW, "xin chào"), {}, replies=self.replies)
        self.assertEqual(self.status_of(f"reply:welcome:{NEW}"), "queued")
        store_event(self.conn, text_event(NEW, CODE, mid="t2"), {}, replies=self.replies)
        self.replies.drain(self.conn, TOKEN, self.zalo)
        self.assertEqual(self.status_of(f"reply:welcome:{NEW}"), "skipped")
        self.assertEqual(self.zalo.texts(), [joined_text("Công nhân A")])

    def test_criterion_06_welcome_ends_skipped_when_joining_is_turned_off_before_the_drain(self):
        store_event(self.conn, text_event(NEW, "xin chào"), {}, replies=self.replies)
        set_join_code(self.conn, "", self.admin, self.clock.iso())
        self.replies.drain(self.conn, TOKEN, self.zalo)
        self.assertEqual(self.status_of(f"reply:welcome:{NEW}"), "skipped")
        self.assertEqual(self.zalo.sent, [])


class TestCriterion6SwitchOff(RepliesCase):
    def test_criterion_06_no_welcome_under_0_or_staging(self):
        for mode in ("0", "staging"):
            self.mode = mode
            self.replies = self.new_replies()
            self.poll(text_event(NEW, "xin chào", mid=f"t-{mode}"))
            self.assertEqual(self.rows(), [], mode)


class TestCriterion7Confirm(RepliesCase):
    def test_criterion_07_confirm_text_with_and_without_a_name_to_the_chat_or_the_sender(self):
        self.poll(text_event(NEW, CODE, name="Anh Hùng", chat_id="chat-77"))
        self.poll(text_event(OTHER, CODE, name=""))
        self.assertEqual(self.zalo.sent, [
            ("chat-77", "Đã kích hoạt ✓ Cảm ơn Anh Hùng! Từ giờ bạn chỉ cần chụp và gửi ảnh phiếu sản xuất vào đây."),
            (OTHER, "Đã kích hoạt ✓ Cảm ơn bạn! Từ giờ bạn chỉ cần chụp và gửi ảnh phiếu sản xuất vào đây.")])
        event = text_event("u-worker-88883", CODE, mid="t5")
        del event["message"]["chat"]["id"]
        self.poll(event)
        self.assertEqual(self.zalo.sent[-1][0], "u-worker-88883")
        self.assertEqual(self.rows("key LIKE 'reply:joined:u-worker-88883:%'")[0]["key"], "reply:joined:u-worker-88883:t5")

    def test_criterion_07_confirm_is_queued_with_the_activation_not_sent_directly(self):
        self.assertEqual(try_join(self.conn, text_event(NEW, CODE), {}), "joined")
        self.assertTrue(is_approved_sender(self.conn, NEW))
        self.assertEqual([r["status"] for r in self.rows()], ["queued"])
        self.assertEqual(self.zalo.sent, [])

    def test_criterion_07_a_kill_after_the_activation_and_before_the_claim_sends_once_after_the_restart(self):
        try_join(self.conn, text_event(NEW, CODE), {})
        self.restart()
        self.poll()
        self.poll()
        self.assertEqual(len(self.zalo.sent), 1)
        self.assertEqual(self.rows()[0]["status"], "sent")

    def test_criterion_07_a_kill_after_the_claim_ends_failed_at_the_next_drain_and_is_not_sent_twice(self):
        try_join(self.conn, text_event(NEW, CODE), {})
        self.zalo.during = lambda: (_ for _ in ()).throw(Kill())
        with self.assertRaises(Kill):
            self.replies.drain(self.conn, TOKEN, self.zalo)
        self.assertEqual(self.rows()[0]["status"], "sending")
        self.zalo.during = None
        self.restart()
        self.poll()
        self.assertEqual(self.rows()[0]["status"], "failed")
        self.assertEqual(self.zalo.sent, [])

    def test_criterion_07_revoked_before_the_drain_ends_skipped(self):
        try_join(self.conn, text_event(NEW, CODE), {})
        revoke_sender(self.conn, self.conn.execute("SELECT id FROM zalo_senders").fetchone()["id"], self.admin, self.clock.iso())
        self.replies.drain(self.conn, TOKEN, self.zalo)
        self.assertEqual(self.rows()[0]["status"], "skipped")
        self.assertEqual(self.zalo.sent, [])

    def test_criterion_07_confirm_goes_out_under_every_switch(self):
        for mode, sender in (("0", NEW), ("staging", OTHER)):
            self.mode = mode
            self.replies = self.new_replies()
            self.poll(text_event(sender, CODE, mid=f"t-{mode}"))
        self.assertEqual(self.zalo.texts(NEW) + self.zalo.texts(OTHER), [joined_text("Công nhân A")] * 2)


class TestCriterion8Revoked(RepliesCase):
    def test_criterion_08_admin_reactivation_on_the_ai_page_works_and_the_code_does_not(self):
        self.poll(text_event(NEW, CODE))
        row_id = self.conn.execute("SELECT id FROM zalo_senders").fetchone()["id"]
        revoke_sender(self.conn, row_id, self.admin, self.clock.iso())
        before = self.rows()
        self.poll(text_event(NEW, CODE, mid="t2"), photo_event(NEW, mid="p1"))
        self.assertEqual((self.rows(), is_approved_sender(self.conn, NEW)), (before, False))
        restore_sender(self.conn, row_id, self.admin, self.clock.iso())
        self.assertTrue(is_approved_sender(self.conn, NEW))


class TestCriterion9CrashAndRetry(RepliesCase):
    mode = "0"  # only the confirm: the simplest reply to send

    def queue_confirm(self, sender=NEW):
        try_join(self.conn, text_event(sender, CODE, mid=f"t-{sender}"), {})
        return f"reply:joined:{sender}:t-{sender}"

    def test_criterion_09_a_kill_after_the_queue_and_a_kill_before_the_claim_lose_nothing(self):
        key = self.queue_confirm()
        self.restart()
        self.replies.drain(self.conn, TOKEN, self.zalo)
        self.assertEqual((self.status_of(key), len(self.zalo.sent)), ("sent", 1))

    def test_criterion_09_a_kill_after_the_claim_before_the_call_is_not_sent_and_not_retried(self):
        key = self.queue_confirm()
        real = notify._verdict
        seen = []

        def kill_on_second_look(row, now, judge):
            seen.append(row["id"])
            if len(seen) == 2:  # the look right after the claim
                raise Kill()
            return real(row, now, judge)

        with mock.patch.object(notify, "_verdict", kill_on_second_look), self.assertRaises(Kill):
            self.replies.drain(self.conn, TOKEN, self.zalo)
        self.assertEqual((self.status_of(key), self.zalo.attempts), ("sending", []))
        self.restart()
        self.replies.drain(self.conn, TOKEN, self.zalo)
        self.clock.advance(minutes=10)
        self.replies.drain(self.conn, TOKEN, self.zalo)
        self.assertEqual((self.status_of(key), self.zalo.sent), ("failed", []))

    def test_criterion_09_a_kill_after_zalo_accepted_is_never_sent_again(self):
        key = self.queue_confirm()
        self.zalo.after_accept = lambda: (_ for _ in ()).throw(Kill())
        with self.assertRaises(Kill):
            self.replies.drain(self.conn, TOKEN, self.zalo)
        self.zalo.after_accept = None
        self.restart()
        for _ in range(3):
            self.clock.advance(minutes=6)
            self.replies.drain(self.conn, TOKEN, self.zalo)
        self.assertEqual((self.status_of(key), len(self.zalo.sent)), ("failed", 1))

    def test_criterion_09_an_exception_after_the_claim_while_running_fails_the_row_within_5_minutes(self):
        key = self.queue_confirm()
        real_save = notify._save

        def broken_save(*args, **kwargs):
            raise RuntimeError("database is locked")

        with mock.patch.object(notify, "_save", broken_save):
            self.replies.step(self.conn, TOKEN, self.zalo)  # the receiver survives the exception
        self.assertEqual(self.status_of(key), "sending")
        self.clock.advance(minutes=4, seconds=59)
        self.replies.drain(self.conn, TOKEN, self.zalo)
        self.assertEqual(self.status_of(key), "sending", "a claim younger than 5 minutes may still be in flight")
        self.clock.advance(seconds=2)
        self.replies.drain(self.conn, TOKEN, self.zalo)
        self.assertEqual((self.status_of(key), len(self.zalo.sent)), ("failed", 1), "sent once, never again")
        self.assertIs(notify._save, real_save)

    def test_criterion_09_zalo_error_is_retried_once_at_the_first_drain_a_minute_later(self):
        key = self.queue_confirm()
        self.zalo.errors = [error(), error()]
        self.replies.drain(self.conn, TOKEN, self.zalo)
        self.assertEqual(self.status_of(key), "waiting")
        self.clock.advance(seconds=59)
        self.replies.drain(self.conn, TOKEN, self.zalo)
        self.assertEqual(len(self.zalo.attempts), 1)
        self.clock.advance(seconds=1)
        self.replies.drain(self.conn, TOKEN, self.zalo)
        self.assertEqual((self.status_of(key), len(self.zalo.attempts)), ("failed", 2), "max 2 attempts")
        self.clock.advance(minutes=30)
        self.replies.drain(self.conn, TOKEN, self.zalo)
        self.assertEqual(len(self.zalo.attempts), 2)

    def test_criterion_09_zalo_error_then_success_on_the_retry(self):
        key = self.queue_confirm()
        self.zalo.errors = [error()]
        self.replies.drain(self.conn, TOKEN, self.zalo)
        self.clock.advance(minutes=1)
        self.replies.drain(self.conn, TOKEN, self.zalo)
        self.assertEqual((self.status_of(key), len(self.zalo.sent)), ("sent", 1))

    def test_criterion_09_an_uncertain_send_is_not_retried(self):
        key = self.queue_confirm()
        self.zalo.errors = [error("uncertain")]
        self.replies.drain(self.conn, TOKEN, self.zalo)
        self.clock.advance(hours=1)
        self.replies.drain(self.conn, TOKEN, self.zalo)
        self.assertEqual((self.status_of(key), len(self.zalo.attempts), self.zalo.sent), ("failed", 1, []))

    def drain_through_http(self, answers):
        """Drain with the real `call` against a fake HTTP server that answers each send with the next body."""
        seen = []

        def server(request, timeout=None):
            self.assertTrue(request.full_url.endswith("/sendMessage"))
            seen.append(request.data)
            return io.BytesIO(answers[len(seen) - 1])

        with mock.patch.object(receiver.urllib.request, "urlopen", server):
            self.replies.drain(self.conn, TOKEN, receiver.call)
            self.clock.advance(minutes=1)
            self.replies.drain(self.conn, TOKEN, receiver.call)
            self.clock.advance(hours=1)
            self.replies.drain(self.conn, TOKEN, receiver.call)
        return seen

    def test_criterion_09_f02_an_answer_that_is_not_a_json_object_is_one_attempt_and_never_retried(self):
        for number, body in enumerate((b"[]", b"{}", b'"ok"', b"null", b"1")):
            with self.subTest(body=body):
                key = self.queue_confirm(f"u-worker-9000{number}")
                seen = self.drain_through_http([body, b'{"ok": true}', b'{"ok": true}'])
                self.assertEqual((self.status_of(key), len(seen)), ("failed", 1))

    def test_criterion_09_f02_a_refusal_with_ok_false_is_still_retried_once(self):
        key = self.queue_confirm()
        refusal = b'{"ok": false, "error_code": 400}'
        seen = self.drain_through_http([refusal, refusal, refusal])
        self.assertEqual((self.status_of(key), len(seen)), ("failed", 2), "a real refusal: max 2 attempts")
        key = self.queue_confirm(OTHER)
        seen = self.drain_through_http([refusal, b'{"ok": true, "result": {}}'])
        self.assertEqual((self.status_of(key), len(seen)), ("sent", 2))

    def test_criterion_09_f02_only_a_send_treats_an_odd_answer_as_uncertain(self):
        def answer(body):
            return mock.patch.object(receiver.urllib.request, "urlopen", lambda request, timeout=None: io.BytesIO(body))

        with answer(b"{}"):
            with self.assertRaises(receiver.ZaloUncertain):
                receiver.call(TOKEN, "sendMessage", {})
            with self.assertRaises(receiver.ZaloError) as raised:
                receiver.call(TOKEN, "getUpdates", {})
            self.assertNotIsInstance(raised.exception, receiver.ZaloUncertain)
        with answer(b'{"ok": false, "error_code": 400}'):
            with self.assertRaises(receiver.ZaloError) as raised:
                receiver.call(TOKEN, "sendMessage", {})
            self.assertNotIsInstance(raised.exception, receiver.ZaloUncertain)

    def test_criterion_09_r2_01_getwebhookinfo_with_an_odd_200_is_still_no_webhook(self):
        for body in (b'{"error_code": 404}', b'{"ok": false, "error_code": 404}'):
            with self.subTest(body=body):
                with mock.patch.object(receiver.urllib.request, "urlopen", lambda request, timeout=None: io.BytesIO(body)):
                    self.assertIsNone(receiver.call(TOKEN, "getWebhookInfo"))
        for body in (b"{}", b"[]"):
            with self.subTest(body=body):
                with mock.patch.object(receiver.urllib.request, "urlopen", lambda request, timeout=None: io.BytesIO(body)):
                    with self.assertRaises(receiver.ZaloUncertain):
                        receiver.call(TOKEN, "sendMessage", {})

    def test_criterion_09_a_reply_two_hours_old_is_not_sent_and_one_at_2am_is(self):
        old = self.queue_confirm(NEW)
        self.clock.advance(hours=2)
        self.replies.drain(self.conn, TOKEN, self.zalo)
        self.assertEqual((self.status_of(old), self.zalo.sent), ("expired", []))
        self.clock.now = self.clock.now.replace(hour=19, minute=0)  # 02:00 the next night, Vietnam time
        self.assertEqual(self.clock.now.astimezone(notify.VN).hour, 2)
        night = self.queue_confirm(OTHER)
        self.clock.advance(minutes=1)
        self.replies.drain(self.conn, TOKEN, self.zalo)
        self.assertEqual((self.status_of(night), self.zalo.sent), ("sent", [(OTHER, joined_text("Công nhân A"))]))

    def test_criterion_09_the_watchdog_scope_never_sends_a_reply(self):
        key = self.queue_confirm()
        notify.send_due(self.conn, TOKEN, call=self.zalo, clock=self.clock)
        self.assertEqual((self.status_of(key), self.zalo.sent), ("queued", []))


class TestSlice1EndToEnd(unittest.TestCase):
    """The story of slice 1 through the real receiver loop (`python -m hasc.zalo`, one poll per run)."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.addCleanup(gc.collect)
        self.root = Path(tmp.name)
        self.clock, self.zalo = Clock(), FakeZalo()
        patch_clock(self, self.clock)
        env = mock.patch.dict(os.environ, {"HASC_DB_PATH": str(self.root / "hasc.db")})
        env.start()
        self.addCleanup(env.stop)
        self.conn = get_connection(self.root / "hasc.db")
        self.addCleanup(self.conn.close)
        admin = create_user(self.conn, "admin_u", hash_password("pass"), role="admin", active=1, is_owner=1)
        set_join_code(self.conn, CODE, admin, self.clock.iso())
        self.admin = admin

    def run_receiver(self, *events):
        """One start of the receiver: one poll, then exit (a restart is the next call)."""
        self.zalo.updates = list(events)
        with mock.patch("builtins.print"):
            code = zalo_main.main(["--once", "--photos-dir", str(self.root / "photos")],
                                  settings=(TOKEN, {}, None), call=self.zalo, fetch=lambda url: jpeg(),
                                  clock=self.clock, mode="1")
        self.assertEqual(code, 0)

    def test_e2e_slice_1_new_worker_gets_welcome_then_confirm_once_each(self):
        self.run_receiver(photo_event(NEW, name="Anh Hùng"))
        self.assertEqual(self.zalo.sent, [(NEW, welcome_text("Anh Hùng"))])
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM zalo_inbox").fetchone()[0], 0)

        self.run_receiver(text_event(NEW, "sai-ma", mid="t2", name="Anh Hùng"))
        self.assertEqual(len(self.zalo.sent), 1, "a wrong code is silent")

        self.run_receiver(text_event(NEW, CODE, mid="t3", name="Anh Hùng"))
        self.assertEqual(self.zalo.sent[1:], [(NEW, joined_text("Anh Hùng"))])
        self.assertTrue(is_approved_sender(self.conn, NEW))

        self.run_receiver()
        self.run_receiver(text_event(NEW, "alo", mid="t4"))
        self.assertEqual(len(self.zalo.sent), 2, "a restart and a later message send nothing new")

        row_id = self.conn.execute("SELECT id FROM zalo_senders").fetchone()["id"]
        revoke_sender(self.conn, row_id, self.admin, self.clock.iso())
        before = self.conn.execute("SELECT COUNT(*) FROM notifications").fetchone()[0]
        self.run_receiver(text_event(NEW, CODE, mid="t5"), photo_event(NEW, mid="p2"))
        self.assertEqual((len(self.zalo.sent), self.conn.execute("SELECT COUNT(*) FROM notifications").fetchone()[0]),
                         (2, before))
        self.assertEqual(sorted(r["status"] for r in self.conn.execute("SELECT status FROM notifications")),
                         ["sent", "sent"])


if __name__ == "__main__":
    unittest.main()
