"""Zalo Bot section of the AI page: receiver health, the inbox, and pilot usage kept apart from staging.

The receiver (python -m hasc.zalo) writes zalo_receiver and zalo_inbox; this page only reads them.
A quiet day is not a failure: health comes from the receiver's own heartbeat, and a quiet day
shows zero photos. Workers send photos to the bot in a private chat; the staging card shows whether
a test photo made it end to end. The bot's only message is the daily summary to the office group (P151):
outgoing counts the summaries sent this month, and the card shows the latest one or its error.
Signed photo URLs and the token never reach a page.
"""
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
import sqlite3
from urllib.parse import quote

from fastapi import APIRouter, Depends, File, Form, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse, Response

from hasc.db import create_event
from hasc.web import security
from hasc.web.ai_stats import LOCAL_DAY, month_window
from hasc.web.auth import get_db
from hasc.web.errors import AppError
from hasc.web.roles import require_role
from hasc.zalo.join import (
    MAX_QR_BYTES,
    get_join_code,
    get_qr_image_png,
    has_qr_image,
    list_senders,
    restore_sender,
    revoke_sender,
    save_qr_image,
    set_join_code,
)

router = APIRouter()

STALE_SECONDS = 120  # a healthy receiver beats at least every ~40 s (30 s long poll + timeout margin)
RECENT = 20
DOWNLOADED = "'delivered', 'filed', 'not_form', 'other_sheet', 'staging_checked'"  # saved and not rejected, whatever the gate did since
COUNTS = f"""
    COUNT(*) AS photo_events, COALESCE(SUM(redeliveries), 0) AS redeliveries,
    COALESCE(SUM(status IN ({DOWNLOADED})), 0) AS delivered, COALESCE(SUM(status = 'duplicate'), 0) AS duplicate,
    COALESCE(SUM(status = 'rejected'), 0) AS rejected, COALESCE(SUM(status = 'failed'), 0) AS failed,
    COALESCE(SUM(status = 'received'), 0) AS waiting
"""


def receiver_health(conn: sqlite3.Connection, now: datetime) -> dict:
    """never | stale | error | ok, with the receiver row. Says nothing about photos Zalo never sent."""
    row = conn.execute("SELECT * FROM zalo_receiver WHERE id = 1").fetchone()
    if not row or not row["heartbeat_at"]:
        return {"state": "never", "row": None}
    beat = datetime.fromisoformat(row["heartbeat_at"])
    if (now - beat).total_seconds() > STALE_SECONDS:
        state = "stale"
    elif row["last_error_at"] and (not row["last_ok_at"] or row["last_error_at"] > row["last_ok_at"]):
        state = "error"
    else:
        state = "ok"
    return {"state": state, "row": dict(row)}


def _counts(row) -> dict:
    counts = {k: int(row[k] or 0) for k in row.keys() if k not in ("day", "staging")}
    counts["events"] = counts["photo_events"] + counts["redeliveries"]  # every image event Zalo delivered
    return counts


def usage(conn: sqlite3.Connection, today: date) -> dict:
    """Month-to-date and per-day counts for this Vietnam month; pilot excludes the staging group."""
    start, end = month_window(today)
    day = LOCAL_DAY.format(col="received_at")
    rows = conn.execute(f"""
        SELECT {day} AS day, staging, {COUNTS} FROM zalo_inbox
        WHERE received_at >= ? AND received_at < ? GROUP BY day, staging
    """, (start, end)).fetchall()
    per_day = {(r["day"], r["staging"]): _counts(r) for r in rows}
    empty = dict.fromkeys(("events", "photo_events", "redeliveries", "delivered", "duplicate", "rejected",
                           "failed", "waiting"), 0)
    days = []
    for n in range(today.day, 0, -1):  # newest first; a day with no photo shows zeros, not a gap
        d = today.replace(day=n)
        days.append({"day": d, "pilot": per_day.get((d.isoformat(), 0), empty),
                     "staging": per_day.get((d.isoformat(), 1), empty)})
    month = {}
    for kind, flag in (("pilot", 0), ("staging", 1)):
        total = conn.execute(f"SELECT {COUNTS} FROM zalo_inbox WHERE staging = ? AND received_at >= ? AND received_at < ?",
                             (flag, start, end)).fetchone()
        month[kind] = _counts(total)
    return {"month": month, "days": days}


OUTCOME_LABELS = {"new": "sẽ thành biểu mẫu mới", "resend": "sẽ là bản gửi lại", "back": "sẽ là mặt sau",
                  "not_form": "không phải biểu mẫu", "other_sheet": "báo cáo ngày/hạt, chỉ lưu", "rejected": "không xử lý được ảnh"}


def _recent(row) -> dict:
    item = dict(row)
    outcome = item.pop("outcome")
    item["outcome_label"] = OUTCOME_LABELS.get(outcome, "")
    if item["status"] == "staging_checked" and item["reason"]:
        flagged = "cần kiểm tra ngày/ca: " if outcome in ("new", "back") else ""
        item["outcome_label"] += f" ({flagged}{item['reason']})"
    return item


def zalo_overview(conn: sqlite3.Connection, now: datetime) -> dict:
    today = now.astimezone(timezone(timedelta(hours=7))).date()
    test = conn.execute("""
        SELECT COUNT(*) AS saved, MAX(delivered_at) AS last_at
        FROM zalo_inbox WHERE staging = 1 AND status IN ('delivered', 'staging_checked', 'duplicate')
    """).fetchone()
    last = conn.execute("SELECT MAX(received_at) AS at FROM zalo_inbox").fetchone()["at"]
    recent = conn.execute(f"""
        SELECT id, chat_type, sender_id, chat_id, sender_name, staging, command, received_at, status, attempts, last_error,
               reason, outcome, path IS NOT NULL AS has_photo
        FROM zalo_inbox ORDER BY id DESC LIMIT {RECENT}
    """).fetchall()
    return {
        "health": receiver_health(conn, now), "last_photo_at": last,
        "staging_test": {"saved": test["saved"], "last_at": test["last_at"]},
        "usage": usage(conn, today), "recent": [_recent(r) for r in recent],
        "outgoing": conn.execute("SELECT COUNT(*) FROM zalo_summary WHERE status = 'sent' AND sent_at >= ? AND sent_at < ?",
                                 month_window(today)).fetchone()[0],
        "summary": dict(latest) if (latest := conn.execute(
            "SELECT * FROM zalo_summary ORDER BY production_date DESC LIMIT 1").fetchone()) else None,
    }


def zalo_admin_context(conn: sqlite3.Connection) -> dict:
    """Admin-only view of the active factory join code and approved Zalo senders (never shown to non-admins)."""
    return {
        "join_code": get_join_code(conn),
        "has_qr_image": has_qr_image(conn),
        "senders": list_senders(conn),
    }


def _ai_redirect(**params) -> RedirectResponse:
    query = "&".join(f"{k}={quote(str(v))}" for k, v in params.items())
    return RedirectResponse(url=f"/ai?{query}#zalo-senders", status_code=303)


@router.get("/ai/zalo/qr-poster", response_class=HTMLResponse)
def zalo_qr_poster(
    request: Request,
    user: dict = Depends(require_role("manage_zalo")),
    conn: sqlite3.Connection = Depends(get_db),
):
    return request.app.state.templates.TemplateResponse(
        request=request,
        name="zalo_qr_poster.html",
        context={
            "user": user,
            "join_code": get_join_code(conn),
            "has_qr_image": has_qr_image(conn),
        },
    )


@router.get("/ai/zalo/qr-image")
def zalo_qr_image_get(
    user: dict = Depends(require_role("manage_zalo")),
    conn: sqlite3.Connection = Depends(get_db),
):
    png = get_qr_image_png(conn)
    if png is None:
        raise AppError("not_found", "Chưa tải lên ảnh mã QR của bot", 404)
    return Response(content=png, media_type="image/png", headers={"Cache-Control": "no-store"})


@router.post("/ai/zalo/qr-image")
def zalo_qr_image_upload(
    qr_image: UploadFile = File(...),
    user: dict = Depends(require_role("manage_zalo")),
    conn: sqlite3.Connection = Depends(get_db),
):
    raw = qr_image.file.read(MAX_QR_BYTES + 1)
    try:
        save_qr_image(conn, raw, user["id"], security.now().isoformat())
    except ValueError as err:
        return _ai_redirect(zalo_error=str(err))
    return _ai_redirect(zalo_done="Đã lưu ảnh mã QR của bot.")


@router.post("/ai/zalo/join-code")
def zalo_join_code_update(
    join_code: str = Form(""),
    action: str = Form("save"),
    user: dict = Depends(require_role("manage_zalo")),
    conn: sqlite3.Connection = Depends(get_db),
):
    raw = "" if action == "clear" else join_code
    try:
        saved = set_join_code(conn, raw, user["id"], security.now().isoformat())
    except ValueError as err:
        return _ai_redirect(zalo_error=str(err))
    if not saved:
        return _ai_redirect(zalo_done="Đã tắt mã tham gia. Người đã kích hoạt vẫn gửi ảnh bình thường.")
    return _ai_redirect(zalo_done="Đã lưu mã tham gia Zalo mới.")


@router.post("/ai/zalo/senders/{sender_row_id}/revoke")
def zalo_sender_revoke(
    sender_row_id: int,
    user: dict = Depends(require_role("manage_zalo")),
    conn: sqlite3.Connection = Depends(get_db),
):
    if not revoke_sender(conn, sender_row_id, user["id"], security.now().isoformat()):
        raise AppError("not_found", "Không tìm thấy người gửi", 404)
    return _ai_redirect(zalo_done="Đã gỡ quyền gửi ảnh.")


@router.post("/ai/zalo/senders/{sender_row_id}/restore")
def zalo_sender_restore(
    sender_row_id: int,
    user: dict = Depends(require_role("manage_zalo")),
    conn: sqlite3.Connection = Depends(get_db),
):
    if not restore_sender(conn, sender_row_id, user["id"], security.now().isoformat()):
        raise AppError("not_found", "Không tìm thấy người gửi", 404)
    return _ai_redirect(zalo_done="Đã khôi phục quyền gửi ảnh.")


@router.get("/ai/zalo/{item_id}/photo")
def zalo_photo(item_id: int, user: dict = Depends(require_role("view_ai")),
               conn: sqlite3.Connection = Depends(get_db)):
    item = conn.execute("SELECT path FROM zalo_inbox WHERE id = ?", (item_id,)).fetchone()
    if not item or not item["path"] or not Path(item["path"]).is_file():
        raise AppError("not_found", "Không tìm thấy ảnh", 404)
    return FileResponse(item["path"])


@router.post("/ai/zalo/{item_id}/retry")
def zalo_retry(item_id: int, user: dict = Depends(require_role("manage_zalo")),
               conn: sqlite3.Connection = Depends(get_db)):
    """Put a failed download back in the queue; the receiver tries it again on its next poll."""
    with conn:
        done = conn.execute("""
            UPDATE zalo_inbox SET status = 'received', attempts = 0, last_error = NULL
            WHERE id = ? AND status = 'failed'
        """, (item_id,)).rowcount
    if not done:
        raise AppError("not_failed", "Ảnh này không ở trạng thái lỗi", 409)
    create_event(conn, user["id"], "zalo_retry", detail=f"zalo_inbox {item_id}", at=security.now().isoformat())
    return RedirectResponse(url="/ai", status_code=303)
