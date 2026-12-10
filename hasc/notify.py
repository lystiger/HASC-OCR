"""Shared Zalo sender (traces-watchdog-spec R9): messages are queued in `notifications`, then sent oldest first.

A row is marked `sending` before the call, so a crash leaves it `failed`, never sent twice. Only a failure known not
to have delivered (ZaloError) waits RETRY and tries again, up to MAX_ATTEMPTS. A row past `expires_at` is never sent.
Times of day are checked at send time too, from the key: a reminder (`<check>:remind:...`) is never sent at night, and
the morning message (`morning:<date>`) only inside that date's morning window. All times are Vietnam time.

Two senders share the table and never touch each other's rows (bot-replies spec R9): the receiver sends the bot's
replies (`reply:*` keys), the watchdog everything else. `send_due` takes the key `scope` that selects and recovers rows,
the retry gap, the attempt limit, and an optional `judge` that holds or ends a row at send time.
"""
from datetime import datetime, time as clock_time, timedelta, timezone
import time

from hasc.intake import VN
from hasc.zalo.receiver import ZaloError, ZaloUncertain, call

MAX_ATTEMPTS = 3
RETRY = timedelta(minutes=10)
REPLIES = "key GLOB 'reply:*'"
OTHERS = "key NOT GLOB 'reply:*'"
HOLD = "hold"  # a judge's answer: leave the row as it is for a later drain
LIFETIME = timedelta(hours=24)
SEND_TIMEOUT = 15  # seconds one send may wait
RUN_SECONDS = 120  # no send starts after this much of one send_due call
QUIET_FROM, QUIET_UNTIL = clock_time(22, 0), clock_time(6, 0)
MORNING_FROM, MORNING_UNTIL = clock_time(7, 30), clock_time(12, 0)


def _stamp(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).isoformat()


def quiet(moment: datetime) -> bool:
    local = moment.astimezone(VN).time()
    return local >= QUIET_FROM or local < QUIET_UNTIL


def _drop(row, now: datetime) -> str | None:
    """The status that ends a row which must not be sent at `now`, or None."""
    if now >= datetime.fromisoformat(row["expires_at"]):
        return "expired"
    if row["key"].startswith("morning:"):
        local = now.astimezone(VN)
        inside = row["key"] == f"morning:{local.date().isoformat()}" and MORNING_FROM <= local.time() < MORNING_UNTIL
        return None if inside else "expired"
    return "skipped" if ":remind:" in row["key"] and quiet(now) else None


def queue(conn, chat_id, key, text, now: datetime, expires_at: datetime | None = None) -> None:
    """Store one message; a key already stored is left alone. The caller commits."""
    conn.execute("""
        INSERT INTO notifications (key, chat_id, text, status, created_at, expires_at)
        VALUES (?, ?, ?, 'queued', ?, ?) ON CONFLICT (key) DO NOTHING
    """, (key, chat_id, text, _stamp(now), _stamp(expires_at or now + LIFETIME)))


def send_due(conn, token, call=call, clock=lambda: datetime.now(timezone.utc), monotonic=time.monotonic, *,
             scope=OTHERS, retry=RETRY, max_attempts=MAX_ATTEMPTS, recover_after=timedelta(0), judge=None) -> None:
    """Send the queued rows of `scope`, oldest first.

    A `sending` row of this scope older than `recover_after` is marked failed first: an earlier run stopped mid-send and
    the message may have arrived. `judge(row, now)` runs before the claim and again right before the call: None sends,
    HOLD leaves the row for a later drain, any other text is the status that ends it (e.g. 'skipped')."""
    now = clock()
    with conn:
        for row in conn.execute(f"SELECT id, last_try_at FROM notifications WHERE status = 'sending' AND {scope}"):
            tried = datetime.fromisoformat(row["last_try_at"]) if row["last_try_at"] else None
            if tried is None or now - tried >= recover_after:
                conn.execute("UPDATE notifications SET status = 'failed', last_error = 'dừng giữa lúc gửi' "
                             "WHERE id = ? AND status = 'sending'", (row["id"],))
    started = monotonic()
    rows = conn.execute(f"SELECT * FROM notifications WHERE status IN ('queued', 'waiting') AND {scope} "
                        "ORDER BY id").fetchall()
    for row in rows:
        now = clock()
        if status := _verdict(row, now, judge):
            if status != HOLD:
                _end_unsent(conn, row, status)
            continue
        if row["status"] == "waiting" and now - datetime.fromisoformat(row["last_try_at"]) < retry:
            continue
        if monotonic() - started >= RUN_SECONDS:
            continue  # the next run sends it
        attempts = row["attempts"] + 1
        with conn:  # `attempts` too: another drain may have tried this row and put it back since it was listed
            claimed = conn.execute("""
                UPDATE notifications SET status = 'sending', attempts = ?, last_try_at = ?
                WHERE id = ? AND status IN ('queued', 'waiting') AND attempts = ?
            """, (attempts, _stamp(now), row["id"], row["attempts"])).rowcount
        if not claimed:
            continue
        now = clock()  # the claim may have waited for a lock: check both limits again right before the call
        status = _verdict(row, now, judge)
        if status or monotonic() - started >= RUN_SECONDS:
            with conn:  # nothing left this PC: undo the claim
                conn.execute("UPDATE notifications SET status = ?, attempts = ?, last_try_at = ? WHERE id = ?",
                             (status if status and status != HOLD else row["status"], row["attempts"],
                              row["last_try_at"], row["id"]))
            continue
        try:
            call(token, "sendMessage", {"chat_id": row["chat_id"], "text": row["text"]}, timeout=SEND_TIMEOUT)
        except ZaloUncertain as error:  # it may have gone out; never risk a second one
            _save(conn, row["id"], "failed", f"{error}; có thể tin đã đến")
        except ZaloError as error:
            _save(conn, row["id"], "failed" if attempts >= max_attempts else "waiting", str(error))
        else:
            _save(conn, row["id"], "sent", None, sent_at=_stamp(now))


def _verdict(row, now, judge):
    return _drop(row, now) or (judge(row, now) if judge else None)


def _end_unsent(conn, row, status):
    with conn:  # only a row still waiting for its turn: another drain may have taken it
        conn.execute("UPDATE notifications SET status = ? WHERE id = ? AND status IN ('queued', 'waiting')",
                     (status, row["id"]))


def _save(conn, row_id, status, error, sent_at=None):
    with conn:
        conn.execute("UPDATE notifications SET status = ?, last_error = ?, sent_at = ? WHERE id = ?",
                     (status, error, sent_at, row_id))
