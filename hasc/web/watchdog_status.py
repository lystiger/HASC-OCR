"""The admins' watchdog card on /ai (traces-watchdog-spec R12): read only, from the watchdog's tables."""
from datetime import datetime, timedelta, timezone
import sqlite3

STALE = timedelta(minutes=30)
CHECKS = {"services": "Dịch vụ", "website": "Trang web", "disk": "Ổ đĩa", "gate": "Cổng Zalo", "bot": "Bot Zalo",
          "backup": "Sao lưu", "budget": "Ngân sách AI", "reads": "Đọc ảnh"}
STATUSES = {"queued": "Chờ gửi", "sending": "Đang gửi", "waiting": "Chờ thử lại", "sent": "Đã gửi",
            "failed": "Gửi lỗi", "expired": "Hết hạn",
            "skipped": "Bỏ qua (giờ đêm)"}


def watchdog_overview(conn: sqlite3.Connection, now: datetime | None = None) -> dict:
    now = now or datetime.now(timezone.utc)
    last = conn.execute("SELECT at FROM watchdog_runs ORDER BY id DESC LIMIT 1").fetchone()
    stored = {r["name"]: dict(r) for r in conn.execute("SELECT * FROM health_checks")}
    notes = conn.execute("SELECT * FROM notifications ORDER BY id DESC LIMIT 10").fetchall()
    return {
        "last_run": last["at"] if last else None,
        "stale": bool(last) and now - datetime.fromisoformat(last["at"]) > STALE,
        "checks": [{**stored[name], "label": label} for name, label in CHECKS.items() if name in stored],
        "notifications": [{**dict(n), "status_label": STATUSES[n["status"]]} for n in notes],
    }
