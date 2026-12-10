"""Bot replies (decision 012, bot-replies spec r4): what the bot says back, and when it may say it.

Every reply is a row in the shared outbox `notifications` with a key that starts with `reply:`. Queueing is cheap and
happens inside the transaction that caused it (a photo's receipt window closing, a failed download, a join, a gate
verdict), so a crash never loses or doubles a reply. This module sends them: the receiver calls `Replies.step` after
every poll and between downloads; the watchdog never touches `reply:*` rows (hasc.notify, `scope`).

Whether a reply may go out is decided from the state at that moment, both when it is queued and again right before
it is sent (`HASC_BOT_REPLIES=0|staging|1`, spec R10). A reply is never sent twice and may be lost (R9).
"""
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
import sys

from hasc import notify
from hasc.zalo.join import get_join_code, is_approved_sender

MODES = ("0", "staging", "1")
WINDOW_GAP = timedelta(seconds=30)  # a photo at most this long after the window's last photo joins it
WINDOW_CAP = timedelta(seconds=120)  # and joins only while it is less than this long after the window's first
LIFETIME = timedelta(hours=2)  # a reply never leaves the outbox later than this after it was queued (OPEN-1)
RETRY = timedelta(minutes=1)
MAX_ATTEMPTS = 2
STALE_CLAIM = timedelta(minutes=5)  # a `sending` reply older than this was stranded by a stop or an exception
PRE_RELEASE = "pre-release"

WELCOME = ("Xin chào{name}! 👋 Đây là trợ lý nhận ảnh báo cáo sản xuất của HASC. Để bắt đầu, bạn hãy nhắn mã tham gia "
           "in trên tờ hướng dẫn dán tại xưởng.")
JOINED = "Đã kích hoạt ✓ Cảm ơn {name}! Từ giờ bạn chỉ cần chụp và gửi ảnh phiếu sản xuất vào đây."
DUPLICATE = "Ảnh này đã nhận trước đó ✓"
FAILED = "Không tải được ảnh, vui lòng gửi lại."
NOT_FORM = "Ảnh này không phải báo cáo máy thổi."

# Reply kinds: the key's second part. Photo replies name an inbox row, onboarding replies name a sender.
PHOTO_KINDS = ("receipt", "dup", "failed", "notform")
ENDED = ("sent", "failed", "expired", "skipped")


def mode_from(value) -> str:
    """The `HASC_BOT_REPLIES` setting: '0' (also when unset or unknown), 'staging' or '1'."""
    value = str(value or "").strip().lower()
    return value if value in MODES else "0"


def receipt_text(count: int) -> str:
    return "Đã nhận ảnh ✓" if count == 1 else f"Đã nhận {count} ảnh ✓"


def welcome_text(name: str | None) -> str:
    return WELCOME.format(name=f" {name}" if name else "")


def joined_text(name: str | None) -> str:
    return JOINED.format(name=name or "bạn")


def _stamp(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).isoformat()


def _parse(value: str) -> datetime:
    moment = datetime.fromisoformat(value)
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)


def queue_joined(conn, sender_id, message_id, chat_id, name, now: datetime) -> None:
    """R7: the join confirm, queued in the transaction that activates the sender. The caller commits."""
    notify.queue(conn, chat_id, f"reply:joined:{sender_id}:{message_id or '-'}", joined_text(name), now,
                 now + LIFETIME)


def queue_not_form(conn, row, now: datetime) -> None:
    """R5: B8, queued in the transaction that settles a private-chat photo as not_form. The caller commits.
    The worker does not read the switch; the receiver's send-time check decides."""
    if row["chat_type"] == "PRIVATE" and row["receipt_key"] != PRE_RELEASE:
        notify.queue(conn, row["chat_id"], f"reply:notform:{row['id']}", NOT_FORM, now, now + LIFETIME)


@dataclass
class Replies:
    """The receiver's reply settings, read at start-up, and the sender of its replies."""
    mode: str = "0"
    sources: dict = field(default_factory=dict)  # ("PRIVATE", sender id) -> 1 staging / 0 pilot, from the env file
    clock: callable = lambda: datetime.now(timezone.utc)
    recovered: bool = False  # the first drain after a start fails every stranded claim, whatever its age

    # --- eligibility (R10) ------------------------------------------------------------------------------

    def allowed(self, conn, kind: str, sender_id: str | None) -> bool:
        """Whether a reply of this kind to this sender may be queued or sent now."""
        if not sender_id:
            return False
        if kind == "joined":  # the confirm works under every switch, while the sender is still approved
            return is_approved_sender(conn, sender_id)
        if self.mode == "0":
            return False
        listed = self.sources.get(("PRIVATE", sender_id))
        if kind == "welcome":
            return (self.mode == "1" and listed is None and not _has_row(conn, sender_id)
                    and bool(get_join_code(conn)))
        if self.mode == "staging":
            return listed == 1
        return listed is not None or is_approved_sender(conn, sender_id)

    # --- queueing, at the receiver ----------------------------------------------------------------------

    def queue_welcome(self, conn, sender_id, chat_id, name, now: datetime | None = None) -> None:
        """R6: the welcome, once per sender ever (the key). The caller commits."""
        if self.allowed(conn, "welcome", sender_id):
            now = now or self.clock()
            notify.queue(conn, chat_id or sender_id, f"reply:welcome:{sender_id}", welcome_text(name), now,
                         now + LIFETIME)

    def queue_failed(self, conn, inbox_id: int, now: datetime | None = None) -> None:
        """R4: C4, queued in the transaction that ends a download as failed or rejected. The caller commits."""
        row = conn.execute("SELECT * FROM zalo_inbox WHERE id = ?", (inbox_id,)).fetchone()
        if row and row["chat_type"] == "PRIVATE" and row["receipt_key"] != PRE_RELEASE \
                and self.allowed(conn, "failed", row["sender_id"]):
            now = now or self.clock()
            notify.queue(conn, row["chat_id"], f"reply:failed:{inbox_id}", FAILED, now, now + LIFETIME)

    def close_windows(self, conn, now: datetime) -> int:
        """R1-R3: queue the receipt (and B9) of every private chat's finished window. Returns the windows closed."""
        rows = conn.execute("""
            SELECT i.id, i.chat_id, i.sender_id, i.received_at, i.status,
                   i.sha256 IS NOT NULL AS saved,
                   i.sha256 IS NOT NULL AND EXISTS (SELECT 1 FROM zalo_inbox e WHERE e.chat_id = i.chat_id
                                                    AND e.sha256 = i.sha256 AND e.id < i.id) AS duplicate
            FROM zalo_inbox i WHERE i.chat_type = 'PRIVATE' AND i.receipt_key IS NULL ORDER BY i.chat_id, i.id
        """).fetchall()
        closed = 0
        for window, last_of_chat in _windows(rows):
            first, last = _parse(window[0]["received_at"]), _parse(window[-1]["received_at"])
            finished = not last_of_chat or now - last >= WINDOW_GAP or now - first >= WINDOW_CAP
            if finished and all(r["status"] != "received" for r in window):
                self._queue_window(conn, window, now)
                closed += 1
        return closed

    def _queue_window(self, conn, window, now: datetime) -> None:
        first = window[0]
        key = f"reply:receipt:{first['id']}"
        new = sum(1 for r in window if r["saved"] and not r["duplicate"])
        repeats = sum(1 for r in window if r["duplicate"])
        with conn:  # the receipt, the B9 and the window's membership commit together
            if self.allowed(conn, "receipt", first["sender_id"]):
                expires = now + LIFETIME
                if new:
                    notify.queue(conn, first["chat_id"], key, receipt_text(new), now, expires)
                if repeats:
                    notify.queue(conn, first["chat_id"], f"reply:dup:{first['id']}", DUPLICATE, now, expires)
            conn.execute(f"UPDATE zalo_inbox SET receipt_key = ? WHERE receipt_key IS NULL AND id IN "
                         f"({','.join('?' * len(window))})", (key, *(r["id"] for r in window)))

    # --- sending, at the receiver -----------------------------------------------------------------------

    def judge(self, conn):
        """The send-time check for notify.send_due (R10, R5): skip what is no longer allowed, hold B8 for its receipt."""
        def judge(row, now):
            kind, sender_id, inbox = _identify(conn, row["key"])
            if kind in PHOTO_KINDS and (inbox is None or inbox["chat_type"] != "PRIVATE"):
                return "skipped"
            if not self.allowed(conn, kind, sender_id):
                return "skipped"
            if kind == "notform" and not _receipt_ended(conn, inbox):
                return notify.HOLD
            return None
        return judge

    def drain(self, conn, token, call) -> None:
        """Send what is due. The first drain after a start also fails every claim an earlier run left in `sending`."""
        stale = timedelta(0) if not self.recovered else STALE_CLAIM
        self.recovered = True
        notify.send_due(conn, token, call=call, clock=self.clock, scope=notify.REPLIES, retry=RETRY,
                        max_attempts=MAX_ATTEMPTS, recover_after=stale, judge=self.judge(conn))

    def step(self, conn, token, call) -> None:
        """One loop pass: close finished windows, then send. An error here never stops the receiver."""
        for work in (lambda: self.close_windows(conn, self.clock()), lambda: self.drain(conn, token, call)):
            try:
                work()
            except Exception as error:
                print(f"Reply step failed: {type(error).__name__}", file=sys.stderr, flush=True)


def _windows(rows):
    """R2: split each chat's unassigned photos (in id order) into windows. Yields (rows, is the chat's last window)."""
    chats: dict[str, list] = {}
    for row in rows:
        chats.setdefault(row["chat_id"], []).append(row)
    for chat_rows in chats.values():
        windows: list[list] = []
        for row in chat_rows:
            at = _parse(row["received_at"])
            if windows and at - _parse(windows[-1][-1]["received_at"]) <= WINDOW_GAP \
                    and at - _parse(windows[-1][0]["received_at"]) < WINDOW_CAP:
                windows[-1].append(row)
            else:
                windows.append([row])
        for position, window in enumerate(windows):
            yield window, position == len(windows) - 1


def _has_row(conn, sender_id) -> bool:
    return conn.execute("SELECT 1 FROM zalo_senders WHERE sender_id = ?", (sender_id,)).fetchone() is not None


def _identify(conn, key: str):
    """(kind, sender id, inbox row or None) of a reply key. IDs hold no ':'."""
    parts = key.split(":")
    kind = parts[1] if len(parts) > 2 else ""
    if kind in ("welcome", "joined"):
        return kind, parts[2], None
    inbox = None
    if kind in PHOTO_KINDS and parts[2].isdigit():
        inbox = conn.execute("SELECT * FROM zalo_inbox WHERE id = ?", (int(parts[2]),)).fetchone()
    return kind, inbox["sender_id"] if inbox else None, inbox


def _receipt_ended(conn, inbox) -> bool:
    """B8 waits for its photo's window to close and for that window's receipt (when one was queued) to end."""
    if not inbox["receipt_key"]:
        return False
    receipt = conn.execute("SELECT status FROM notifications WHERE key = ?", (inbox["receipt_key"],)).fetchone()
    return receipt is None or receipt["status"] in ENDED
