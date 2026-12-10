"""Shared fakes for the bot-reply tests (spec 012): a fake clock, a fake Zalo server, event builders.

The fake server is the `call` the receiver and the outbox use: it hands out queued events for getUpdates, answers
getMe and getWebhookInfo, and records every sendMessage. No network, no real message.
"""
from datetime import datetime, timedelta, timezone
import io
import unittest
from unittest import mock

from PIL import Image

from hasc.zalo.receiver import ZaloError, ZaloUncertain

TOKEN = "123456:fake-token"
START = datetime(2026, 12, 10, 3, 0, 0, tzinfo=timezone.utc)  # 10:00 Vietnam time
SIGNED = "https://zalo.example/p.jpg?sig=secret"


class Kill(BaseException):
    """A process killed mid-step: nothing after it runs, and no `except Exception` catches it."""


class Clock:
    def __init__(self, now=START):
        self.now = now

    def __call__(self):
        return self.now

    def advance(self, seconds=0, minutes=0, hours=0):
        self.now += timedelta(seconds=seconds, minutes=minutes, hours=hours)

    def iso(self):
        return self.now.isoformat()


class FakeZalo:
    """The fake Zalo server. `sent` holds (chat_id, text) of every message Zalo accepted."""

    def __init__(self):
        self.updates, self.sent, self.attempts = [], [], []
        self.errors = []  # exceptions to raise, one per sendMessage, oldest first; None means accept
        self.during = None  # called inside a sendMessage, before Zalo answers
        self.after_accept = None  # called after Zalo accepted a message, before the caller learns it

    def __call__(self, token, method, payload=None, timeout=None):
        if method == "getUpdates":
            batch, self.updates = self.updates, []
            return batch or None
        if method in ("getMe", "getWebhookInfo"):
            return {}
        assert method == "sendMessage", method
        self.attempts.append((payload["chat_id"], payload["text"]))
        if self.during:
            self.during()
        error = self.errors.pop(0) if self.errors else None
        if error:
            raise error
        self.sent.append((payload["chat_id"], payload["text"]))
        if self.after_accept:
            self.after_accept()
        return {"message_id": f"m{len(self.sent)}"}

    def texts(self, chat_id=None):
        return [t for c, t in self.sent if chat_id in (None, c)]


def error(kind="refused"):
    return ZaloUncertain("sendMessage: hết thời gian chờ kết nối") if kind == "uncertain" else ZaloError("sendMessage: HTTP 400")


def text_event(sender_id, text, mid="t1", name="Công nhân A", chat_id=None):
    return {"event_name": "message.text.received", "message": {
        "message_id": mid, "date": 1762850000000, "text": text,
        "from": {"id": sender_id, "display_name": name, "is_bot": False},
        "chat": {"id": chat_id or sender_id, "chat_type": "PRIVATE"}}}


def photo_event(sender_id, mid="p1", name="Công nhân A", chat_id=None, chat_type="PRIVATE", url=SIGNED,
                date_ms=1762850001000):
    return {"event_name": "message.image.received", "message": {
        "message_id": mid, "date": date_ms, "photo_url": url,
        "from": {"id": sender_id, "display_name": name, "is_bot": False},
        "chat": {"id": chat_id or sender_id, "chat_type": chat_type}}}


def jpeg(color=(200, 200, 200), size=(60, 40)):
    out = io.BytesIO()
    Image.new("RGB", size, color).save(out, "JPEG")
    return out.getvalue()


def patch_clock(test: unittest.TestCase, clock: Clock):
    """Every `now_iso()` the receiver and the join code stamp reads the fake clock."""
    for target in ("hasc.zalo.receiver.now_iso", "hasc.zalo.join.now_iso"):
        patcher = mock.patch(target, clock.iso)
        patcher.start()
        test.addCleanup(patcher.stop)
