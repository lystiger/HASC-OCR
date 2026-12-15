"""Zalo QR factory join-code onboarding (zalo-qr-join-spec.md r2, criteria 1-8 and 11; 9-10 void with /zalo/cho-xep).

Made-up data and fake transports only.
"""
import gc
import io
import json
from pathlib import Path
import re
import shutil
import sqlite3
import tempfile
import unittest

from fastapi.testclient import TestClient
from PIL import Image

from hasc.db import create_user, get_connection
from hasc.db.migrations import get_migrations_dir, migrate
from hasc.web.app import create_app
from hasc.web.security import hash_password
from hasc.zalo.__main__ import settings_from_env
from hasc.zalo.join import (
    WrongCodeLimiter,
    try_join,
    get_join_code,
    is_approved_sender,
    set_join_code,
)
from hasc.zalo.replies import Replies, joined_text
from hasc.zalo.receiver import beat, deliver_pending, poll_once, store_event

TOKEN = "123456:fake-token"
STAGING_USER = "u-staging-99999"
NEW_WORKER = "u-worker-88881"
OTHER_WORKER = "u-worker-88882"
FUTURE_MS = 4102444800000  # 2100-01-01, always after a revoke made now
SIGNED = "https://zalo.example/p.jpg?sig=secret"


def text_event(sender_id, text, mid="t1", chat_type="PRIVATE", name="Công nhân A", date=1762850000000):
    return {
        "event_name": "message.text.received",
        "message": {
            "message_id": mid,
            "date": date,
            "from": {"id": sender_id, "display_name": name, "is_bot": False},
            "chat": {"id": sender_id if chat_type == "PRIVATE" else "g-1", "chat_type": chat_type},
            "text": text,
        },
    }


def photo_event(sender_id, mid="p1", name="Công nhân A"):
    return {
        "event_name": "message.image.received",
        "message": {
            "message_id": mid,
            "date": 1762850001000,
            "from": {"id": sender_id, "display_name": name, "is_bot": False},
            "chat": {"id": sender_id, "chat_type": "PRIVATE"},
            "photo_url": SIGNED,
        },
    }


def jpeg(color=(200, 200, 200), size=(60, 40)):
    out = io.BytesIO()
    Image.new("RGB", size, color).save(out, "JPEG")
    return out.getvalue()


class TestZaloQrJoin(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.addCleanup(gc.collect)
        self.db_path = Path(self.tmp.name) / "hasc.db"
        self.photos = Path(self.tmp.name) / "photos"
        self.conn = get_connection(self.db_path)
        self.addCleanup(self.conn.close)
        beat(self.conn, started=True)
        self.admin_id = create_user(self.conn, "admin_u", hash_password("pass"), role="admin", active=1, is_owner=1)
        create_user(self.conn, "boss_u", hash_password("pass"), role="boss", active=1)
        create_user(self.conn, "emp_u", hash_password("pass"), role="employee", active=1)
        create_user(self.conn, "op_u", hash_password("pass"), role="operator", active=1)
        self.app = create_app(db_path=self.db_path, photos_dir=self.photos)

    def outbox(self):
        return [tuple(r) for r in self.conn.execute("SELECT key, chat_id FROM notifications ORDER BY id")]

    def client(self, username):
        c = TestClient(self.app)
        self.assertEqual(c.post("/api/login", json={"username": username, "password": "pass"}).status_code, 200)
        return c

    def test_criterion_01_valid_join_confirms_once_and_allows_silent_photos(self):
        set_join_code(self.conn, "HASC2026", self.admin_id, "2026-11-30T08:00:00+00:00")
        sent = []

        def fake_call(token, method, payload=None, timeout=None):
            if method == "getUpdates":
                return [
                    text_event(NEW_WORKER, "  hasc2026  ", mid="t1", name="Anh Hùng"),
                    photo_event(NEW_WORKER, mid="p1", name="Anh Hùng"),
                ]
            sent.append((method, payload))
            return {"message_id": "ack1"}

        poll_once(self.conn, TOKEN, {}, self.photos, call=fake_call, fetch=lambda u: jpeg(), replies=Replies())
        self.assertEqual(len(sent), 1)
        self.assertEqual(sent[0], ("sendMessage", {"chat_id": NEW_WORKER, "text": joined_text("Anh Hùng")}))
        self.assertTrue(is_approved_sender(self.conn, NEW_WORKER))
        sender = self.conn.execute("SELECT * FROM zalo_senders WHERE sender_id = ?", (NEW_WORKER,)).fetchone()
        self.assertEqual(sender["active"], 1)
        self.assertEqual(sender["display_name"], "Anh Hùng")
        self.assertIsNotNone(sender["last_photo_at"])
        inbox = self.conn.execute("SELECT staging, status, sender_id FROM zalo_inbox").fetchall()
        self.assertEqual([tuple(r) for r in inbox], [(0, "delivered", NEW_WORKER)])

    def test_criterion_02_approved_sender_persists_across_code_rotation_clearing_and_restart(self):
        set_join_code(self.conn, "HASC2026", self.admin_id, "2026-11-30T08:00:00+00:00")
        self.assertEqual(store_event(self.conn, text_event(NEW_WORKER, "HASC2026"), {}), "joined")
        set_join_code(self.conn, "NEWCODE9", self.admin_id, "2026-11-30T09:00:00+00:00")
        set_join_code(self.conn, "", self.admin_id, "2026-11-30T10:00:00+00:00")
        self.assertEqual(get_join_code(self.conn), "")

        # Simulate process restart by opening a fresh SQLite connection
        fresh = get_connection(self.db_path)
        self.addCleanup(fresh.close)
        self.assertTrue(is_approved_sender(fresh, NEW_WORKER))
        sent = []
        poll_once(
            fresh, TOKEN, {}, self.photos,
            call=lambda t, m, p=None, timeout=None: [photo_event(NEW_WORKER, mid="p2")] if m == "getUpdates" else sent.append((m, p)),
            fetch=lambda u: jpeg((50, 100, 150)), replies=Replies(),
        )
        self.assertEqual([p["text"] for m, p in sent], [joined_text("Công nhân A")],
                         "the photo after the restart sends nothing; only the queued confirm goes out")
        rows = fresh.execute("SELECT message_id, staging, status FROM zalo_inbox").fetchall()
        self.assertEqual([tuple(r) for r in rows], [("p2", 0, "delivered")])

    def test_criterion_03_admin_revoke_and_restore_and_rejoin(self):
        set_join_code(self.conn, "HASC2026", self.admin_id, "2026-11-30T08:00:00+00:00")
        store_event(self.conn, text_event(NEW_WORKER, "HASC2026"), {})
        row_id = self.conn.execute("SELECT id FROM zalo_senders WHERE sender_id = ?", (NEW_WORKER,)).fetchone()["id"]
        admin = self.client("admin_u")

        # Revoke -> photo ignored silently
        self.assertEqual(admin.post(f"/ai/zalo/senders/{row_id}/revoke", follow_redirects=False).status_code, 303)
        self.assertFalse(is_approved_sender(self.conn, NEW_WORKER))
        self.assertEqual(store_event(self.conn, photo_event(NEW_WORKER, mid="p-blocked"), {}), "ignored")
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM zalo_inbox").fetchone()[0], 0)
        self.assertGreaterEqual(self.conn.execute("SELECT ignored_events FROM zalo_receiver").fetchone()[0], 1)

        # Admin restore -> photo accepted again
        self.assertEqual(admin.post(f"/ai/zalo/senders/{row_id}/restore", follow_redirects=False).status_code, 303)
        self.assertTrue(is_approved_sender(self.conn, NEW_WORKER))
        self.assertEqual(store_event(self.conn, photo_event(NEW_WORKER, mid="p-ok"), {}), "new")

        # Revoke again -> the join code no longer reactivates (R8); only the admin's restore does
        admin.post(f"/ai/zalo/senders/{row_id}/revoke", follow_redirects=False)
        self.assertEqual(store_event(self.conn, text_event(NEW_WORKER, "HASC2026", mid="t-rejoin", date=FUTURE_MS), {}), "ignored")
        self.assertFalse(is_approved_sender(self.conn, NEW_WORKER))

    def test_criterion_08_revoked_sender_with_the_right_code_stays_revoked_and_nothing_is_written(self):
        set_join_code(self.conn, "HASC2026", self.admin_id, "2026-11-30T08:00:00+00:00")
        self.assertEqual(store_event(self.conn, text_event(NEW_WORKER, "HASC2026", mid="t1"), {}), "joined")
        row_id = self.conn.execute("SELECT id FROM zalo_senders WHERE sender_id = ?", (NEW_WORKER,)).fetchone()["id"]
        admin = self.client("admin_u")
        admin.post(f"/ai/zalo/senders/{row_id}/revoke", follow_redirects=False)
        before = (self.outbox(), self.conn.execute("SELECT COUNT(*) FROM events").fetchone()[0],
                  tuple(self.conn.execute("SELECT * FROM zalo_senders").fetchone()))
        limiter = WrongCodeLimiter(limit=0)  # even a sender the limiter already blocks gets `revoked`, not `rate_limited`
        for mid, date in (("t1", 1762850000000), ("t2", FUTURE_MS)):
            event = text_event(NEW_WORKER, "HASC2026", mid=mid, date=date)
            self.assertEqual(try_join(self.conn, event, {}, limiter=limiter), "revoked")
            self.assertEqual(store_event(self.conn, event, {}, limiter=limiter), "ignored")
        undated = text_event(NEW_WORKER, "HASC2026", mid="t3")
        undated["message"].pop("date")
        self.assertEqual(store_event(self.conn, undated, {}), "ignored")
        self.assertFalse(is_approved_sender(self.conn, NEW_WORKER))
        after = (self.outbox(), self.conn.execute("SELECT COUNT(*) FROM events").fetchone()[0],
                 tuple(self.conn.execute("SELECT * FROM zalo_senders").fetchone()))
        self.assertEqual(before, after)
        self.assertEqual(limiter._attempts, {})
        self.assertEqual(store_event(self.conn, photo_event(NEW_WORKER, mid="p-blocked"), {}), "ignored")
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM zalo_inbox").fetchone()[0], 0)
        admin.post(f"/ai/zalo/senders/{row_id}/restore", follow_redirects=False)
        self.assertEqual(store_event(self.conn, photo_event(NEW_WORKER, mid="p-ok"), {}), "new")

    def test_criterion_08_env_listed_sender_revoked_in_the_database_still_has_photos_stored(self):
        set_join_code(self.conn, "HASC2026", self.admin_id, "2026-11-30T08:00:00+00:00")
        store_event(self.conn, text_event(NEW_WORKER, "HASC2026"), {})
        self.conn.execute("UPDATE zalo_senders SET active = 0, revoked_at = '2026-12-01T00:00:00+00:00'")
        self.conn.commit()
        sources = {("PRIVATE", NEW_WORKER): 0}
        self.assertEqual(store_event(self.conn, photo_event(NEW_WORKER, mid="p-env"), sources), "new")
        self.assertEqual(try_join(self.conn, text_event(NEW_WORKER, "HASC2026"), sources), "already_approved")

    def test_short_sender_ids_are_never_shown_in_full(self):
        from hasc.zalo.join import mask_id
        self.assertEqual(mask_id("12345"), "…")
        self.assertEqual(mask_id("u-worker-88881"), "…88881")
        set_join_code(self.conn, "HASC2026", self.admin_id, "2026-11-30T08:00:00+00:00")
        store_event(self.conn, text_event("12345", "HASC2026"), {})
        html = self.client("admin_u").get("/ai").text
        self.assertIn("zalo-senders", html)
        self.assertNotIn("…12345", html)

    def test_join_reply_target_and_malformed_events(self):
        set_join_code(self.conn, "HASC2026", self.admin_id, "2026-11-30T08:00:00+00:00")
        kw = {}
        no_chat = text_event(NEW_WORKER, "HASC2026")
        del no_chat["message"]["chat"]["id"]
        self.assertEqual(store_event(self.conn, no_chat, {}, **kw), "joined")
        self.assertEqual(self.conn.execute("SELECT chat_id FROM notifications").fetchone()["chat_id"], NEW_WORKER)
        bad_from = text_event(OTHER_WORKER, "HASC2026")
        bad_from["message"]["from"] = "oops"
        self.assertEqual(store_event(self.conn, bad_from, {}, **kw), "ignored")
        no_id = text_event(OTHER_WORKER, "HASC2026")
        del no_id["message"]["from"]["id"]
        self.assertEqual(store_event(self.conn, no_id, {}, **kw), "ignored")
        self.assertEqual(len(self.outbox()), 1)
        self.assertFalse(is_approved_sender(self.conn, OTHER_WORKER))

    def test_sender_card_sits_inside_zalo_section_after_budget(self):
        html = self.client("admin_u").get("/ai").text
        self.assertLess(html.index("Ngân sách AI hằng tháng"), html.index(">Zalo Bot<"))
        self.assertLess(html.index(">Zalo Bot<"), html.index("Người gửi Zalo &amp; mã tham gia"))

    def test_criterion_04_staging_sender_stays_staging_even_if_sending_join_code(self):
        set_join_code(self.conn, "HASC2026", self.admin_id, "2026-11-30T08:00:00+00:00")
        sources = {("PRIVATE", STAGING_USER): 1}
        res = store_event(self.conn, text_event(STAGING_USER, "HASC2026"), sources)
        self.assertEqual(res, "ignored")
        self.assertEqual(self.outbox(), [])
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM zalo_senders").fetchone()[0], 0)
        self.assertEqual(store_event(self.conn, photo_event(STAGING_USER, mid="p-stg"), sources), "new")
        self.assertEqual(self.conn.execute("SELECT staging FROM zalo_inbox").fetchone()[0], 1)

    def test_criterion_05_wrong_codes_silent_not_stored_and_rate_limited(self):
        set_join_code(self.conn, "HASC2026", self.admin_id, "2026-11-30T08:00:00+00:00")
        now = [1000.0]
        limiter = WrongCodeLimiter(clock=lambda: now[0])
        for i in range(5):
            r = store_event(self.conn, text_event(OTHER_WORKER, f"bi-mat-sai-{i}", mid=f"w{i}"), {}, limiter=limiter)
            self.assertEqual(r, "ignored")
        self.assertEqual(self.outbox(), [])
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM zalo_senders").fetchone()[0], 0)
        dump = "\n".join(self.conn.iterdump())
        self.assertNotIn("bi-mat-sai", dump)

        # 6th attempt within 1 hour: even the right code is ignored
        r = store_event(self.conn, text_event(OTHER_WORKER, "HASC2026", mid="w-right"), {}, limiter=limiter)
        self.assertEqual(r, "ignored")
        self.assertEqual(self.outbox(), [])

        # Past the 1-hour window: right code now succeeds
        now[0] += 3601.0
        r = store_event(self.conn, text_event(OTHER_WORKER, "HASC2026", mid="w-ok"), {}, limiter=limiter)
        self.assertEqual(r, "joined")
        self.assertEqual(len(self.outbox()), 1)

    def test_criterion_06_silent_photos_duplicates_rejections_and_join_confirm_is_queued_not_sent(self):
        set_join_code(self.conn, "HASC2026", self.admin_id, "2026-11-30T08:00:00+00:00")

        # The confirm only queues; a Zalo outage cannot undo the approval
        self.assertEqual(store_event(self.conn, text_event(NEW_WORKER, "HASC2026"), {}), "joined")
        self.assertTrue(is_approved_sender(self.conn, NEW_WORKER))
        self.assertEqual(len(self.outbox()), 1)

        # Already approved sender re-sending code or photos queues nothing more
        sent = self.outbox()
        store_event(self.conn, text_event(NEW_WORKER, "HASC2026", mid="t-again"), {})
        store_event(self.conn, photo_event(NEW_WORKER, mid="p1"), {})
        store_event(self.conn, photo_event(NEW_WORKER, mid="p2"), {})
        store_event(self.conn, photo_event(NEW_WORKER, mid="p3"), {})
        answers = iter([jpeg(), jpeg(), b"not-an-image"])
        deliver_pending(self.conn, self.photos, fetch=lambda u: next(answers))
        self.assertEqual(self.outbox(), sent)
        statuses = [r["status"] for r in self.conn.execute("SELECT status FROM zalo_inbox ORDER BY id")]
        self.assertEqual(statuses, ["delivered", "duplicate", "rejected"])

    def test_criterion_07_admin_permissions_validation_and_secret_masking(self):
        admin = self.client("admin_u")
        boss = self.client("boss_u")
        emp = self.client("emp_u")
        op = self.client("op_u")

        # Invalid codes refused in Vietnamese
        for bad in ("abc", "HAS 2026", "MÃ2026"):
            res = admin.post("/ai/zalo/join-code", data={"join_code": bad, "action": "save"}, follow_redirects=False)
            self.assertEqual(res.status_code, 303)
            self.assertIn("zalo_error=", res.headers["location"])
            self.assertEqual(get_join_code(self.conn), "")

        # Valid code saved; approve a sender
        res = admin.post("/ai/zalo/join-code", data={"join_code": "HASC-2026", "action": "save"}, follow_redirects=False)
        self.assertEqual(res.status_code, 303)
        self.assertEqual(get_join_code(self.conn), "HASC-2026")
        store_event(self.conn, text_event(NEW_WORKER, "HASC-2026", name="Tổ trưởng Bình"), {})
        sid_row = self.conn.execute("SELECT id FROM zalo_senders WHERE sender_id = ?", (NEW_WORKER,)).fetchone()["id"]

        # Admin sees code, masked ID (never raw sender_id) and In mã QR button
        admin_html = admin.get("/ai").text
        self.assertIn("HASC-2026", admin_html)
        self.assertNotIn("Mã hiện tại:", admin_html)
        self.assertIn("/ai/zalo/qr-poster", admin_html)
        self.assertIn("In mã QR", admin_html)
        self.assertIn("Tổ trưởng Bình", admin_html)
        self.assertIn("…" + NEW_WORKER[-5:], admin_html)
        self.assertNotIn(NEW_WORKER, admin_html)
        self.assertNotIn("/zalo/cho-xep", admin_html)

        # Boss sees /ai without join code or senders card; all non-admins get 403 on admin routes
        boss_html = boss.get("/ai").text
        self.assertNotIn("HASC-2026", boss_html)
        self.assertNotIn("Người gửi Zalo &amp; mã tham gia", boss_html)
        self.assertNotIn("/ai/zalo/qr-poster", boss_html)
        self.assertNotIn("HASC-2026", boss.get("/ai/partial").text)
        for non_admin in (boss, emp, op):
            self.assertEqual(non_admin.post("/ai/zalo/join-code", data={"join_code": "XXXX"}).status_code, 403)
            self.assertEqual(non_admin.post(f"/ai/zalo/senders/{sid_row}/revoke").status_code, 403)
            self.assertEqual(non_admin.post(f"/ai/zalo/senders/{sid_row}/restore").status_code, 403)
            self.assertEqual(non_admin.get("/ai/zalo/qr-poster").status_code, 403)
            self.assertEqual(non_admin.get("/ai/zalo/qr-image").status_code, 403)
            self.assertEqual(
                non_admin.post("/ai/zalo/qr-image", files={"qr_image": ("qr.png", jpeg(), "image/jpeg")}).status_code,
                403,
            )

    def test_qr_poster_and_bot_qr_image_upload(self):
        admin = self.client("admin_u")
        self.assertEqual(admin.get("/ai/zalo/qr-image").status_code, 404)

        # Poster works cleanly before QR upload and while join code is off
        poster_empty = admin.get("/ai/zalo/qr-poster")
        self.assertEqual(poster_empty.status_code, 200)
        self.assertIn("Chưa tải ảnh mã QR bot", poster_empty.text)
        self.assertIn("Mã kích hoạt đang tắt", poster_empty.text)
        self.assertIn("window.print()", poster_empty.text)

        # Invalid image upload rejected cleanly
        bad = admin.post(
            "/ai/zalo/qr-image",
            files={"qr_image": ("bad.txt", b"not-an-image", "text/plain")},
            follow_redirects=False,
        )
        self.assertEqual(bad.status_code, 303)
        self.assertIn("zalo_error=", bad.headers["location"])
        self.assertEqual(admin.get("/ai/zalo/qr-image").status_code, 404)

        # Valid QR image upload (synthetic Zalo blue-frame card auto-crops cleanly to square PNG)
        card = Image.new("RGB", (200, 300), (15, 110, 235))
        for x in range(20, 180):
            for y in range(30, 270):
                card.putpixel((x, y), (255, 255, 255))
        for x in range(60, 140):
            for y in range(110, 190):
                if (x + y) % 4 == 0:
                    card.putpixel((x, y), (10, 10, 10))
        buf = io.BytesIO()
        card.save(buf, "PNG")
        ok = admin.post(
            "/ai/zalo/qr-image",
            files={"qr_image": ("zalo-card.png", buf.getvalue(), "image/png")},
            follow_redirects=False,
        )
        self.assertEqual(ok.status_code, 303)
        self.assertIn("zalo_done=", ok.headers["location"])

        img_resp = admin.get("/ai/zalo/qr-image")
        self.assertEqual(img_resp.status_code, 200)
        self.assertEqual(img_resp.headers["content-type"], "image/png")
        served = Image.open(io.BytesIO(img_resp.content))
        self.assertLessEqual(abs(served.width - served.height), 4)

        # Set join code -> poster renders active code and bot QR image
        admin.post("/ai/zalo/join-code", data={"join_code": "XUONG26", "action": "save"}, follow_redirects=False)
        poster_ok = admin.get("/ai/zalo/qr-poster")
        self.assertEqual(poster_ok.status_code, 200)
        self.assertIn("XUONG26", poster_ok.text)
        self.assertIn("/ai/zalo/qr-image", poster_ok.text)
        self.assertNotIn("Chưa tải ảnh mã QR bot", poster_ok.text)

    def test_criterion_08_env_free_startup_with_token_only(self):
        env = Path(self.tmp.name) / "zalo.env"
        env.write_text(f"ZALO_BOT_TOKEN={TOKEN}\n", encoding="utf-8")
        token, sources, summary_chat = settings_from_env(env)
        self.assertEqual((token, sources, summary_chat), (TOKEN, {}, None))


class TestMigration010(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.root = Path(tmp.name)
        self.addCleanup(tmp.cleanup)
        self.addCleanup(gc.collect)
        self.upto009 = self.root / "upto009"
        self.upto009.mkdir()
        for sql in get_migrations_dir().glob("*.sql"):
            if sql.name < "010":
                shutil.copy(sql, self.upto009)
        self.conn = get_connection(self.root / "hasc.db", auto_migrate=False)
        self.addCleanup(self.conn.close)
        migrate(self.conn, self.upto009)
        self.conn.execute("""
            INSERT INTO zalo_inbox (chat_id, chat_type, message_id, sender_id, staging, command, received_at, status)
            VALUES ('c1', 'PRIVATE', 'm1', 'u1', 0, 0, '2026-11-30T00:00:00+00:00', 'waiting')
        """)
        self.conn.commit()

    def test_criterion_11_upgrade_from_009_preserves_rows_and_rollback_leaves_009_intact(self):
        before = [tuple(r) for r in self.conn.execute("SELECT id, message_id, status FROM zalo_inbox")]
        broken = self.root / "broken"
        shutil.copytree(self.upto009, broken)
        sql = (get_migrations_dir() / "010_zalo_senders.sql").read_text(encoding="utf-8")
        (broken / "010_zalo_senders.sql").write_text(sql + "\nINSERT INTO missing_tbl VALUES (1);\n", encoding="utf-8")
        with self.assertRaises(sqlite3.OperationalError):
            migrate(self.conn, broken)
        tables = {r[0] for r in self.conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        self.assertNotIn("zalo_senders", tables)

        self.assertEqual(migrate(self.conn), ["010_zalo_senders.sql", "011_ai_calls.sql", "012_watchdog.sql",
                                                "013_bot_replies.sql", "014_plan_import.sql", "015_weight_checks.sql", "016_weight_recheck.sql", "017_tour.sql", "018_pad_sheet_dates.sql"])
        after = [tuple(r) for r in self.conn.execute("SELECT id, message_id, status FROM zalo_inbox")]
        self.assertEqual(after, before)
        self.conn.execute("""
            INSERT INTO zalo_senders (sender_id, display_name, active, joined_at)
            VALUES ('u-1', 'Tổ trưởng', 1, '2026-11-30T01:00:00+00:00')
        """)
        self.conn.commit()
        self.assertEqual([r[0] for r in self.conn.execute("PRAGMA foreign_key_check")], [])


if __name__ == "__main__":
    unittest.main()
