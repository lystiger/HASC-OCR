"""The admins' backup line on /ai (backup spec R6).

`python -m hasc.backup run` writes logs\\backup-status.json; the website only reads it. Backup is
switched on when config\\backup.env exists (only its existence is read, never its content; HASC_BACKUP_ENV)
or a run has written the status. Switched on with no status for over 36 h since setup is a failure: a first
run that never started must not look like "off". An unreadable status file is a failure too.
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


def read_backup_status(path: str | None = None, now: datetime | None = None, env_path: str | None = None) -> dict:
    """{"state": "off" | "wait" | "ok" | "bad", "ok_at", "photos", "size"}; ok_at is the last good backup, if any."""
    path = path if path is not None else os.environ.get("HASC_BACKUP_STATUS")
    env_path = env_path if env_path is not None else os.environ.get("HASC_BACKUP_ENV")
    now = now or datetime.now(timezone.utc)
    has_status = bool(path) and os.path.exists(path)
    if env_path and not os.path.exists(env_path):
        return {"state": "off"}  # backup was switched off: a leftover status file means nothing
    if not has_status:
        if not env_path:
            return {"state": "off"}
        try:
            setup_at = datetime.fromtimestamp(os.path.getmtime(env_path), timezone.utc)
        except OSError:  # switched off between the check above and now
            return {"state": "off"}
        return {"state": "bad" if now - setup_at > OVERDUE else "wait", "ok_at": None}
    try:
        with open(path, encoding="utf-8-sig") as f:
            data = json.load(f)
        if not isinstance(data, dict):
            raise ValueError
    except Exception:
        return {"state": "bad", "ok_at": None}
    ok_at = _time(data.get("ok_at"))
    fresh = ok_at is not None and now - ok_at <= OVERDUE
    if not data.get("ok") or not fresh:
        return {"state": "bad", "ok_at": ok_at}
    # files counts the database snapshot too; the line counts photos
    return {"state": "ok", "ok_at": ok_at, "photos": max(int(data.get("files") or 1) - 1, 0),
            "size": size_text(data.get("repo_bytes"))}
