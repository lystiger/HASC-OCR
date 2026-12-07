"""AI traces (traces-watchdog-spec R1-R3, R5): one ai_calls row per paid attempt, written around the transport.

A caller sets the kind and links with `links(...)`; `TracedTransport` writes the row before the request leaves and
completes it when it returns. A caller whose parser rejects an HTTP 200 calls `reject(...)`. A trace write that
fails is logged and never reaches the caller. No import of hasc.db, hasc.web or hasc.reader: the connection is given.
"""
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timedelta, timezone
import hashlib
import json
import logging
import sqlite3
import time

log = logging.getLogger(__name__)
RETENTION_DAYS = 90
BATCH = 500
BUDGET_SECONDS = 10
BUSY_MS = 1000  # retention's own lock wait, so a held lock cannot push a pass far past its budget
ENVELOPE_KEYS = ("id", "model", "choices", "usage", "error")  # all that is kept of a reply with no message text
CHOICE_KEYS = ("finish_reason", "index")  # and of each choice, with only role and refusal of its message
MESSAGE_KEYS = ("role", "refusal")
_current: ContextVar[dict | None] = ContextVar("hasc_trace_links", default=None)


@contextmanager
def links(**fields):
    """Kind and links (kind, photo_id, read_job_id, gate_call_id) for the calls made inside; the attempt count restarts."""
    parent = _current.get() or {}
    token = _current.set({**{k: v for k, v in parent.items() if k not in ("attempt", "last")}, **fields,
                          "attempt": 0, "last": None})
    try:
        yield
    finally:
        _current.reset(token)


def current(name, default=None):
    return (_current.get() or {}).get(name, default)


def reject(error):
    """The caller's parser refused the last reply: that attempt is `invalid_reply`, whatever the HTTP status."""
    last = (_current.get() or {}).get("last")
    if last:
        last[0]._complete(last[1], outcome="invalid_reply", error=str(error))


def _number(value):
    return value if isinstance(value, int | float) and not isinstance(value, bool) else None


def _prompt_text(body):
    parts = []
    for message in body.get("messages") or []:
        content = message.get("content")
        parts += [content] if isinstance(content, str) else [p.get("text", "") for p in content or [] if p.get("type") == "text"]
    return "\n".join(parts)


def _choice(choice):
    if not isinstance(choice, dict):
        return None
    kept = {k: choice[k] for k in CHOICE_KEYS if k in choice}
    if isinstance(choice.get("message"), dict):
        kept["message"] = {k: choice["message"][k] for k in MESSAGE_KEYS if k in choice["message"]}
    return kept


def _raw_reply(reply):
    try:
        text = reply["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError):
        text = None
    if isinstance(text, str):
        return text
    if isinstance(reply, dict):
        kept = {k: reply[k] for k in ENVELOPE_KEYS if k in reply}
        if isinstance(kept.get("choices"), list):
            kept["choices"] = [_choice(c) for c in kept["choices"]]
        return json.dumps(kept, ensure_ascii=False, default=str)
    return None


class TracedTransport:
    """Wraps a transport `post(body) -> reply`. `connect()` gives the connection the rows are written on."""

    def __init__(self, transport, connect, now=lambda: datetime.now(timezone.utc), clock=time.monotonic):
        self.transport, self.connect, self.now, self.clock = transport, connect, now, clock
        self._conn = None

    def __call__(self, body):
        holder = _current.get()
        if holder is None:
            holder = {"attempt": 0}
        holder["attempt"] += 1
        row = self._begin(body, holder)
        started = self.clock()
        try:
            reply = self.transport(body)
        except Exception as error:  # SystemExit and friends pass untouched: the row stays 'interrupted'
            self._complete(row, started=started, error=str(error),
                           outcome="timeout" if getattr(error, "timeout", False) else "transport_error")
            raise
        self._complete(row, started=started, reply=reply, outcome="ok")
        if row is not None:
            holder["last"] = (self, row)
        return reply

    def _guard(self, action, what):
        try:
            return action(self._conn or self._open())
        except Exception as error:
            self._conn = None
            log.warning("AI trace %s not written: %s: %s", what, type(error).__name__, error)
            return None

    def _open(self):
        self._conn = self.connect()
        return self._conn

    def _begin(self, body, holder):
        def insert(conn):
            with conn:
                return conn.execute("""
                    INSERT INTO ai_calls (at, kind, model, prompt_hash, photo_id, read_job_id, gate_call_id, attempt, outcome)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'interrupted')
                """, (self.now().astimezone(timezone.utc).isoformat(timespec="microseconds"),
                      holder.get("kind") or "unknown", body.get("model"),
                      hashlib.sha256(_prompt_text(body).encode()).hexdigest()[:12], holder.get("photo_id"),
                      holder.get("read_job_id"), holder.get("gate_call_id"), holder["attempt"])).lastrowid
        return self._guard(insert, "start")

    def _complete(self, row, outcome, started=None, reply=None, error=None):
        if row is None:
            return
        usage = (reply.get("usage") if isinstance(reply, dict) else None) or {}
        if not isinstance(usage, dict):
            usage = {}
        fields = {"outcome": outcome, "error": error[:300] if error else None}
        if started is not None:
            fields["latency_ms"] = round((self.clock() - started) * 1000)
            fields.update(prompt_tokens=_number(usage.get("prompt_tokens")),
                          completion_tokens=_number(usage.get("completion_tokens")),
                          cost_usd=_number(usage.get("cost")))
            if reply is not None:
                fields["raw_reply"] = _raw_reply(reply)
        if started is None:  # a later verdict on a finished row keeps its tokens, cost and reply
            fields = {k: v for k, v in fields.items() if k in ("outcome", "error")}

        def update(conn):
            with conn:
                conn.execute(f"UPDATE ai_calls SET {', '.join(f'{k} = ?' for k in fields)} WHERE id = ?",
                             (*fields.values(), row))
        self._guard(update, "result")


def blank_old_replies(conn, now, budget=BUDGET_SECONDS, batch=BATCH, clock=time.monotonic, busy_ms=BUSY_MS):
    """Set raw_reply to NULL on rows strictly older than 90 days, `batch` rows per short transaction, for at most
    `budget` seconds. True when no eligible row is left, False when it stopped early (time or a lock still held
    when the budget ran out): the next run goes on. It never raises on a busy database."""
    cutoff = (now.astimezone(timezone.utc) - timedelta(days=RETENTION_DAYS)).isoformat(timespec="microseconds")
    started = clock()
    normal = conn.execute("PRAGMA busy_timeout").fetchone()[0]
    conn.execute(f"PRAGMA busy_timeout = {int(busy_ms)}")
    try:
        while True:
            try:
                with conn:
                    blanked = conn.execute("""
                        UPDATE ai_calls SET raw_reply = NULL WHERE id IN (
                            SELECT id FROM ai_calls WHERE at < ? AND raw_reply IS NOT NULL LIMIT ?)
                    """, (cutoff, batch)).rowcount
            except sqlite3.OperationalError as error:
                if "locked" not in str(error) and "busy" not in str(error):
                    log.warning("AI trace retention stopped: %s", error)
                    return False
                if clock() - started >= budget:
                    log.warning("AI trace retention stopped, the database stayed locked: %s", error)
                    return False
                continue
            if blanked < batch:
                return True
            if clock() - started >= budget:
                return False
    finally:
        conn.execute(f"PRAGMA busy_timeout = {normal}")
