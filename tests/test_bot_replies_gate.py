"""Bot replies, slice 3 (spec 012 criteria 5, 12, 13, 15): B8 from the worker gate, the date-box hint, no P62 flag,
and báo cáo ngày / báo cáo hạt kept as other_sheet.

File-backed database, fake clock, fake Zalo server, fake gate and reader replies. Test names carry the criterion number.
"""
from datetime import datetime, timedelta, timezone
import io
import os
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest import mock

from fastapi.testclient import TestClient
from openpyxl import load_workbook

from hasc import intake, notify
from hasc.db import create_user, get_connection, get_sheet_data
from hasc.db.migrations import get_migrations_dir, migrate
from hasc.excel import build_page_workbook
from hasc.web.app import create_app
from hasc.web.security import hash_password
from hasc.worker.gate import COUNTED, GATE, LAYOUTS, parse_gate, run_gate_batch
from hasc.worker.jobs import run_pending
from hasc.zalo import __main__ as zalo_main
from hasc.zalo.receiver import deliver
from hasc.zalo.replies import DUPLICATE, NOT_FORM, Replies, receipt_text
from tests.replies_kit import TOKEN, Clock, FakeZalo, Kill, error, jpeg, patch_clock, photo_event
from tests.test_worker import FakeReader, result, row
from tests.test_zalo_gate import GateTest, OTHER, back, front, vn

BADGE = "cần kiểm tra ngày/ca"
SENDER = "u-pilot-1"
DAILY = "turn=none layout=daily day=3 month=12 shift=1"
PELLET = "turn=none layout=pellet"
SOURCES = {("PRIVATE", SENDER): 0, ("PRIVATE", "u-staging-1"): 1}


class GateReplies(GateTest):
    """GateTest plus the receiver's reply side, with a fake Zalo server and clock."""
    mode = "1"

    def setUp(self):
        super().setUp()
        self.clock, self.zalo = Clock(), FakeZalo()
        patch_clock(self, self.clock)
        self.replies = Replies(self.mode, dict(SOURCES), self.clock)

    def deliver(self, sent, sender=SENDER, staging=0, data=None, chat_type="PRIVATE", receipt_key=None):
        row_id = super().deliver(sent, sender, staging, data)
        with self.conn:
            self.conn.execute("UPDATE zalo_inbox SET chat_type = ?, receipt_key = ? WHERE id = ?",
                              (chat_type, receipt_key, row_id))
        return row_id

    def batch(self, *replies, now=None, clock=None):
        return super().batch(*replies, now=now or self.clock(), clock=clock)

    def notifications(self, where="1"):
        return [dict(r) for r in self.conn.execute(f"SELECT * FROM notifications WHERE {where} ORDER BY id")]

    def drain(self):
        self.replies.drain(self.conn, TOKEN, self.zalo)


class TestCriterion5NotForm(GateReplies):
    def test_criterion_05_a_pilot_photo_settled_not_form_queues_b8_with_the_settle(self):
        row_id = self.deliver(vn(2026, 12, 3, 15))
        self.assertEqual(self.batch(OTHER)["not_form"], 1)
        queued = self.notifications()
        self.assertEqual([(n["key"], n["chat_id"], n["text"], n["status"]) for n in queued],
                         [(f"reply:notform:{row_id}", SENDER, "Ảnh này không phải báo cáo máy thổi.", "queued")])
        self.assertEqual(NOT_FORM, "Ảnh này không phải báo cáo máy thổi.")
        item = self.inbox(row_id)
        self.assertEqual((item["status"], item["outcome"], item["sheet_id"]), ("not_form", "not_form", None))
        self.assertEqual(self.count("sheets"), 0, "filing is unchanged: kept as not_form, not filed")

    def test_criterion_05_the_b8_row_is_in_the_same_commit_as_the_settle(self):
        row_id = self.deliver(vn(2026, 12, 3, 15))
        with mock.patch.object(notify, "queue", side_effect=Kill), self.assertRaises(Kill):
            self.batch(OTHER)
        self.conn.rollback()
        self.assertEqual((self.inbox(row_id)["status"], self.notifications()), ("delivered", []))

    def test_criterion_04_every_not_form_settle_has_its_b8_row_in_the_same_commit(self):
        ids = [self.deliver(vn(2026, 12, 3, 15, minute)) for minute in range(3)]
        counts = self.batch(OTHER, OTHER, OTHER)
        self.assertEqual(counts["not_form"], 3)
        self.assertEqual([n["key"] for n in self.notifications()], [f"reply:notform:{i}" for i in ids])

    def test_criterion_05_it_is_sent_once_after_the_receipt_ended_never_before(self):
        row_id = self.deliver(vn(2026, 12, 3, 15))
        with self.conn:
            self.conn.execute("UPDATE zalo_inbox SET receipt_key = ? WHERE id = ?", (f"reply:receipt:{row_id}", row_id))
            notify.queue(self.conn, SENDER, f"reply:receipt:{row_id}", "Đã nhận ảnh ✓", self.clock(),
                         self.clock() + timedelta(hours=2))
        self.zalo.errors = [error()]  # the receipt's first send fails: it waits for its retry
        self.batch(OTHER)
        self.drain()
        self.assertEqual(self.notifications("key LIKE 'reply:receipt:%'")[0]["status"], "waiting")
        self.assertEqual(self.notifications(f"key = 'reply:notform:{row_id}'")[0]["status"], "queued")
        self.assertEqual(self.zalo.sent, [])
        self.clock.advance(minutes=1)
        self.drain()  # the receipt goes first (its row is older), then B8 in the same pass
        self.assertEqual(self.zalo.texts(), ["Đã nhận ảnh ✓", NOT_FORM])
        self.drain()
        self.assertEqual(len(self.zalo.sent), 2, "once")

    def test_criterion_05_it_waits_while_the_photos_window_is_still_open(self):
        row_id = self.deliver(vn(2026, 12, 3, 15))
        self.batch(OTHER)
        self.drain()
        self.assertEqual((self.zalo.sent, self.notifications()[0]["status"]), ([], "queued"))
        with self.conn:
            self.conn.execute("UPDATE zalo_inbox SET receipt_key = 'reply:receipt:777' WHERE id = ?", (row_id,))
        self.drain()
        self.assertEqual(self.zalo.texts(), [NOT_FORM], "the window closed with no receipt row (replies were off then)")

    def test_criterion_05_a_group_photo_settled_not_form_gets_no_b8_row(self):
        row_id = self.deliver(vn(2026, 12, 3, 15), chat_type="GROUP")
        self.batch(OTHER)
        self.assertEqual((self.inbox(row_id)["status"], self.notifications()), ("not_form", []))

    def test_criterion_05_a_pre_release_row_gets_no_b8_row(self):
        self.deliver(vn(2026, 12, 3, 15), receipt_key="pre-release")
        self.batch(OTHER)
        self.assertEqual(self.notifications(), [])

    def test_criterion_05_unsent_two_hours_after_it_was_queued_it_expires(self):
        self.deliver(vn(2026, 12, 3, 15), receipt_key="reply:receipt:900")
        self.batch(OTHER)
        self.clock.advance(hours=2)
        self.drain()
        self.assertEqual((self.notifications()[0]["status"], self.zalo.sent), ("expired", []))

    def test_criterion_05_only_not_form_gets_b8_not_a_filed_front_or_a_back_or_a_lost_file(self):
        self.deliver(vn(2026, 12, 3, 15))
        self.deliver(vn(2026, 12, 3, 15, 10))
        lost = self.deliver(vn(2026, 12, 3, 15, 20))
        Path(self.inbox(lost)["path"]).unlink()
        self.batch(front(day=3, month=12), back())
        self.assertEqual(self.notifications(), [])

    def test_criterion_11_a_b8_queued_by_the_worker_under_0_ends_skipped(self):
        self.replies = Replies("0", dict(SOURCES), self.clock)
        self.deliver(vn(2026, 12, 3, 15), receipt_key="reply:receipt:900")
        self.batch(OTHER)
        self.assertEqual(len(self.notifications()), 1, "the worker does not read the switch")
        self.drain()
        self.assertEqual((self.notifications()[0]["status"], self.zalo.sent), ("skipped", []))

    def test_criterion_11_b8_goes_to_a_staging_sender_under_staging_and_not_to_a_pilot_one(self):
        self.replies = Replies("staging", dict(SOURCES), self.clock)
        pilot = self.deliver(vn(2026, 12, 3, 15), receipt_key="reply:receipt:900")
        staging = self.deliver(vn(2026, 12, 3, 15, 5), sender="u-staging-1", staging=1, receipt_key="reply:receipt:901")
        counts = self.batch(OTHER, OTHER)
        self.assertEqual((counts["not_form"], counts["staging_checked"]), (1, 1))
        self.assertEqual(self.inbox(staging)["outcome"], "not_form")
        self.drain()
        self.assertEqual(self.zalo.sent, [("u-staging-1", NOT_FORM)])
        self.assertEqual(self.notifications(f"key = 'reply:notform:{pilot}'")[0]["status"], "skipped")

    def test_criterion_05_f05_a_b8_settled_119_minutes_into_a_batch_has_its_full_2_hours(self):
        self.deliver(vn(2026, 12, 3, 15), receipt_key="reply:receipt:900")
        started = self.clock()
        settled = started + timedelta(minutes=119)
        self.batch(OTHER, now=started, clock=lambda: settled)  # the earlier photos of the batch took 119 minutes
        queued = self.notifications()[0]
        self.assertEqual((queued["created_at"], queued["expires_at"]),
                         (settled.isoformat(), (settled + timedelta(hours=2)).isoformat()))
        self.clock.now = settled + timedelta(hours=1, minutes=59)
        self.drain()
        self.assertEqual(self.zalo.texts(), [NOT_FORM])

    def test_criterion_05_f05_a_b8_expires_2_hours_after_it_was_queued_when_the_gate_reply_is_slow(self):
        self.deliver(vn(2026, 12, 3, 15), receipt_key="reply:receipt:900")
        started = self.clock()
        dispatched = started + timedelta(minutes=119)
        times = {"now": dispatched}
        gate = self.transport

        def slow_gate(body):  # the gate answers 45 s after the dispatch
            times["now"] = dispatched + timedelta(seconds=45)
            return gate(body)

        self.reader.transport = slow_gate
        self.batch(OTHER, now=started, clock=lambda: times["now"])
        queued_at = dispatched + timedelta(seconds=45)
        queued = self.notifications()[0]
        self.assertEqual((queued["created_at"], queued["expires_at"]),
                         (queued_at.isoformat(), (queued_at + timedelta(hours=2)).isoformat()))
        self.clock.now = queued_at + timedelta(hours=1, minutes=59, seconds=59)
        self.drain()
        self.assertEqual(self.zalo.texts(), [NOT_FORM])


class TestCriterion12DateHint(GateReplies):
    def setUp(self):
        super().setUp()
        self.app = create_app(db_path=self.db_path, photos_dir=self.photos)
        create_user(self.conn, "boss", hash_password("pass"), role="boss", active=1)
        self.client = TestClient(self.app)
        self.assertEqual(self.client.post("/api/login", json={"username": "boss", "password": "pass"}).status_code, 200)

    def file_and_read(self, gate_reply, sent=vn(2026, 12, 3, 15)):
        row_id = self.deliver(sent)
        self.batch(gate_reply)
        sheet_id = self.inbox(row_id)["sheet_id"]
        reader = FakeReader(result(row(roll_code="1", gross_kg=15.8, core_kg=2.2, net_kg=13.2), page={}))
        self.assertEqual(run_pending(self.conn, reader, self.root, photos_dir=self.photos), 1)
        return sheet_id

    def test_criterion_12_the_gate_prompt_holds_the_one_digit_date_box_hint(self):
        self.assertIn("written one digit per box as DD/MM/YYYY, read each box: 2 boxes day, 2 boxes month, "
                      "4 boxes year", GATE)

    def test_criterion_12_a_rev_3_sheet_shows_03_12_in_the_office_page_and_the_export_without_the_check_mark(self):
        sheet_id = self.file_and_read(front(day=3, month=12, shift=1))
        detail = self.client.get(f"/office/sheets/{sheet_id}").text
        self.assertIn("03/12/2026", detail)
        self.assertNotIn(BADGE, detail)
        self.assertNotIn(BADGE, self.client.get("/office").text)
        export = self.client.get(f"/office/sheets/{sheet_id}/excel")
        self.assertEqual(export.status_code, 200)
        header = load_workbook(io.BytesIO(export.content))["Báo cáo"]["A2"].value
        self.assertIn("Ngày: 3   Tháng: 12", header)
        self.assertEqual(self.count("events", "sheet_id = ? AND action = 'zalo_unsure'", sheet_id), 0)

    def test_criterion_12_the_control_with_an_unreadable_date_still_gets_the_mark(self):
        sheet_id = self.file_and_read(front(day="ab", month=12, shift=1))
        detail = self.client.get(f"/office/sheets/{sheet_id}").text
        self.assertIn(BADGE, detail)
        self.assertIn(intake.UNSURE_BAD_DATE, detail)


class TestCriterion13P62Upgrade(unittest.TestCase):
    def test_criterion_13_a_sheet_with_a_stored_p62_flag_and_office_edits_survives_the_upgrade_unchanged(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        old = Path(tmp.name) / "migrations"
        old.mkdir()
        for file in get_migrations_dir().glob("*.sql"):
            if file.name < "013":
                shutil.copy(file, old / file.name)
        conn = get_connection(Path(tmp.name) / "hasc.db", auto_migrate=False)
        self.addCleanup(conn.close)
        migrate(conn, old)
        from hasc.db import create_row, create_sheet, upsert_cell
        sheet_id = create_sheet(conn, form="BMMT01-2022/HASC", machine="T6", production_date="2026-11-20", shift=1)
        row_id = create_row(conn, sheet_id, "1", 1)
        upsert_cell(conn, row_id, "gross_kg", "17.6", source="ai", flag="rule", note="weight")
        upsert_cell(conn, row_id, "net_kg", "16.6", source="ai", flag="rule", note="weight")
        upsert_cell(conn, row_id, "core_kg", "0.8", source="ai", flag="none")
        conn.commit()
        conn.execute("UPDATE cells SET value = '16.7', source = 'person' WHERE field = 'net_kg'")
        conn.commit()

        def snapshot():
            data = get_sheet_data(conn, sheet_id)
            sheet = {"sheet_id": sheet_id, "version": 1, "form": "BMMT01-2022/HASC", "machine": "T6",
                     "production_date": datetime(2026, 11, 20).date(), "shift": 1, "page_no": 1}
            out = io.BytesIO()
            build_page_workbook(sheet, data).save(out)
            cells = [(c.coordinate, c.value, c.fill.fgColor.rgb) for r in load_workbook(io.BytesIO(out.getvalue()))["Báo cáo"].iter_rows() for c in r]
            return data, cells

        before = snapshot()
        self.assertEqual(migrate(conn), ["013_bot_replies.sql", "014_plan_import.sql", "015_weight_checks.sql", "016_weight_recheck.sql", "017_tour.sql", "018_pad_sheet_dates.sql"])
        after = snapshot()
        self.assertEqual(before, after, "data and page export are unchanged")
        flags = {r["field"]: (r["flag"], r["note"], r["source"], r["value"]) for r in conn.execute("SELECT * FROM cells")}
        self.assertEqual(flags["net_kg"], ("rule", "weight", "person", "16.7"))
        self.assertEqual(flags["gross_kg"][:2], ("rule", "weight"))
        red = [c for c in after[1] if c[2].endswith("FF0000") and c[1] in (17.6, 16.7)]
        self.assertTrue(red, "the old rule flag still paints red")


class TestCriterion15OtherSheets(GateReplies):
    def test_criterion_15_parse_gate_accepts_daily_and_pellet(self):
        self.assertEqual(LAYOUTS, ("form_a", "back", "daily", "pellet", "other"))
        self.assertEqual(parse_gate(DAILY)["layout"], "daily")
        self.assertEqual(parse_gate("Reply: " + PELLET)["layout"], "pellet")
        self.assertIsNone(parse_gate("turn=none layout=weekly"))
        self.assertIn("other_sheet", COUNTED)
        self.assertIn("Báo cáo sản xuất ngày", GATE)
        self.assertIn("Thông tin hạt đầu vào", GATE)
        self.assertIn("Tổng khối lượng phế HASC băm tạo thành hạt", GATE)

    def test_criterion_15_a_daily_and_a_pellet_reply_settle_as_other_sheet_with_no_sheet_job_or_b8(self):
        daily = self.deliver(vn(2026, 12, 3, 19, 30), receipt_key="reply:receipt:900")
        pellet = self.deliver(vn(2026, 12, 3, 19, 31), receipt_key="reply:receipt:900")
        counts = self.batch(DAILY, PELLET)
        self.assertEqual((counts["other_sheet"], counts["not_form"]), (2, 0))
        for row_id, reason, layout in ((daily, "báo cáo ngày", "daily"), (pellet, "báo cáo hạt", "pellet")):
            item = self.inbox(row_id)
            self.assertEqual((item["status"], item["outcome"], item["reason"], item["sheet_id"], item["photo_id"]),
                             ("other_sheet", "other_sheet", reason, None, None))
            self.assertIn(f'"layout": "{layout}"', item["gate_reply"])
        self.assertEqual({t: self.count(t) for t in ("sheets", "photos", "read_jobs", "page_values", "rows")},
                         dict.fromkeys(("sheets", "photos", "read_jobs", "page_values", "rows"), 0))
        self.assertEqual(self.notifications(), [], "no B8")
        item = self.inbox(daily)
        self.assertEqual((item["production_date"], item["shift"]), ("2026-12-03", 1), "the gate's date and shift are kept")
        self.assertEqual((self.inbox(pellet)["production_date"], self.inbox(pellet)["shift"]), (None, None))

    def test_criterion_15_f07_a_daily_dated_20_days_before_the_send_keeps_its_date(self):
        row_id = self.deliver(vn(2026, 12, 10, 15))
        self.batch("turn=none layout=daily day=20 month=11 shift=1")
        item = self.inbox(row_id)
        self.assertEqual((item["status"], item["production_date"], item["shift"]), ("other_sheet", "2026-11-20", 1))

    def test_criterion_15_f07_a_daily_with_an_explicit_other_year_keeps_that_year(self):
        row_id = self.deliver(vn(2026, 12, 10, 15))
        self.batch("turn=none layout=daily day=20 month=11 year=2025 shift=2")
        item = self.inbox(row_id)
        self.assertEqual((item["production_date"], item["shift"]), ("2025-11-20", 2))

    def test_criterion_15_f07_a_pellet_without_a_year_takes_the_latest_year_not_after_the_send(self):
        row_id = self.deliver(vn(2026, 1, 5, 15))
        self.batch("turn=none layout=pellet day=28 month=12")
        self.assertEqual(self.inbox(row_id)["production_date"], "2025-12-28")

    def test_criterion_15_f07_an_impossible_date_is_dropped_not_filed(self):
        row_id = self.deliver(vn(2026, 12, 10, 15))
        self.batch("turn=none layout=daily day=31 month=11 year=2026 shift=1")
        item = self.inbox(row_id)
        self.assertEqual((item["status"], item["production_date"], item["shift"]), ("other_sheet", None, 1))

    def test_criterion_15_f07_a_blower_sheet_outside_the_7_day_lookback_is_still_unsure(self):
        row_id = self.deliver(vn(2026, 12, 10, 15))
        self.batch(front(day=20, month=11, shift=1))
        sheet = self.sheet(row_id)
        self.assertEqual((sheet["production_date"], sheet["shift"]), ("2026-12-10", 1), "the send time's, not the written 20/11")
        self.assertEqual(self.count("events", "action = 'zalo_unsure'"), 1)

    def test_criterion_15_an_other_sheet_settled_on_staging_is_staging_checked_with_the_outcome(self):
        row_id = self.deliver(vn(2026, 12, 3, 19, 30), sender="u-staging-1", staging=1)
        counts = self.batch(DAILY)
        item = self.inbox(row_id)
        self.assertEqual((item["status"], item["outcome"], item["reason"]), ("staging_checked", "other_sheet", "báo cáo ngày"))
        self.assertEqual(counts["staging_checked"], 1)

    def test_criterion_15_a_byte_resend_of_one_is_a_duplicate_and_the_rows_count_in_the_receipt(self):
        data = jpeg((10, 20, 30))
        first = self.deliver(vn(2026, 12, 3, 19, 30), data=data)
        self.batch(DAILY)
        again = self.conn.execute("""
            INSERT INTO zalo_inbox (chat_id, chat_type, message_id, sender_id, staging, command, received_at, status,
                                    photo_url) VALUES (?, 'PRIVATE', 'resend', ?, 0, 0, ?, 'received', 'u')
        """, (SENDER, SENDER, vn(2026, 12, 3, 19, 40).isoformat())).lastrowid
        self.conn.commit()
        item = self.conn.execute("SELECT * FROM zalo_inbox WHERE id = ?", (again,)).fetchone()
        self.assertEqual(deliver(self.conn, item, self.photos, fetch=lambda url: data), "duplicate")
        self.assertEqual(self.inbox(first)["status"], "other_sheet")
        self.assertEqual(self.batch(), {k: 0 for k in COUNTED}, "the duplicate is never gated")
        self.clock.now = vn(2026, 12, 3, 20)
        self.replies.close_windows(self.conn, self.clock())
        self.assertEqual([(n["key"], n["text"]) for n in self.notifications()],
                         [(f"reply:receipt:{first}", receipt_text(1)), (f"reply:dup:{again}", DUPLICATE)])

    def test_criterion_15_a_back_sent_after_a_daily_does_not_pair_to_it(self):
        self.deliver(vn(2026, 12, 3, 19, 30))
        back_row = self.deliver(vn(2026, 12, 3, 19, 35))
        self.batch(DAILY, back())
        item = self.inbox(back_row)
        self.assertEqual((item["status"], item["outcome"]), ("filed", "back"))
        self.assertEqual(item["reason"], intake.UNSURE_NO_FRONT, "no front to pair with: it is flagged, not attached to the daily")


class TestSlice3EndToEnd(GateReplies):
    """A selfie, a báo cáo ngày and a rev 3 sheet: receiver, worker gate (fake replies), fake reader, office page."""

    def setUp(self):
        super().setUp()
        env = mock.patch.dict(os.environ, {"HASC_DB_PATH": str(self.db_path)})
        env.start()
        self.addCleanup(env.stop)
        self.start = self.clock.now
        self.urls = {}

    def run_receiver(self, seconds, *events, mode="1"):
        self.clock.now = self.start + timedelta(seconds=seconds)
        self.zalo.updates = list(events)
        with mock.patch("builtins.print"):
            code = zalo_main.main(["--once", "--photos-dir", str(self.photos)], settings=(TOKEN, dict(SOURCES), None),
                                  call=self.zalo, fetch=lambda url: self.urls[url], clock=self.clock, mode=mode)
        self.assertEqual(code, 0)

    def photo(self, mid, shade):
        url = f"https://zalo.example/{mid}"
        self.urls[url] = jpeg((shade, shade, 200 - shade))
        sent_ms = int(vn(2026, 12, 3, 15).timestamp() * 1000)  # the sheet is written and sent on 3 December
        return photo_event(SENDER, mid=mid, url=url, date_ms=sent_ms)

    def test_e2e_slice_3_selfie_daily_and_rev_3_sheet(self):
        self.run_receiver(0, self.photo("selfie", 10))
        self.run_receiver(10, self.photo("daily", 60))
        self.run_receiver(20, self.photo("sheet", 120))
        self.assertEqual(self.zalo.sent, [])

        # The gate runs while the window is still open: B8 is queued with the settle and is held.
        now = self.start + timedelta(seconds=30)
        self.transport.replies.extend([OTHER, DAILY, front(day=3, month=12, shift=1)])
        counts = run_gate_batch(self.conn, self.reader, self.photos, now)
        self.assertEqual((counts["not_form"], counts["other_sheet"], counts["new"]), (1, 1, 1))
        reader = FakeReader(result(row(roll_code="1", gross_kg=17.6, core_kg=0.8, net_kg=16.6), page={}))
        self.assertEqual(run_pending(self.conn, reader, self.root, photos_dir=self.photos), 1)
        self.run_receiver(35)
        self.assertEqual(self.zalo.sent, [], "B8 never goes before the receipt")

        self.run_receiver(60)
        self.assertEqual(self.zalo.texts(SENDER), [receipt_text(3)], "one receipt for all three photos")
        self.run_receiver(61)
        self.assertEqual(self.zalo.texts(SENDER), [receipt_text(3), NOT_FORM], "B8 after the receipt, for the selfie only")
        self.run_receiver(300)
        self.assertEqual(len(self.zalo.sent), 2)
        keys = [n["key"] for n in self.notifications()]
        selfie = self.conn.execute("SELECT id FROM zalo_inbox WHERE message_id = 'selfie'").fetchone()[0]
        self.assertEqual(sorted(k.rsplit(":", 1)[0] for k in keys), ["reply:notform", "reply:receipt"])
        self.assertIn(f"reply:notform:{selfie}", keys)

        statuses = {r["message_id"]: (r["status"], r["outcome"]) for r in
                    self.conn.execute("SELECT message_id, status, outcome FROM zalo_inbox")}
        self.assertEqual(statuses, {"selfie": ("not_form", "not_form"), "daily": ("other_sheet", "other_sheet"),
                                    "sheet": ("filed", "new")})
        sheet_id = self.conn.execute("SELECT sheet_id FROM zalo_inbox WHERE message_id = 'sheet'").fetchone()[0]
        self.assertEqual(self.count("sheets"), 1, "the báo cáo ngày is kept, not filed")

        create_user(self.conn, "boss", hash_password("pass"), role="boss", active=1)
        client = TestClient(create_app(db_path=self.db_path, photos_dir=self.photos))
        client.post("/api/login", json={"username": "boss", "password": "pass"})
        detail = client.get(f"/office/sheets/{sheet_id}").text
        self.assertIn("03/12/2026", detail)
        self.assertNotIn(BADGE, detail)
        flags = [(r["flag"], r["note"]) for r in self.conn.execute("SELECT flag, note FROM cells WHERE flag = 'rule'")]
        self.assertEqual(flags, [], "no P62 flag on the far-off net")


if __name__ == "__main__":
    unittest.main()
