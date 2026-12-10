"""AI traces (traces-watchdog-spec part A, criteria 1-9 and 22-24): ai_calls rows around the transport.

Fake transports, fake clocks, made-up sheets; no network, no paid call. Test names carry the criterion number.
"""
from datetime import datetime, timedelta, timezone
import gc
import io
import json
import logging
import multiprocessing
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest

from fastapi.testclient import TestClient
from PIL import Image

from hasc import traces
from hasc.db import create_photo, create_read_job, create_sheet, create_user, get_connection
from hasc.reader.reader import CloudReader, TransportError
from hasc.reader.reading import read_sheet
from hasc.web.app import create_app
from hasc.web.security import hash_password
from hasc.worker import gate, jobs
from tests.test_zalo_gate import FakeTransport as GateFake, GateTest, front, vn

NAMES = {"customers": {"Toàn Mỹ": ["T-Mỹ"]}, "products": {"GT": []}}
GOOD = "layout=form_a day=1 month=10 year=2026 shift=1\nroll_code=1 gross_kg=17,6 core_kg=0,8 net_kg=16,8"
THICKNESSES = " ".join(f"thickness_{i}=60" for i in range(1, 7))
BAD_MATH = f"layout=form_a day=1 month=10 year=2026 shift=1\nroll_code=1 {THICKNESSES} thickness_avg=65"
USAGE = {"cost": 0.003, "prompt_tokens": 1200, "completion_tokens": 60}


def reply(text, usage=USAGE):
    return {"id": "gen-1", "model": "m", "choices": [{"message": {"content": text}}], "usage": dict(usage)}


class Script:
    """A transport that answers from a list: a reply dict, or an exception to raise."""

    def __init__(self, *answers):
        self.answers, self.bodies = list(answers), []

    def __call__(self, body):
        self.bodies.append(body)
        answer = self.answers.pop(0)
        if isinstance(answer, BaseException):
            raise answer
        return answer


def die_in_transport(db_path):
    """Child process of criterion 22: the process ends inside the transport, after the prewrite."""
    conn = get_connection(db_path)
    transport = traces.TracedTransport(lambda body: os._exit(9), lambda: conn)
    with traces.links(kind="read"):
        transport({"model": "primary", "messages": []})


def jpeg(size=(200, 100)):
    out = io.BytesIO()
    Image.new("RGB", size, "white").save(out, "JPEG")
    return out.getvalue()


class TraceTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.db_path = self.root / "hasc.db"
        self.conn = get_connection(self.db_path)
        self.addCleanup(gc.collect)
        self.addCleanup(self.conn.close)
        (self.root / "scratch").mkdir()

    def traced(self, *answers, names=NAMES, fallback=None):
        self.script = Script(*answers)
        transport = traces.TracedTransport(self.script, lambda: self.conn)
        return CloudReader(transport, names, "primary", fallback, sleep=lambda s: None)

    def queue(self):
        sheet = create_sheet(self.conn, form="BMMT01-2022/HASC", machine="T6", production_date="2026-10-21", shift=1)
        path = self.root / "photo.jpg"
        path.write_bytes(jpeg())
        photo = create_photo(self.conn, sheet_id=sheet, path=str(path), sha256="h1")
        return sheet, photo, create_read_job(self.conn, photo_id=photo)

    def calls(self, **where):
        sql = "SELECT * FROM ai_calls" + "".join(f" WHERE {k} = ?" if i == 0 else f" AND {k} = ?"
                                                  for i, k in enumerate(where)) + " ORDER BY id"
        return self.conn.execute(sql, tuple(where.values())).fetchall()


class Reads(TraceTest):
    def test_criterion_1_a_first_try_read_writes_one_linked_row(self):
        sheet, photo, job_id = self.queue()
        cloud = self.traced(reply("none"), reply(GOOD))
        reader = type("R", (), {"turn": lambda s, i: cloud.turn(i), "read": lambda s, p: read_sheet(cloud, Path(p).read_bytes())})()
        jobs.run_pending(self.conn, reader, self.root / "scratch")
        (turn, read) = self.calls()
        self.assertEqual((turn["kind"], read["kind"]), ("turn", "read"))
        self.assertEqual((read["model"], read["attempt"], read["outcome"]), ("primary", 1, "ok"))
        self.assertEqual((read["photo_id"], read["read_job_id"], read["gate_call_id"]), (photo, job_id, None))
        self.assertEqual((read["prompt_tokens"], read["completion_tokens"], read["cost_usd"]), (1200, 60, 0.003))
        self.assertEqual(read["raw_reply"], GOOD)
        self.assertEqual(len(read["prompt_hash"]), 12)
        self.assertGreaterEqual(read["latency_ms"], 0)

    def test_criterion_2_two_invalid_replies_then_ok_make_three_rows_with_raw_replies(self):
        cloud = self.traced(reply("nonsense one"), reply("nonsense two"), reply(GOOD))
        cloud.read(b"jpg")
        rows = self.calls()
        self.assertEqual([(r["attempt"], r["outcome"]) for r in rows],
                         [(1, "invalid_reply"), (2, "invalid_reply"), (3, "ok")])
        self.assertEqual([r["raw_reply"] for r in rows], ["nonsense one", "nonsense two", GOOD])
        self.assertTrue(rows[0]["error"])

    def test_criterion_3_fallback_turn_and_second_read_have_their_own_rows(self):
        cloud = self.traced(*[reply("bad")] * 3, reply(GOOD), fallback="backup")
        cloud.read(b"jpg")
        self.assertEqual([(r["model"], r["attempt"], r["kind"]) for r in self.calls()],
                         [("primary", 1, "read"), ("primary", 2, "read"), ("primary", 3, "read"), ("backup", 1, "read")])
        self.conn.execute("DELETE FROM ai_calls")
        cloud = self.traced(reply(BAD_MATH), reply(GOOD))  # the first read fails the thickness average rule: a second read follows
        read_sheet(cloud, b"jpg")
        self.assertEqual([(r["kind"], r["attempt"]) for r in self.calls()], [("read", 1), ("read_second", 1)])
        self.conn.execute("DELETE FROM ai_calls")
        cloud = self.traced(reply("none"))
        cloud.turn(jpeg())
        self.assertEqual([r["kind"] for r in self.calls()], ["turn"])


class Gate(GateTest):
    def setUp(self):
        super().setUp()
        self.reader.transport = traces.TracedTransport(self.transport, lambda: self.conn)

    def test_criterion_3_a_gate_dispatch_writes_a_gate_row_linked_to_its_gate_call(self):
        self.deliver(vn(2026, 10, 19, 15))
        self.batch(front())
        (call,) = self.conn.execute("SELECT * FROM ai_calls").fetchall()
        gate_call = self.conn.execute("SELECT id FROM gate_calls").fetchone()
        self.assertEqual((call["kind"], call["gate_call_id"], call["outcome"], call["attempt"]), ("gate", gate_call["id"], "ok", 1))
        self.assertIn("layout=form_a", call["raw_reply"])

    def test_criterion_23_a_gate_reply_the_parser_rejects_is_invalid_reply(self):
        self.deliver(vn(2026, 10, 19, 15))
        self.batch("I cannot read this photo")
        (call,) = self.conn.execute("SELECT * FROM ai_calls").fetchall()
        self.assertEqual((call["outcome"], call["raw_reply"]), ("invalid_reply", "I cannot read this photo"))
        self.assertEqual(self.conn.execute("SELECT ok FROM gate_calls").fetchone()["ok"], 1, "gate_calls rows are as before")

    def test_criterion_23_a_gate_reply_that_is_not_text_is_invalid_reply(self):
        self.deliver(vn(2026, 10, 19, 15))
        self.transport.replies.append(["not", "text"])
        run_counts = gate.run_gate_batch(self.conn, self.reader, self.photos, vn(2026, 10, 19, 23))
        self.assertEqual(run_counts["error"], 1)
        (call,) = self.conn.execute("SELECT outcome FROM ai_calls").fetchall()
        self.assertEqual(call["outcome"], "invalid_reply")

    def test_criterion_7_gate_calls_are_unchanged_when_the_trace_write_fails(self):
        self.deliver(vn(2026, 10, 19, 15))
        self.batch(front())
        with_trace = [tuple(r) for r in self.conn.execute(
            "SELECT inbox_id, ok, cost_usd, prompt_tokens, completion_tokens, error FROM gate_calls")]
        self.conn.execute("DELETE FROM gate_calls")
        self.conn.execute("DELETE FROM zalo_inbox")
        self.conn.execute("DROP TABLE ai_calls")
        self.deliver(vn(2026, 10, 19, 15))
        with self.assertLogs("hasc.traces", logging.WARNING):
            self.batch(front())
        without = [tuple(r) for r in self.conn.execute(
            "SELECT inbox_id, ok, cost_usd, prompt_tokens, completion_tokens, error FROM gate_calls")]
        self.assertEqual([r[1:] for r in without], [r[1:] for r in with_trace])


class Outcomes(TraceTest):
    def test_criterion_4_timeout_has_no_raw_reply_and_an_http_error_keeps_300_chars(self):
        cloud = self.traced(TransportError("slow", timeout=True), TransportError("HTTP 500: " + "x" * 400),
                            reply(GOOD))
        cloud.read(b"jpg")
        timeout, http, ok = self.calls()
        self.assertEqual((timeout["outcome"], timeout["raw_reply"]), ("timeout", None))
        self.assertEqual((http["outcome"], len(http["error"]), http["raw_reply"]), ("transport_error", 300, None))
        self.assertTrue(http["error"].startswith("HTTP 500: xxx"))
        self.assertEqual(ok["outcome"], "ok")

    def test_criterion_5_a_process_killed_in_the_transport_leaves_the_row_interrupted(self):
        cloud = self.traced(SystemExit(1))
        with self.assertRaises(SystemExit):
            cloud.read(b"jpg")
        (row,) = self.calls()
        self.assertEqual(row["outcome"], "interrupted")
        self.assertEqual((row["prompt_tokens"], row["completion_tokens"], row["cost_usd"], row["raw_reply"]),
                         (None, None, None, None))

    def test_criterion_6_the_prompt_hash_follows_the_filled_in_prompt(self):
        hashes = []
        for names in (NAMES, NAMES, {"customers": {"Toàn Mỹ": ["T-Mỹ", "TM"]}, "products": {"GT": []}}):
            self.traced(reply(GOOD), names=names).read(b"jpg")
            hashes.append(self.calls()[-1]["prompt_hash"])
        self.assertEqual(hashes[0], hashes[1])
        self.assertNotEqual(hashes[0], hashes[2])


class Failures(TraceTest):
    def run_job(self, trace):
        _, _, job_id = self.queue()
        cloud = CloudReader(traces.TracedTransport(Script(reply("none"), reply(GOOD)), lambda: self.conn) if trace
                            else Script(reply("none"), reply(GOOD)), NAMES, "primary", sleep=lambda s: None)
        reader = type("R", (), {"turn": lambda s, i: cloud.turn(i), "read": lambda s, p: read_sheet(cloud, Path(p).read_bytes())})()
        jobs.run_pending(self.conn, reader, self.root / "scratch")
        return tuple(self.conn.execute("SELECT status, cost_usd, prompt_tokens, completion_tokens FROM read_jobs WHERE id = ?",
                                       (job_id,)).fetchone())

    def test_criterion_7_a_trace_write_that_raises_still_completes_the_read_with_the_same_totals(self):
        plain = self.run_job(trace=False)
        self.conn.execute("DELETE FROM sheets")  # photos and read jobs go with them
        self.conn.execute("DROP TABLE ai_calls")
        with self.assertLogs("hasc.traces", logging.WARNING):
            traced = self.run_job(trace=True)
        self.assertEqual(traced, plain)
        self.assertEqual(plain[0], "done")

    def test_criterion_22_a_failed_prewrite_still_sends_and_logs_one_line_per_call(self):
        self.conn.execute("DROP TABLE ai_calls")
        cloud = self.traced(reply(GOOD))
        with self.assertLogs("hasc.traces", logging.WARNING) as logs:
            result = cloud.read(b"jpg")
        self.assertEqual(result["layout"], "form_a")
        self.assertEqual(len(self.script.bodies), 1, "the call went out untraced")
        self.assertEqual(len(logs.records), 1)

    def test_criterion_22_a_call_killed_after_a_good_prewrite_leaves_interrupted_with_null_usage(self):
        ctx = multiprocessing.get_context("spawn")  # Windows has no fork
        self.conn.commit()
        process = ctx.Process(target=die_in_transport, args=(self.db_path,))
        process.start()
        process.join(20)
        self.assertEqual(process.exitcode, 9)
        (row,) = self.calls()
        self.assertEqual((row["outcome"], row["prompt_tokens"], row["completion_tokens"], row["cost_usd"]),
                         ("interrupted", None, None, None))

    def test_criterion_23_an_http_200_the_reader_rejects_is_invalid_reply_not_ok(self):
        self.traced(reply("layout=maybe"), reply(GOOD)).read(b"jpg")
        self.assertEqual([r["outcome"] for r in self.calls()], ["invalid_reply", "ok"])

    def test_criterion_23_a_reply_with_no_message_text_keeps_only_the_allowlisted_keys(self):
        envelope = {"id": "gen-9", "model": "m", "choices": [{"finish_reason": "length"}], "usage": USAGE,
                    "error": {"code": 1}, "echo": "PROMPT-MARKER", "images": ["IMAGE-MARKER"]}
        self.traced(envelope, reply(GOOD)).read(b"jpg")
        first = self.calls()[0]
        self.assertEqual(first["outcome"], "invalid_reply")
        self.assertEqual(set(json.loads(first["raw_reply"])), {"id", "model", "choices", "usage", "error"})
        self.assertNotIn("MARKER", first["raw_reply"])


class RoundTwo(TraceTest):
    NOW = datetime(2026, 12, 7, 3, 0, tzinfo=timezone.utc)

    def seed(self, count, age):
        at = (self.NOW - age).isoformat(timespec="microseconds")
        with self.conn:
            self.conn.executemany("INSERT INTO ai_calls (at, kind, outcome, raw_reply) VALUES (?, 'read', 'ok', 'text')",
                                  [(at,)] * count)

    def test_criterion_23_markers_nested_inside_choices_are_not_stored(self):
        envelope = {"id": "gen-9", "model": "m", "usage": USAGE, "choices": [
            {"finish_reason": "stop", "index": 0, "echo": "CHOICE-MARKER",
             "message": {"role": "assistant", "content": None, "refusal": "no", "prompt": "PROMPT-MARKER",
                         "images": ["IMAGE-MARKER"]}}]}
        self.traced(envelope, reply(GOOD)).read(b"jpg")
        stored = self.calls()[0]["raw_reply"]
        self.assertNotIn("MARKER", stored)
        self.assertEqual(json.loads(stored)["choices"],
                         [{"finish_reason": "stop", "index": 0, "message": {"role": "assistant", "refusal": "no"}}])

    def test_criterion_23_a_reply_the_parser_trips_over_is_invalid_reply(self):
        cloud = self.traced({"choices": [{"message": {"content": ["not", "text"]}}], "usage": USAGE})
        with self.assertRaises(TypeError):  # the reader's own behaviour, unchanged
            cloud.read(b"jpg")
        self.assertEqual([r["outcome"] for r in self.calls()], ["invalid_reply"])

    def test_criterion_23_an_unrecognised_turn_word_is_invalid_reply_and_keeps_rotation_zero(self):
        cloud = self.traced(reply("sideways"), reply("left"))
        self.assertEqual(cloud.turn(jpeg())[0], 0)
        self.assertEqual(cloud.turn(jpeg())[0], 90)
        self.assertEqual([r["outcome"] for r in self.calls()], ["invalid_reply", "ok"])

    def test_criterion_24_a_lock_held_for_most_of_the_budget_is_waited_out_within_it(self):
        import threading
        import time
        self.seed(10, timedelta(days=100))
        self.conn.commit()
        holder = sqlite3.connect(self.db_path, check_same_thread=False)
        holder.execute("BEGIN IMMEDIATE")
        threading.Timer(2.5, holder.rollback).start()
        self.addCleanup(holder.close)
        started = time.monotonic()
        done = traces.blank_old_replies(self.conn, self.NOW, budget=3, busy_ms=300)
        self.assertTrue(done, "the lock was released inside the budget, so the pass finished")
        self.assertLess(time.monotonic() - started, 3 + 0.5)
        self.conn.commit()
        holder.close()
        # a lock that outlasts the budget ends the pass at about budget + one busy wait
        self.seed(10, timedelta(days=100))
        self.conn.commit()
        other = sqlite3.connect(self.db_path)
        other.execute("BEGIN IMMEDIATE")
        self.addCleanup(other.close)
        started = time.monotonic()
        self.assertFalse(traces.blank_old_replies(self.conn, self.NOW, budget=1, busy_ms=300))
        self.assertLess(time.monotonic() - started, 1 + 0.5)
        self.assertEqual(self.conn.execute("PRAGMA busy_timeout").fetchone()[0], 5000, "the connection's own wait is restored")


class Retention(TraceTest):
    NOW = datetime(2026, 12, 7, 3, 0, tzinfo=timezone.utc)

    def seed(self, count, age):
        at = (self.NOW - age).isoformat(timespec="microseconds")
        with self.conn:
            self.conn.executemany(
                "INSERT INTO ai_calls (at, kind, model, outcome, raw_reply, cost_usd, error) VALUES (?, 'read', 'm', 'ok', 'text', 0.5, 'e')",
                [(at,)] * count)

    def test_criterion_9_rows_older_than_90_days_lose_only_their_raw_reply(self):
        self.seed(3, timedelta(days=90, seconds=1))
        self.seed(2, timedelta(days=89))
        self.assertTrue(traces.blank_old_replies(self.conn, self.NOW))
        old = self.conn.execute("SELECT * FROM ai_calls WHERE raw_reply IS NULL").fetchall()
        self.assertEqual(len(old), 3)
        self.assertTrue(all((r["cost_usd"], r["error"], r["model"]) == (0.5, "e", "m") for r in old))
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM ai_calls WHERE raw_reply = 'text'").fetchone()[0], 2)

    def test_criterion_24_two_thousand_rows_stop_at_the_budget_and_finish_next_run(self):
        self.seed(2000, timedelta(days=100))
        ticks = iter(range(0, 1000, 6))  # a fake clock: 6 s per look
        self.assertFalse(traces.blank_old_replies(self.conn, self.NOW, clock=lambda: next(ticks)))
        left = self.conn.execute("SELECT COUNT(*) FROM ai_calls WHERE raw_reply IS NOT NULL").fetchone()[0]
        self.assertEqual(left, 1000, "two batches of 500, then the 10 s budget ended the pass")
        self.assertTrue(traces.blank_old_replies(self.conn, self.NOW))
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM ai_calls WHERE raw_reply IS NOT NULL").fetchone()[0], 0)

    def test_criterion_24_a_row_exactly_90_days_old_is_kept(self):
        self.seed(1, timedelta(days=90))
        self.assertTrue(traces.blank_old_replies(self.conn, self.NOW))
        self.assertEqual(self.conn.execute("SELECT raw_reply FROM ai_calls").fetchone()[0], "text")

    def test_criterion_24_a_held_write_lock_stops_the_pass_and_never_raises(self):
        self.seed(10, timedelta(days=100))
        self.conn.commit()
        holder = sqlite3.connect(self.db_path)
        holder.execute("BEGIN IMMEDIATE")
        self.addCleanup(holder.close)
        self.conn.execute("PRAGMA busy_timeout = 50")
        self.assertFalse(traces.blank_old_replies(self.conn, self.NOW))
        holder.rollback()
        self.assertTrue(traces.blank_old_replies(self.conn, self.NOW))


class Pages(TraceTest):
    def setUp(self):
        super().setUp()
        self.app = create_app(db_path=self.db_path)
        for name, role in (("emp_user", "employee"), ("boss_user", "boss"), ("admin_user", "admin")):
            create_user(self.conn, name, hash_password("pass"), role=role, active=1)
        self.sheet, self.photo, _ = self.queue()
        with self.conn:
            self.call_id = self.conn.execute("""
                INSERT INTO ai_calls (at, kind, model, photo_id, attempt, outcome, raw_reply)
                VALUES ('2026-12-07T01:00:00.000000+00:00', 'read', 'primary', ?, 1, 'ok', 'RAW-SECRET-REPLY')
            """, (self.photo,)).lastrowid

    def client(self, name):
        client = TestClient(self.app)
        self.assertEqual(client.post("/api/login", json={"username": name, "password": "pass"}).status_code, 200)
        return client

    def test_criterion_8_admin_sees_the_list_and_the_raw_reply_others_get_403_and_no_reply(self):
        admin = self.client("admin_user")
        page = admin.get("/ai")
        self.assertIn("Lượt gọi AI", page.text)
        self.assertIn(f"/ai/calls/{self.call_id}", page.text)
        detail = admin.get(f"/ai/calls/{self.call_id}")
        self.assertEqual(detail.status_code, 200)
        self.assertIn("RAW-SECRET-REPLY", detail.text)
        self.assertIn(f"/office/sheets/{self.sheet}", detail.text)
        self.assertIn(f'<span class="num">#{self.photo}</span>', detail.text)
        self.assertNotIn("RAW-SECRET-REPLY", page.text, "the list carries no raw reply")
        for name in ("boss_user", "emp_user"):
            other = self.client(name)
            self.assertEqual(other.get(f"/ai/calls/{self.call_id}").status_code, 403)
            ai = other.get("/ai")
            self.assertNotIn("RAW-SECRET-REPLY", ai.text)
            self.assertNotIn("Lượt gọi AI", ai.text)

    def test_criterion_8_a_failed_reads_error_text_reaches_admins_only(self):
        from hasc.worker import jobs as worker_jobs
        cloud = CloudReader(traces.TracedTransport(lambda body: reply("layout=MARKER-CUSTOMER"), lambda: self.conn),
                            NAMES, "primary", sleep=lambda s: None)
        reader = type("R", (), {"turn": lambda s, i: cloud.turn(i),
                                "read": lambda s, p: read_sheet(cloud, Path(p).read_bytes())})()
        worker_jobs.run_pending(self.conn, reader, self.root / "scratch")
        self.assertEqual(self.conn.execute("SELECT status FROM read_jobs").fetchone()[0], "failed")
        admin = self.client("admin_user")
        for path in ("/ai", "/ai/partial", "/api/ai/stats"):
            self.assertIn("MARKER-CUSTOMER", admin.get(path).text, path)
        boss = self.client("boss_user")
        for path in ("/ai", "/ai/partial", "/api/ai/stats"):
            res = boss.get(path)
            self.assertEqual(res.status_code, 200, path)
            self.assertNotIn("MARKER-CUSTOMER", res.text, path)
        self.assertIn("đọc ảnh không được", boss.get("/ai/partial").text)

    def test_criterion_8_the_list_filters_by_kind_outcome_and_sheet(self):
        with self.conn:
            self.conn.execute("INSERT INTO ai_calls (at, kind, outcome) VALUES ('2026-12-07T02:00:00.000000+00:00', 'gate', 'timeout')")
        admin = self.client("admin_user")
        self.assertNotIn("/ai/calls/2\"", admin.get(f"/ai?sheet={self.sheet}").text)
        self.assertIn("/ai/calls/2\"", admin.get("/ai?kind=gate&outcome=timeout").text)
        self.assertNotIn(f"/ai/calls/{self.call_id}\"", admin.get("/ai?kind=gate").text)

    def test_criterion_8_the_review_screen_links_to_the_calls_for_admins_only(self):
        link = f"/ai?sheet={self.sheet}"
        self.assertIn(link, self.client("admin_user").get(f"/office/sheets/{self.sheet}").text)
        for name in ("boss_user", "emp_user"):
            self.assertNotIn(link, self.client(name).get(f"/office/sheets/{self.sheet}").text)


if __name__ == "__main__":
    unittest.main()
