"""Run B spike: the shape line and the single download try for Zalo file events (made-up events, fake fetch)."""
import io
import re
import unittest
from unittest import mock

from hasc.zalo.receiver import ZaloError, poll_once
from tests.test_zalo import SOURCES, TESTER, TOKEN, STRANGER, ZaloTestCase, image_event

SECRET_URL = "https://files.example/secret-path/report.xlsx?sig=hunter2"
SECRET_NAME = "KHSX-secret-name.xlsx"
SECRET_TEXT = "nội dung riêng"
XLSX = b"PK\x03\x04" + b"x" * 100
DATE_MS = 1762850000000


def file_event(sender=TESTER, event="message.file.received", url_key="file_url", url=SECRET_URL, date=DATE_MS):
    file = {"file_name": SECRET_NAME, "file_size": 1234}
    if url_key:
        file[url_key] = url
    return {"event_name": event, "message": {
        "message_id": "m-file-1", "date": date, "message_type": "CHAT_FILE",
        "from": {"id": sender, "display_name": "Tổ trưởng", "is_bot": False},
        "chat": {"id": sender, "chat_type": "PRIVATE"}, "file": file, "text": SECRET_TEXT}}


class FakeFetch:
    def __init__(self, data=XLSX, error=None):
        self.data, self.error, self.urls = data, error, []

    def __call__(self, url):
        self.urls.append(url)
        if self.error:
            raise self.error
        return self.data


class TestFileSpike(ZaloTestCase):
    def run_event(self, event, fetch=None):
        fetch = fetch or FakeFetch()
        with mock.patch("sys.stdout", new_callable=io.StringIO) as out:
            outcome = self.store_with(event, fetch)
        return outcome, out.getvalue(), fetch

    def store_with(self, event, fetch):
        from hasc.zalo.receiver import store_event
        return store_event(self.conn, event, SOURCES, fetch=fetch)

    def test_shape_line_has_paths_and_types_and_no_values(self):
        event = file_event()
        event["message"]["attachments"] = [{"kind": "doc", "size": 3}, {"other": 1}]
        event["message"]["tags"] = []
        _, output, _ = self.run_event(event)
        lines = output.splitlines()
        self.assertTrue(lines[0].startswith("Ignored: message.file.received in PRIVATE chat"))
        shape = lines[1]
        self.assertTrue(shape.startswith("Shape: message.file.received: "))
        paths = shape.removeprefix("Shape: message.file.received: ").split(", ")
        self.assertEqual(paths, sorted(paths))
        for expected in ("event_name:str", "message.file.file_url:str", "message.file.file_size:int",
                         "message.chat.id:str", "message.from.is_bot:bool", "message.date:int",
                         "message.attachments[].kind:str", "message.attachments[].size:int",
                         "message.tags[]:empty"):
            self.assertIn(expected, paths)
        self.assertNotIn("message.attachments[].other:int", paths)
        for value in (SECRET_URL, "hunter2", SECRET_NAME, SECRET_TEXT, "Tổ trưởng", TESTER, str(DATE_MS), "1234"):
            self.assertNotIn(value, output)

    def test_allowed_file_event_downloads_once_and_prints_status_size_magic_delay(self):
        outcome, output, fetch = self.run_event(file_event())
        self.assertEqual(outcome, "ignored")
        self.assertEqual(fetch.urls, [SECRET_URL])
        match = re.search(r"^Spike download: status=ok bytes=104 magic=504b0304 after=(\d+\.\d)$", output, re.M)
        self.assertTrue(match, output)
        self.assertGreater(float(match.group(1)), 0)
        self.assertLess(output.index("Shape:"), output.index("Spike download:"))
        for value in (SECRET_URL, "hunter2", SECRET_NAME, "secret-path"):
            self.assertNotIn(value, output)

    def test_nothing_is_stored_counted_ignored_and_no_reply_queued(self):
        self.run_event(file_event())
        self.assertEqual(self.inbox(), [])
        self.assertEqual(self.conn.execute("SELECT ignored_events FROM zalo_receiver").fetchone()[0], 1)
        replies = [t for (t,) in self.conn.execute("SELECT name FROM sqlite_master WHERE name LIKE '%repl%' AND type = 'table'")]
        for table in replies:
            self.assertEqual(self.conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0], 0)

    def test_url_is_found_under_any_key_containing_url(self):
        _, output, fetch = self.run_event(file_event(url_key="download_url"))
        self.assertEqual(fetch.urls, [SECRET_URL])
        self.assertIn("Spike download: status=ok", output)

    def test_no_download_for_a_sender_that_is_not_allowed(self):
        _, output, fetch = self.run_event(file_event(sender=STRANGER))
        self.assertEqual(fetch.urls, [])
        self.assertIn("not allowed", output)
        self.assertIn("Shape: message.file.received: ", output)
        self.assertNotIn("Spike download", output)

    def test_no_download_for_a_text_event_and_no_shape_line(self):
        _, output, fetch = self.run_event(file_event(event="message.text.received"))
        self.assertEqual(fetch.urls, [])
        self.assertNotIn("Spike download", output)
        self.assertNotIn("Shape:", output)

    def test_other_event_names_get_a_shape_line_but_no_download(self):
        _, output, fetch = self.run_event(file_event(event="message.sticker.received"))
        self.assertEqual(fetch.urls, [])
        self.assertIn("Shape: message.sticker.received: ", output)
        self.assertNotIn("Spike download", output)

    def test_no_url_key_prints_no_url_key(self):
        _, output, fetch = self.run_event(file_event(url_key=None))
        self.assertEqual(fetch.urls, [])
        self.assertIn("Spike download: no url key", output)

    def test_fetch_exception_prints_its_type_only(self):
        for error in (ZaloError(f"boom {SECRET_URL}"), ValueError(SECRET_URL), OSError(SECRET_NAME)):
            _, output, _ = self.run_event(file_event(), FakeFetch(error=error))
            self.assertRegex(output, rf"Spike download: status={type(error).__name__} bytes=0 magic=- after=\d+\.\d")
            self.assertNotIn(SECRET_URL, output)
            self.assertNotIn(SECRET_NAME, output.split("Spike download")[1])

    def test_missing_date_prints_a_question_mark(self):
        _, output, _ = self.run_event(file_event(date=None))
        self.assertIn("Spike download: status=ok bytes=104 magic=504b0304 after=?", output)

    def test_polling_continues_after_a_failing_download(self):
        batch = [file_event(), image_event("g1", chat_id=TESTER, sender=TESTER, chat_type="PRIVATE")]
        calls = []

        def call(token, method, payload=None, **_):
            calls.append(method)
            return batch if method == "getUpdates" else None

        fetch = FakeFetch(error=ZaloError("x"))
        with mock.patch("sys.stdout", new_callable=io.StringIO) as out:
            poll_once(self.conn, TOKEN, SOURCES, self.photos, call=call, fetch=fetch)
        self.assertIn("Spike download: status=ZaloError", out.getvalue())
        self.assertEqual([r["message_id"] for r in self.inbox()], ["g1"])
        self.assertEqual(fetch.urls[0], SECRET_URL)

    def test_image_and_text_events_print_no_shape(self):
        text = {"event_name": "message.text.received",
                "message": {"message_id": "t1", "chat": {"id": TESTER, "chat_type": "PRIVATE"},
                            "from": {"id": TESTER}, "text": SECRET_TEXT}}
        with mock.patch("sys.stdout", new_callable=io.StringIO) as out:
            self.assertEqual(self.store_with(text, FakeFetch()), "ignored")
            self.assertEqual(self.store_with(image_event("p1", chat_id=TESTER, sender=TESTER, chat_type="PRIVATE"),
                                             FakeFetch()), "new")
        self.assertNotIn("Shape:", out.getvalue())
        self.assertNotIn("Spike", out.getvalue())


if __name__ == "__main__":
    unittest.main()
