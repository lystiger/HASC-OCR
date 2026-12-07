"""Health watchdog (traces-watchdog-spec part B, criteria 10-20 and 25-30).

Fake probes, fake clocks and a fake Zalo `call`; no network beyond a local silent socket, no real message.
Test names carry the criterion number. All wall times are Vietnam time.
"""
from datetime import datetime, timedelta, timezone
import functools
import gc
import json
import os
from pathlib import Path
import re
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock
import urllib.error

from fastapi.testclient import TestClient

from hasc import notify, watchdog
from hasc.db import create_photo, create_read_job, create_sheet, create_user, get_connection
from hasc.intake import VN
from hasc.web.app import create_app
from hasc.web.security import hash_password
from hasc.zalo.receiver import ZaloError, ZaloUncertain

REPO_ROOT = Path(__file__).resolve().parents[1]
GB = 1024 ** 3
ZALO_ENV = "ZALO_BOT_TOKEN=fake-token\nZALO_ALERT_CHAT_ID=alert-chat\n"


def vn(day, hour, minute=0, second=0):
    """A time on December `day`, 2026, Vietnam time, as the UTC a clock would give."""
    return datetime(2026, 12, day, hour, minute, second, tzinfo=VN).astimezone(timezone.utc)


def iso(moment):
    return moment.astimezone(timezone.utc).isoformat()


class Call:
    """A fake Zalo `call`: records the sends; raises `error` when set."""

    def __init__(self, error=None, during=None):
        self.sent, self.error, self.during = [], error, during

    def __call__(self, token, method, payload, timeout=None):
        self.sent.append((method, payload["chat_id"], payload["text"], timeout))
        if self.during:
            self.during()
        if self.error:
            raise self.error

    @property
    def texts(self):
        return [s[2] for s in self.sent]


class WatchdogTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        for name in ("data", "config", "logs"):
            (self.root / name).mkdir()
        self.setup_ = watchdog.Setup(
            self.root / "data" / "hasc.db", self.root / "config" / "zalo.env", self.root / "config" / "worker.env",
            self.root / "config" / "backup.env", self.root / "logs" / "backup-status.json",
            self.root / "logs" / "watchdog.log")
        self.conn = get_connection(self.setup_.db)
        self.addCleanup(gc.collect)
        self.addCleanup(self.conn.close)
        self.down, self.http, self.free = set(), 200, 100 * GB

    def probes(self):
        return watchdog.Probes(lambda name: name not in self.down, lambda: self.http, lambda path: self.free)

    def zalo(self, text=ZALO_ENV, last_ok=None):
        self.setup_.zalo_env.write_text(text, encoding="utf-8")
        with self.conn:
            self.conn.execute("INSERT OR REPLACE INTO zalo_receiver (id, heartbeat_at, last_ok_at) VALUES (1, ?, ?)",
                              (iso(last_ok or datetime(2099, 1, 1, tzinfo=timezone.utc)),) * 2)

    def run_at(self, now, call=None, **kwargs):
        return watchdog.run(self.conn, self.setup_, self.probes(), clock=lambda: now, call=call or Call(), **kwargs)

    def check(self, name, now):
        return watchdog.run_checks(self.conn, self.setup_, now, self.probes())[name]

    def notes(self, like="%"):
        return self.conn.execute("SELECT * FROM notifications WHERE key LIKE ? ORDER BY id", (like,)).fetchall()

    def job(self, status="queued", queued=None, started=None, finished=None):
        n = self.conn.execute("SELECT COUNT(*) FROM photos").fetchone()[0]
        sheet = create_sheet(self.conn, form="BMMT01-2022/HASC", machine="T6", production_date="2026-10-21",
                             shift=1, page_no=n + 1)
        photo = create_photo(self.conn, sheet_id=sheet, path="x.jpg", sha256=f"h{n}")
        job_id = create_read_job(self.conn, photo_id=photo, status=status, queued_at=iso(queued or vn(7, 10)))
        with self.conn:
            self.conn.execute("UPDATE read_jobs SET started_at = ?, finished_at = ? WHERE id = ?",
                              (started and iso(started), finished and iso(finished), job_id))
        return job_id

    def delivered(self, received, sender="u1", name="Sender"):
        n = self.conn.execute("SELECT COUNT(*) FROM zalo_inbox").fetchone()[0]
        with self.conn:
            return self.conn.execute("""
                INSERT INTO zalo_inbox (chat_id, chat_type, message_id, sender_id, sender_name, staging, command,
                                        received_at, status)
                VALUES ('c', 'PRIVATE', ?, ?, ?, 0, 0, ?, 'delivered')
            """, (f"m{n}", sender, name, iso(received))).lastrowid

    def spend(self, usd, budget_vnd=100_000):
        with self.conn:
            self.conn.execute("INSERT OR REPLACE INTO app_settings (key, value, updated_at) VALUES ('ai_budget_vnd', ?, 'x')",
                              (str(budget_vnd),))
            self.conn.execute("INSERT OR REPLACE INTO app_settings (key, value, updated_at) VALUES ('usd_vnd_rate', '25000', 'x')")
        job_id = self.job("done", started=vn(3, 9), finished=vn(3, 9))
        with self.conn:
            self.conn.execute("UPDATE read_jobs SET cost_usd = ? WHERE id = ?", (usd, job_id))

    def backup(self, ok_at):
        self.setup_.backup_env.write_text("x", encoding="utf-8")
        self.setup_.backup_status.write_text(json.dumps({"ok": True, "ok_at": ok_at}), encoding="utf-8")


class Checks(WatchdogTest):
    NOW = vn(7, 10)

    def assertCheck(self, name, state, reason=""):
        result = self.check(name, self.NOW)
        self.assertEqual(result[0], state, result)
        self.assertIn(reason, result[1])

    def test_criterion_10_services(self):
        self.zalo()
        self.assertCheck("services", "ok")
        self.down = {"hasc-worker", "hasc-zalo"}
        self.assertCheck("services", "broken", "không chạy: hasc-worker, hasc-zalo")
        self.setup_.zalo_env.unlink()  # no bot set up: hasc-zalo is not installed
        self.down = {"hasc-zalo"}
        self.assertCheck("services", "ok")

    def test_criterion_10_the_sc_query_probe_reads_the_state_number(self):
        def answer(code, out):
            return lambda *a, **k: subprocess.CompletedProcess(a, code, out, "")
        real = watchdog.subprocess.run
        self.addCleanup(setattr, watchdog.subprocess, "run", real)
        for code, out, expected in ((0, "SERVICE_NAME: hasc-web\n        STATE              : 4  RUNNING\n", True),
                                    (0, "        STATE              : 1  STOPPED\n", False), (1060, "", False)):
            watchdog.subprocess.run = answer(code, out)
            self.assertEqual(watchdog.service_running("hasc-web"), expected)
        watchdog.subprocess.run = answer(5, "Access is denied.")
        denied = watchdog.run_checks(self.conn, self.setup_, self.NOW, self.probes(),
                                     {"services": lambda *a: watchdog.service_running("hasc-web")})
        self.assertEqual(denied["services"], ("broken", "kiểm tra lỗi: ServiceQueryError"))

    def test_criterion_10_website(self):
        self.assertCheck("website", "ok")
        self.http = 503
        self.assertCheck("website", "broken", "HTTP 503")
        for error, reason in ((TimeoutError(), "10 giây"), (ConnectionRefusedError(), "không kết nối được"),
                              (watchdog.ssl.SSLCertVerificationError("bad"), "chứng chỉ")):
            def probe(error=error):
                raise watchdog.urllib.error.URLError(error)
            result = watchdog.run_checks(self.conn, self.setup_, self.NOW, watchdog.Probes(
                lambda n: True, probe, lambda p: self.free))["website"]
            self.assertEqual(result[0], "broken")
            self.assertIn(reason, result[1])

    def test_criterion_10_disk(self):
        self.free = 5 * GB
        self.assertCheck("disk", "ok")
        self.free = 5 * GB - 1
        self.assertCheck("disk", "broken", "còn 5.0 GB")

    def test_criterion_10_gate(self):
        self.setup_.worker_env.write_text("HASC_GATE_MINUTES=15\n", encoding="utf-8")
        self.delivered(self.NOW - timedelta(minutes=45))  # exactly 2 x 15 + 15 is still ok
        self.assertCheck("gate", "ok")
        self.delivered(self.NOW - timedelta(minutes=46))
        self.assertCheck("gate", "broken", "ảnh chờ quá lâu")
        self.setup_.worker_env.write_text("HASC_GATE_MINUTES=0\n", encoding="utf-8")
        self.assertIsNone(self.check("gate", self.NOW))

    def test_criterion_10_bot(self):
        self.assertIsNone(self.check("bot", self.NOW))  # no zalo.env: no bot on this PC
        self.zalo(last_ok=self.NOW - timedelta(minutes=10))
        self.assertCheck("bot", "ok")
        self.zalo(last_ok=self.NOW - timedelta(minutes=10, seconds=1))
        self.assertCheck("bot", "broken", "10 phút")

    def test_criterion_10_backup(self):
        self.backup(iso(self.NOW - timedelta(hours=26)))
        self.assertCheck("backup", "ok")
        self.backup(iso(self.NOW - timedelta(hours=27)))
        self.assertCheck("backup", "broken", "26 giờ")

    def test_criterion_10_budget(self):
        self.assertIsNone(self.check("budget", self.NOW))
        self.spend(3.0)  # 75,000 of 100,000 VND
        self.assertCheck("budget", "ok")
        self.spend(0.2)  # 80,000
        self.assertCheck("budget", "broken", "80%")

    def test_criterion_10_reads(self):
        self.job("done", started=vn(7, 8), finished=vn(7, 8))
        self.assertCheck("reads", "ok")
        self.job("queued", queued=self.NOW - timedelta(minutes=16))
        self.assertCheck("reads", "broken", "1 lượt chờ đọc quá 15 phút")

    def test_criterion_11_a_check_that_raises_is_broken_with_the_error_type(self):
        def raising(*args):
            raise PermissionError("secret detail")
        result = watchdog.run_checks(self.conn, self.setup_, self.NOW, watchdog.Probes(raising, raising, raising))
        for name in ("services", "website", "disk"):
            expected = "không kết nối được" if name == "website" else "kiểm tra lỗi: PermissionError"
            self.assertEqual(result[name], ("broken", expected))
        self.assertEqual(result["reads"], ("ok", ""), "one failing check does not stop the others")


class Messages(WatchdogTest):
    def setUp(self):
        super().setUp()
        self.zalo()
        self.call = Call()

    def test_criterion_12_one_message_per_change(self):
        self.run_at(vn(7, 13), self.call)
        self.assertEqual(self.notes(), [])
        self.free = GB
        for minute in (15, 30, 45):
            self.run_at(vn(7, 13, minute), self.call)
        self.run_at(vn(7, 14), self.call)
        self.assertEqual(self.call.texts, ["❌ HASC: disk — ổ đĩa chỉ còn 1.0 GB trống"])
        self.free = 100 * GB
        self.run_at(vn(7, 14, 15), self.call)
        self.run_at(vn(7, 14, 30), self.call)
        self.assertEqual(self.call.texts[1:], ["✅ HASC: disk đã ổn lại"])
        self.assertEqual({(s[0], s[1], s[3]) for s in self.call.sent}, {("sendMessage", "alert-chat", 15)})

    def test_criterion_12_the_check_results_are_committed_before_any_send(self):
        self.free = GB
        seen = []

        def look():
            other = get_connection(self.setup_.db, auto_migrate=False)
            seen.append(other.execute("SELECT state FROM health_checks WHERE name = 'disk'").fetchone()[0])
            other.close()
        self.run_at(vn(7, 13), Call(during=look))
        self.assertEqual(seen, ["broken"])

    def test_criterion_13_reminders_every_6_hours_except_at_night(self):
        self.free = GB
        now, queued = vn(7, 14), []
        while now <= vn(8, 14, 30):
            before = len(self.notes("disk:%"))
            self.run_at(now, self.call)
            if len(self.notes("disk:%")) > before:
                queued.append(now.astimezone(VN).strftime("%d %H:%M"))
            now += timedelta(minutes=15)
        # 02:00 is skipped, and 08:00 is 6 h after the skipped one
        self.assertEqual(queued, ["07 14:00", "07 20:00", "08 08:00", "08 14:00"])
        self.assertIn("❌ HASC: disk", self.notes("morning:2026-12-08")[0]["text"])

    def test_criterion_14_the_morning_message_is_sent_once_and_lists_the_broken_checks(self):
        for minute in (30, 45):
            self.run_at(vn(7, 7, minute), self.call)
        self.run_at(vn(7, 8), self.call)
        self.assertEqual(self.call.texts, ["HASC ổn ✓ 07/12"])
        self.free, self.down = GB, {"hasc-web"}
        self.run_at(vn(8, 7, 15), self.call)
        self.run_at(vn(8, 7, 30), self.call)
        self.assertEqual(self.call.texts[-1], "HASC 08/12, đang lỗi:\n❌ HASC: services — không chạy: hasc-web\n"
                                              "❌ HASC: disk — ổ đĩa chỉ còn 1.0 GB trống")

    def test_criterion_14_a_first_run_at_11_50_sends_and_at_12_10_does_not(self):
        self.run_at(vn(7, 11, 50), self.call)
        self.run_at(vn(8, 12, 10), self.call)
        self.assertEqual(self.call.texts, ["HASC ổn ✓ 07/12"])

    def test_criterion_16_without_an_alert_chat_states_are_stored_and_nothing_is_queued_or_sent(self):
        for text in ("ZALO_BOT_TOKEN=fake-token\n", "ZALO_BOT_TOKEN=fake-token\nZALO_ALERT_CHAT_ID=\n"):
            self.zalo(text)
            self.free = GB
            self.run_at(vn(7, 7, 30), self.call)
            self.free = 100 * GB
            self.run_at(vn(7, 7, 45), self.call)
        self.assertEqual(self.notes(), [])
        self.assertEqual(self.call.sent, [])
        self.assertEqual(self.conn.execute("SELECT state FROM health_checks WHERE name = 'disk'").fetchone()[0], "ok")

    def test_criterion_17_no_message_holds_a_customer_sender_or_sheet_value(self):
        markers = ("Toàn Mỹ", "Nguyễn Văn Marker", "sender-marker-id", "1234,5", "fake-token")
        self.setup_.worker_env.write_text("HASC_GATE_MINUTES=15\n", encoding="utf-8")
        for i in range(3):
            job_id = self.job("failed", finished=vn(7, 9))
            with self.conn:
                self.conn.execute("UPDATE read_jobs SET last_error = 'Toàn Mỹ 1234,5' WHERE id = ?", (job_id,))
        self.delivered(vn(7, 1), sender="sender-marker-id", name="Nguyễn Văn Marker")
        self.zalo(last_ok=vn(7, 1))
        self.spend(5.0)
        self.backup("Toàn Mỹ 1234,5")
        self.free, self.http, self.down = GB, 500, {"hasc-web"}
        self.run_at(vn(7, 10), self.call)

        def raising(*args):
            raise ValueError("Toàn Mỹ 1234,5")
        watchdog.run(self.conn, self.setup_, watchdog.Probes(raising, raising, raising),
                     clock=lambda: vn(8, 7, 30), call=self.call)
        texts = [n["text"] for n in self.notes()]
        self.assertEqual(len({n["key"].split(":")[0] for n in self.notes()}), 9, "all 8 checks and the morning")
        for marker in markers:
            for text in texts:
                self.assertNotIn(marker, text)

    def test_criterion_20_a_full_run_with_a_website_that_never_answers_stays_under_30_seconds(self):
        server = socket.socket()
        server.bind(("127.0.0.1", 0))
        server.listen()
        self.addCleanup(server.close)
        url = f"https://127.0.0.1:{server.getsockname()[1]}/login"
        probes = watchdog.Probes(lambda n: True, functools.partial(watchdog.website_status, url), lambda p: 100 * GB)
        started = time.monotonic()
        results = watchdog.run(self.conn, self.setup_, probes, clock=lambda: vn(7, 7, 30), call=self.call)
        elapsed = time.monotonic() - started
        self.assertEqual(results["website"], ("broken", "không trả lời trong 10 giây"))
        self.assertGreaterEqual(elapsed, 9)
        self.assertLess(elapsed, 30)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM watchdog_runs").fetchone()[0], 1)

    def test_r11_old_raw_replies_are_blanked_once_a_vietnam_day(self):
        def old_row():
            with self.conn:
                self.conn.execute("INSERT INTO ai_calls (at, kind, outcome, raw_reply) VALUES (?, 'read', 'ok', 'x')",
                                  (iso(vn(7, 0) - timedelta(days=91)),))

        def left():
            return self.conn.execute("SELECT COUNT(*) FROM ai_calls WHERE raw_reply IS NOT NULL").fetchone()[0]
        old_row()
        self.run_at(vn(7, 23, 45))
        self.assertEqual(left(), 0)
        old_row()
        self.run_at(vn(7, 23, 59))
        self.assertEqual(left(), 1, "the day is done")
        self.run_at(vn(8, 0, 0))
        self.assertEqual(left(), 0)


class RoundTwo(WatchdogTest):
    """Replays from VERDICT-watchdog-r1 (B1-B3, N1, N3)."""

    def put(self, key, now, **kwargs):
        with self.conn:
            notify.queue(self.conn, "alert-chat", key, f"text {key}", now, **kwargs)

    def status(self):
        return [(n["status"], n["attempts"]) for n in self.notes()]

    def test_criterion_13_a_reminder_that_failed_at_21_45_is_not_retried_at_night(self):
        self.zalo()
        self.free = GB
        call = Call()
        self.run_at(vn(7, 15, 45), call)
        call.error = ZaloError("sendMessage: không kết nối được tới Zalo")
        self.run_at(vn(7, 21, 45), call)
        self.assertEqual(len(call.sent), 2)
        call.error = None
        self.run_at(vn(7, 22, 0), call)
        self.run_at(vn(8, 6, 15), call)
        self.assertEqual(len(call.sent), 2)
        self.assertEqual(self.notes("disk:remind:%")[0]["status"], "skipped")

    def test_criterion_13_breaks_and_recoveries_still_send_at_night(self):
        self.zalo()
        call = Call()
        self.free = GB
        self.run_at(vn(7, 23, 0), call)
        self.free = 100 * GB
        self.run_at(vn(8, 2, 0), call)
        self.assertEqual([t[0] for t in call.texts], ["❌", "✅"])

    def morning(self):
        self.put("morning:2026-12-07", vn(7, 7, 45), expires_at=vn(7, 12, 0))

    def test_criterion_29_a_queued_morning_row_is_not_sent_after_the_clock_moves_back_to_07_29(self):
        self.morning()
        call = Call()
        notify.send_due(self.conn, "t", call=call, clock=lambda: vn(7, 7, 29))
        self.assertEqual((call.sent, self.status()), ([], [("expired", 0)]))

    def test_criterion_29_a_claim_that_crosses_noon_does_not_send(self):
        self.morning()
        call = Call()
        times = iter([vn(7, 11, 59, 59), vn(7, 12, 0)])  # listed, then claimed
        notify.send_due(self.conn, "t", call=call, clock=lambda: next(times))
        self.assertEqual((call.sent, self.status()), ([], [("expired", 0)]))

    def test_criterion_15_a_5xx_answer_to_a_send_is_never_retried(self):
        sent = []

        def gateway(request, timeout):
            sent.append(request.data)
            raise urllib.error.HTTPError(request.full_url, 504, "Gateway Timeout", {}, None)
        self.put("a", vn(7, 10))
        with mock.patch("urllib.request.urlopen", gateway):
            for minute in (0, 15, 30):
                notify.send_due(self.conn, "t", clock=lambda: vn(7, 10, minute))
        self.assertEqual((len(sent), self.status()), (1, [("failed", 1)]))

    def test_criterion_15_two_overlapping_drains_try_a_row_once(self):
        self.put("a", vn(7, 10))
        call = Call(ZaloError("sendMessage: không kết nối được tới Zalo"))
        notify.send_due(self.conn, "t", call=call, clock=lambda: vn(7, 10))
        other = get_connection(self.setup_.db, auto_migrate=False)
        self.addCleanup(other.close)
        ran = []

        def clock():  # the second drain runs after the first listed the row and before it claims it
            if not ran:
                ran.append(True)
                notify.send_due(other, "t", call=call, clock=lambda: vn(7, 10, 15))
            return vn(7, 10, 15)
        notify.send_due(self.conn, "t", call=call, clock=clock)
        self.assertEqual((len(call.sent), self.status()), (2, [("waiting", 2)]))

    def test_criterion_28_a_claim_that_crosses_120_seconds_does_not_start_the_send(self):
        self.put("a", vn(7, 10))
        call = Call()
        seconds = iter([0.0, 119.0, 121.0])  # start, before the claim, after the claim
        notify.send_due(self.conn, "t", call=call, clock=lambda: vn(7, 10), monotonic=lambda: next(seconds))
        self.assertEqual((call.sent, self.status()), ([], [("queued", 0)]))
        notify.send_due(self.conn, "t", call=call, clock=lambda: vn(7, 10, 15))
        self.assertEqual(self.status(), [("sent", 1)])


class Sender(WatchdogTest):
    def put(self, key, now, **kwargs):
        with self.conn:
            notify.queue(self.conn, "alert-chat", key, f"text {key}", now, **kwargs)

    def send(self, call, now, **kwargs):
        notify.send_due(self.conn, "t", call=call, clock=lambda: now, **kwargs)

    def status(self):
        return [(n["status"], n["attempts"]) for n in self.notes()]

    def test_criterion_15_a_key_is_queued_once(self):
        self.put("a", vn(7, 10))
        self.put("a", vn(7, 11))
        self.assertEqual(len(self.notes()), 1)

    def test_criterion_15_a_known_failure_retries_after_10_minutes_up_to_3_tries(self):
        call = Call(ZaloError("sendMessage: HTTP 500"))
        self.put("a", vn(7, 10))
        for minute, sends in ((0, 1), (9, 1), (10, 2), (20, 3), (30, 3)):
            self.send(call, vn(7, 10, minute))
            self.assertEqual(len(call.sent), sends, minute)
        self.assertEqual(self.status(), [("failed", 3)])

    def test_criterion_15_an_uncertain_send_is_never_retried(self):
        call = Call(ZaloUncertain("sendMessage: hết thời gian chờ kết nối"))
        self.put("a", vn(7, 10))
        self.send(call, vn(7, 10))
        self.send(call, vn(7, 11))
        self.assertEqual((len(call.sent), self.status()), (1, [("failed", 1)]))

    def test_criterion_15_a_crash_after_sending_never_sends_twice(self):
        call = Call(SystemExit(1))
        self.put("a", vn(7, 10))
        with self.assertRaises(SystemExit):
            self.send(call, vn(7, 10))
        self.assertEqual(self.status(), [("sending", 1)])
        later = Call()
        self.send(later, vn(7, 11))
        self.assertEqual((later.sent, self.status()), ([], [("failed", 1)]))

    def test_criterion_15_oldest_first(self):
        for key in ("b", "a", "c"):
            self.put(key, vn(7, 10))
        call = Call()
        self.send(call, vn(7, 10))
        self.assertEqual(call.texts, ["text b", "text a", "text c"])

    def test_criterion_28_slow_sends_stop_at_120_seconds_and_the_run_is_recorded(self):
        self.zalo()
        for i in range(8):
            self.put(f"k{i}", vn(7, 13))
        seconds = [0.0]

        def slow():
            seconds[0] += 40
        call = Call(during=slow)
        self.run_at(vn(7, 13), call, monotonic=lambda: seconds[0])
        self.assertEqual(len(call.sent), 3)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM watchdog_runs").fetchone()[0], 1)
        self.run_at(vn(7, 13, 15), call, monotonic=lambda: seconds[0])
        self.run_at(vn(7, 13, 30), call, monotonic=lambda: seconds[0])
        self.assertEqual(call.texts, [f"text k{i}" for i in range(8)])

    def test_criterion_28_a_25_hour_old_alert_expires_unsent(self):
        self.put("a", vn(6, 9))
        call = Call()
        self.send(call, vn(7, 10))
        self.assertEqual((call.sent, self.status()), ([], [("expired", 0)]))


class Scenarios(WatchdogTest):
    def test_criterion_25_a_spent_gate_cap_changes_the_reason_without_a_new_message(self):
        self.zalo()
        self.setup_.worker_env.write_text("HASC_GATE_MINUTES=15\n", encoding="utf-8")
        first = self.delivered(vn(7, 22))
        second = self.delivered(vn(7, 22, 5))
        with self.conn:
            self.conn.executemany("INSERT INTO gate_calls (inbox_id, at, ok) VALUES (?, ?, 0)",
                                  [(first, iso(vn(7, 23, 40)))] * 100)

        def gate():
            return self.conn.execute("SELECT state, reason FROM health_checks WHERE name = 'gate'").fetchone()
        call = Call()
        self.run_at(vn(7, 23, 45), call)
        self.assertEqual(tuple(gate()), ("broken", "ảnh chờ quá lâu, đã hết lượt gate hôm nay"))
        self.run_at(vn(8, 0, 0), call)
        self.assertEqual(tuple(gate()), ("broken", "ảnh chờ quá lâu"))
        with self.conn:
            self.conn.execute("UPDATE zalo_inbox SET status = 'filed' WHERE id = ?", (first,))
        self.run_at(vn(8, 0, 15), call)
        self.assertEqual(gate()["state"], "broken")
        self.assertEqual(call.texts, ["❌ HASC: gate — ảnh chờ quá lâu, đã hết lượt gate hôm nay"])
        with self.conn:
            self.conn.execute("UPDATE zalo_inbox SET status = 'filed' WHERE id = ?", (second,))
        self.run_at(vn(8, 0, 30), call)
        self.assertEqual(call.texts[1:], ["✅ HASC: gate đã ổn lại"])

    def test_criterion_26_a_read_running_31_minutes_is_broken(self):
        now = vn(8, 0, 15)
        self.job("running", started=now - timedelta(minutes=30))
        self.assertEqual(self.check("reads", now), ("ok", ""))
        self.assertEqual(self.check("reads", now + timedelta(minutes=1)), ("broken", "1 lượt đang đọc quá 30 phút"))

    def test_criterion_26_a_queued_job_at_exactly_15_minutes_is_ok(self):
        self.job("queued", queued=vn(7, 10))
        self.assertEqual(self.check("reads", vn(7, 10, 15)), ("ok", ""))
        self.assertEqual(self.check("reads", vn(7, 10, 15, 1))[0], "broken")

    def test_criterion_26_failures_count_by_the_vietnam_date_whatever_the_host_zone(self):
        for minute in (50, 55, 59):
            self.job("failed", finished=vn(7, 23, minute))
        self.assertEqual(self.check("reads", vn(7, 23, 59)), ("broken", "3 lượt đọc lỗi hôm nay"))
        self.assertEqual(self.check("reads", vn(8, 0, 0)), ("ok", ""))
        code = ("import sys; from datetime import datetime; from hasc import watchdog; from hasc.db import get_connection;"
                "c = get_connection(sys.argv[1]);"
                "print(watchdog.check_reads(c, None, datetime.fromisoformat(sys.argv[2]), None)[0])")
        for zone in ("UTC", "America/Los_Angeles"):
            for now, expected in ((vn(7, 23, 59), "broken"), (vn(8, 0, 0), "ok")):
                out = subprocess.run([sys.executable, "-c", code, str(self.setup_.db), iso(now)], cwd=REPO_ROOT,
                                     env={**os.environ, "TZ": zone}, capture_output=True,
                                     text=True, check=True).stdout.strip()
                self.assertEqual(out, expected, (zone, now))

    def test_criterion_27_a_fresh_heartbeat_does_not_hide_an_old_last_poll(self):
        now = vn(7, 7, 15)
        self.zalo(last_ok=now - timedelta(minutes=11))
        with self.conn:
            self.conn.execute("UPDATE zalo_receiver SET heartbeat_at = ?", (iso(now),))
        self.assertEqual(self.check("bot", now)[0], "broken")

    def test_criterion_27_backup_status_missing_malformed_future_or_old_is_broken_only_with_backup_env(self):
        now = vn(7, 7, 15)
        self.assertIsNone(self.check("backup", now))
        self.setup_.backup_env.write_text("x", encoding="utf-8")
        self.assertEqual(self.check("backup", now)[0], "broken")  # no status file
        for content in ("{not json", "[]", "{}", '{"ok_at": "soon"}',
                        json.dumps({"ok_at": iso(now + timedelta(seconds=1))}),
                        json.dumps({"ok_at": iso(now - timedelta(hours=26, seconds=1))})):
            self.setup_.backup_status.write_text(content, encoding="utf-8")
            result = self.check("backup", now)
            self.assertEqual(result[0], "broken", content)
            self.assertNotIn("kiểm tra lỗi", result[1], content)

    def test_criterion_29_the_window_is_07_30_to_12_00(self):
        self.zalo()
        call = Call()
        self.run_at(vn(7, 7, 29, 59), call)
        self.run_at(vn(7, 12, 0), call)
        self.assertEqual(call.sent, [])
        self.run_at(vn(8, 11, 59), call)
        self.assertEqual(call.texts, ["HASC ổn ✓ 08/12"])

    def test_criterion_29_a_morning_message_failing_until_noon_expires(self):
        self.zalo()
        call = Call(ZaloError("sendMessage: không kết nối được tới Zalo"))
        self.run_at(vn(7, 11, 50), call)
        call.error = None
        self.run_at(vn(7, 12, 0), call)
        self.assertEqual(len(call.sent), 1)
        self.assertEqual(self.notes()[0]["status"], "expired")

    def test_criterion_29_a_clock_moved_back_does_not_send_again(self):
        self.zalo()
        call = Call()
        for hour, minute in ((7, 45), (7, 29), (7, 30), (7, 45)):
            self.run_at(vn(7, hour, minute), call)
        self.assertEqual(call.texts, ["HASC ổn ✓ 07/12"])


class Card(WatchdogTest):
    def setUp(self):
        super().setUp()
        self.app = create_app(db_path=self.setup_.db)
        for name, role in (("emp_user", "employee"), ("boss_user", "boss"), ("admin_user", "admin")):
            create_user(self.conn, name, hash_password("pass"), role=role, active=1)

    def page(self, name):
        client = TestClient(self.app)
        self.assertEqual(client.post("/api/login", json={"username": name, "password": "pass"}).status_code, 200)
        return client.get("/ai")

    def card(self, text):
        found = re.search(r'<section class="card" id="watchdog-card">.*?</section>', text, re.S)
        return found.group(0) if found else None

    def test_criterion_19_admin_sees_the_last_run_each_check_and_the_last_10_messages(self):
        self.assertIn("chưa chạy lần nào", self.card(self.page("admin_user").text))
        self.zalo()
        self.free = GB
        now = datetime.now(timezone.utc)
        with self.conn:
            for i in range(12):
                notify.queue(self.conn, "alert-chat", f"k{i}", f"message-{i:02d}", now)
        self.run_at(now)
        card = self.card(self.page("admin_user").text)
        self.assertNotIn("alert--error", card)
        self.assertIn("Lần kiểm tra cuối", card)
        for label in ("Dịch vụ", "Trang web", "Ổ đĩa", "Bot Zalo", "Đọc ảnh"):
            self.assertIn(label, card)
        self.assertIn("còn 1.0 GB", card)
        self.assertIn("Đã gửi", card)
        self.assertNotIn("alert-chat", card)
        # 12 queued by hand, plus the disk alert (and the morning one, by the time of day): the last 10 show
        self.assertNotIn("message-00", card)
        self.assertIn("message-11", card)
        self.assertEqual(card.count("<td>Đã gửi</td>"), 10)

    def test_criterion_19_a_last_run_older_than_30_minutes_is_red(self):
        with self.conn:
            self.conn.execute("INSERT INTO watchdog_runs (at, finished_at) VALUES (?, ?)",
                              (iso(datetime.now(timezone.utc) - timedelta(minutes=31)),) * 2)
        card = self.card(self.page("admin_user").text)
        self.assertIn('class="alert alert--error" id="watchdog-last-run"', card)

    def test_criterion_19_non_admins_do_not_see_the_card(self):
        self.assertIsNone(self.card(self.page("boss_user").text))
        self.assertNotIn("watchdog-card", self.page("emp_user").text)


class Scripts(unittest.TestCase):
    """The PowerShell parts, checked as text like the backup task's (tests/test_backup.py)."""

    def text(self, name):
        return (REPO_ROOT / "windows" / name).read_text(encoding="utf-8")

    def function(self, name):
        common = self.text("common.ps1")
        start = common.index(f"function {name}")
        return common[start:common.index("\nfunction ", start + 1)]

    def test_criterion_18_the_task_runs_as_hasc_every_15_minutes_with_no_prompt(self):
        register = self.function("Register-WatchdogTask")
        for part in ('-TaskName "HASC watchdog"', "-m hasc.watchdog --db", "-RepetitionInterval (New-TimeSpan -Minutes 15)",
                     "-MultipleInstances IgnoreNew", "-StartWhenAvailable", "-ExecutionTimeLimit (New-TimeSpan -Minutes 5)",
                     "-User $Account -Password $plain", "-RunLevel Limited -Force", "SeBatchLogonRight",
                     "Get-HascCredential", "Grant-ServiceQuery", '-WorkingDirectory (Join-Path $InstallDir "HASC-OCR")'):
            self.assertIn(part, register)
        self.assertNotIn("Read-Text", register + self.function("Grant-ServiceQuery"))
        install, update = self.text("install.ps1"), self.text("update.ps1")
        self.assertIn("Register-WatchdogTask $InstallDir", install)
        # update.ps1 (-NonInteractive over SSH, and -Repair) runs the bundle's installer with the password
        self.assertIn('& (Join-Path $bundle "install.ps1") @installArgs', update)
        self.assertIn("$installArgs.HascPassword = $HascPassword", update)
        self.assertIn("$installArgs.NonInteractive = $true", update)
        self.assertIn('Unregister-ScheduledTask -TaskName "HASC watchdog"', self.text("delete.ps1"))
        self.assertIn('"ZALO_ALERT_CHAT_ID=$($ZaloAlertChatId.Trim())"', install)

    def test_criterion_30_the_task_is_disabled_and_waited_for_before_files_change_and_enabled_after(self):
        install = self.text("install.ps1")
        stop_at = install.index("    Stop-WatchdogTask")
        self.assertLess(stop_at, install.index("Stop-Service $s -Force"))
        self.assertLess(stop_at, install.index("robocopy.exe"))
        register_at = install.index("Register-WatchdogTask $InstallDir")
        self.assertGreater(register_at, install.index("Wait-Website\n    # Fill"))  # re-enabled after the services are up
        stop = self.function("Stop-WatchdogTask")
        self.assertLess(stop.index("Disable-ScheduledTask"), stop.index("$i -lt 150"))  # 150 x 2 s = 5 minutes
        self.assertIn("Start-Sleep -Seconds 2", stop)
        self.assertIn("throw", stop)
        self.assertIn('Category -eq "ObjectNotFound"', stop)
        self.assertNotIn("Stop-ScheduledTask", stop)

    def test_criterion_30_a_failure_before_any_file_changed_leaves_it_enabled_and_repair_registers_it(self):
        for name in ("install.ps1", "delete.ps1"):
            self.assertIn('if ($script:WatchdogTaskDisabled -and -not $script:FilesTouched) '
                          '{ Enable-ScheduledTask -TaskName "HASC watchdog"', self.text(name))
        self.assertIn('if ($task.State -ne "Disabled") { $script:WatchdogTaskDisabled = $true }',
                      self.function("Stop-WatchdogTask"))
        # -Repair reinstalls through install.ps1, whose Register-ScheduledTask -Force replaces and enables the task;
        # it is not conditional on a setting.
        install = self.text("install.ps1")
        self.assertRegex(install, r'Step "Health watchdog task"\n    Register-WatchdogTask \$InstallDir\n')


if __name__ == "__main__":
    unittest.main()
