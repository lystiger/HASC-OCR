"""The month's recorded AI spend against the budget, for the /ai page and the watchdog."""
from datetime import date, datetime, timedelta, timezone
import sqlite3

VN = timezone(timedelta(hours=7))
DEFAULT_RATE = 26000  # VND per USD until an admin sets one
ALERT_AT = 0.8


def get_settings(conn: sqlite3.Connection) -> dict:
    rows = {r["key"]: r["value"] for r in conn.execute("SELECT key, value FROM app_settings")}
    return {"budget_vnd": int(rows.get("ai_budget_vnd", 0)), "rate": int(rows.get("usd_vnd_rate", DEFAULT_RATE))}


def month_window(today: date) -> tuple[str, str]:
    """The Vietnam calendar month holding `today`, as UTC ISO bounds [start, end)."""
    start = datetime(today.year, today.month, 1, tzinfo=VN)
    end = datetime(today.year + (today.month == 12), today.month % 12 + 1, 1, tzinfo=VN)
    return start.astimezone(timezone.utc).isoformat(), end.astimezone(timezone.utc).isoformat()


def month_cost_usd(conn: sqlite3.Connection, today: date) -> float:
    start, end = month_window(today)
    row = conn.execute("""
        SELECT COALESCE(SUM(cost_usd), 0) AS usd FROM read_jobs
        WHERE COALESCE(finished_at, started_at) >= ? AND COALESCE(finished_at, started_at) < ?
    """, (start, end)).fetchone()
    return float(row["usd"]) + gate_month(conn, start, end)["cost_usd"]


def gate_month(conn: sqlite3.Connection, start: str, end: str) -> dict:
    """What the Zalo gate's dispatches cost in [start, end): every dispatch is a paid call, failed ones included."""
    row = conn.execute("""
        SELECT COALESCE(SUM(cost_usd), 0) AS cost_usd,
               COALESCE(SUM(prompt_tokens), 0) + COALESCE(SUM(completion_tokens), 0) AS tokens
        FROM gate_calls WHERE at >= ? AND at < ?
    """, (start, end)).fetchone()
    return {"cost_usd": float(row["cost_usd"]), "tokens": int(row["tokens"])}


def budget_status(conn: sqlite3.Connection, today: date) -> dict:
    settings = get_settings(conn)
    spent_vnd = round(month_cost_usd(conn, today) * settings["rate"])
    budget = settings["budget_vnd"]
    share = spent_vnd / budget if budget else 0.0
    level = "over" if budget and share >= 1 else "near" if budget and share >= ALERT_AT else None
    return {"spent_vnd": spent_vnd, "budget_vnd": budget, "share": share, "level": level, "rate": settings["rate"]}
