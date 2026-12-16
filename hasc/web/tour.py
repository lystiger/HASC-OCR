"""The basic tour (v2.1.1 R3): a short walk through the office pages, shown once per account and replayed from Trợ giúp.

`TOUR_STEPS` is the one place with the steps and their words. The page hands them to static/js/tour.js as JSON; the
script finds each target, skips the ones that are missing or hidden, and calls `POST /office/tour/seen` when the walk
ends (Xong, Bỏ qua or Esc). `users.tour_seen_at` (migration 017) is empty until then.
"""
import hashlib
import sqlite3
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, Request, Response

from hasc.web.auth import get_db, get_session_id_from_request
from hasc.web.roles import ROLE_GROUPS, require_role

router = APIRouter()

TOUR_ROLES = frozenset(ROLE_GROUPS["office"])

# page: the path the step lives on ("*" = any page). target: a CSS selector for the thing to point at.
TOUR_STEPS: tuple[dict, ...] = (
    {"page": "/office", "target": '.office-nav a[href="/office"]', "title": "Hồ sơ", "line": "Biểu mẫu đã gửi về."},
    {"page": "/office", "target": ".sheet-table tbody tr:first-child .c-action a", "title": "Mở biểu mẫu", "line": "Xem ảnh và số AI đọc."},
    {"page": "/office", "target": ".office-tile--warning", "title": "Cần kiểm tra", "line": "Việc cần làm trước. Ngày / ca đã đúng thì bấm Đã đúng."},
    {"page": "/office", "target": ".office-book", "title": "In báo cáo", "line": "Chọn Đã kiểm tra hoặc Tất cả."},
    {"page": "/operator", "target": ".photo-pick", "title": "Tải ảnh lên", "line": "Khi không gửi qua Zalo."},
    {"page": "/office/plans", "target": ".plan-upload .cds-uploader", "title": "Kế hoạch", "line": "Tải tệp KHSX mới nhất."},
    {"page": "/office/forms", "target": ".form-card", "title": "Biểu mẫu in", "line": "Chọn mẫu, bấm In."},
    {"page": "*", "target": "#tour-help", "title": "Trợ giúp", "line": "Xem lại hướng dẫn ở đây."},
)


def login_token(request: Request | None) -> str:
    """A label for this login (a hash of the session cookie, never the cookie). The script saves the tour position under it,
    so a position saved in one login is never picked up by the next one."""
    session_id = get_session_id_from_request(request) if isinstance(request, Request) else None
    return hashlib.sha256(session_id.encode()).hexdigest()[:16] if session_id else ""


def tour_config(user: dict | None, request: Request | None = None) -> dict | None:
    """What the page needs to run the tour for this user; None for roles that get no tour (the operator)."""
    if not user or user.get("role") not in TOUR_ROLES:
        return None
    return {"steps": TOUR_STEPS, "auto": not user.get("tour_seen_at"), "user_id": user["id"],
            "login": login_token(request), "seen_url": "/office/tour/seen"}


@router.post("/office/tour/seen", status_code=204)
def tour_seen(user: dict = Depends(require_role("review_sheet")), conn: sqlite3.Connection = Depends(get_db)):
    """Finishing, skipping and Esc all land here. The first time is kept; a replay changes nothing."""
    with conn:
        conn.execute("UPDATE users SET tour_seen_at = COALESCE(tour_seen_at, ?) WHERE id = ?",
                     (datetime.now(timezone.utc).isoformat(), user["id"]))
    return Response(status_code=204)
