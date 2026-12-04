"""The admins' backup line on /ai (backup spec R6).

`python -m hasc.backup run` writes logs\\backup-status.json; the website only reads it. No file means
backup is not switched on. An unreadable file is shown as a failure, never as silence.
"""
import json
import os
from datetime import datetime, timedelta, timezone

OVERDUE = timedelta(hours=36)


def _time(value) -> datetime | None:
    try:
        moment = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)


def size_text(n) -> str:
    if n is None:
        return "—"
    for unit, step in (("GB", 1 << 30), ("MB", 1 << 20)):
        if n >= step:
            return f"{n / step:.1f} {unit}".replace(".", ",")
    return f"{max(round(n / 1024), 0)} KB"


def read_backup_status(path: str | None = None, now: datetime | None = None) -> dict:
    """{"state": "off" | "ok" | "bad", "ok_at", "photos", "size"}; ok_at is the last good backup, if any."""
    path = path if path is not None else os.environ.get("HASC_BACKUP_STATUS")
    if not path or not os.path.exists(path):
        return {"state": "off"}
    try:
        with open(path, encoding="utf-8-sig") as f:
            data = json.load(f)
        if not isinstance(data, dict):
            raise ValueError
    except Exception:
        return {"state": "bad", "ok_at": None}
    now = now or datetime.now(timezone.utc)
    ok_at = _time(data.get("ok_at"))
    fresh = ok_at is not None and now - ok_at <= OVERDUE
    if not data.get("ok") or not fresh:
        return {"state": "bad", "ok_at": ok_at}
    # files counts the database snapshot too; the line counts photos
    return {"state": "ok", "ok_at": ok_at, "photos": max(int(data.get("files") or 1) - 1, 0),
            "size": size_text(data.get("repo_bytes"))}
