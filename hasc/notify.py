"""Shared Zalo sender (traces-watchdog-spec R9): messages are queued in `notifications`, then sent oldest first.

A row is marked `sending` before the call, so a crash leaves it `failed`, never sent twice. Only a failure known not
to have delivered (ZaloError) waits RETRY and tries again, up to MAX_ATTEMPTS. A row past `expires_at` is never sent.
"""
from datetime import datetime, timedelta, timezone
import time

from hasc.zalo.receiver import ZaloError, ZaloUncertain, call

MAX_ATTEMPTS = 3
RETRY = timedelta(minutes=10)
LIFETIME = timedelta(hours=24)
SEND_TIMEOUT = 15  # seconds one send may wait
RUN_SECONDS = 120  # no send starts after this much of one send_due call


def _stamp(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).isoformat()


def queue(conn, chat_id, key, text, now: datetime, expires_at: datetime | None = None) -> None:
    """Store one message; a key already stored is left alone. The caller commits."""
    conn.execute("""
        INSERT INTO notifications (key, chat_id, text, status, created_at, expires_at)
        VALUES (?, ?, ?, 'queued', ?, ?) ON CONFLICT (key) DO NOTHING
    """, (key, chat_id, text, _stamp(now), _stamp(expires_at or now + LIFETIME)))


def send_due(conn, token, call=call, clock=lambda: datetime.now(timezone.utc), monotonic=time.monotonic) -> None:
    with conn:  # an earlier run stopped mid-send: the message may have arrived
        conn.execute("UPDATE notifications SET status = 'failed', last_error = 'dừng giữa lúc gửi' "
                     "WHERE status = 'sending'")
    started = monotonic()
    rows = conn.execute("SELECT * FROM notifications WHERE status IN ('queued', 'waiting') ORDER BY id").fetchall()
    for row in rows:
        now = clock()
        if now >= datetime.fromisoformat(row["expires_at"]):
            _save(conn, row["id"], "expired", row["last_error"])
            continue
        if row["status"] == "waiting" and now - datetime.fromisoformat(row["last_try_at"]) < RETRY:
            continue
        if monotonic() - started >= RUN_SECONDS:
            continue  # the next run sends it
        attempts = row["attempts"] + 1
        with conn:
            claimed = conn.execute("""
                UPDATE notifications SET status = 'sending', attempts = ?, last_try_at = ? WHERE id = ? AND status = ?
            """, (attempts, _stamp(now), row["id"], row["status"])).rowcount
        if not claimed:
            continue
        try:
            call(token, "sendMessage", {"chat_id": row["chat_id"], "text": row["text"]}, timeout=SEND_TIMEOUT)
        except ZaloUncertain as error:  # it may have gone out; never risk a second one
            _save(conn, row["id"], "failed", f"{error}; có thể tin đã đến")
        except ZaloError as error:
            _save(conn, row["id"], "failed" if attempts >= MAX_ATTEMPTS else "waiting", str(error))
        else:
            _save(conn, row["id"], "sent", None, sent_at=_stamp(now))


def _save(conn, row_id, status, error, sent_at=None):
    with conn:
        conn.execute("UPDATE notifications SET status = ?, last_error = ?, sent_at = ? WHERE id = ?",
                     (status, error, sent_at, row_id))
