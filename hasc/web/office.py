from datetime import date, datetime, timedelta, timezone
import hashlib
import io
import json
from pathlib import Path
import sqlite3
from typing import Any, Optional
from urllib.parse import quote, urlencode

from fastapi import APIRouter, Depends, Form, Query, Request, Response
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse
from pydantic import BaseModel

from hasc.db import (
    create_event,
    get_default_photos_dir,
    get_photo_by_id,
    get_photos_for_sheet,
    get_sheet_by_id,
    get_sheet_data,
    get_user_by_id,
    update_photo_small_copy_path,
    update_sheet_status,
)
from hasc.excel import build_page_workbook, page_filename
from hasc.excel.book import unconfirmed_sql
from hasc.web.book import FIRST_YEAR
from hasc.images import display_copy
from hasc.intake import CONFIRMED_EVENT, MOVED_EVENT, UNSURE_UNMOVED, ZALO_FORM, machine_label, needs_check
from hasc.plans import MACHINE, WRITTEN_MACHINE
from hasc.weight_check import fold
from hasc.web.auth import get_active_user, get_db
from hasc.web.errors import AppError
from hasc.web.review import review_history, review_table
from hasc.web.roles import ROLE_PERMISSIONS, require_role


router = APIRouter()

STATUS_LABELS_VI = {
    "received": "Đã nhận",
    "reading": "Đang đọc",
    "needs_review": "Cần kiểm tra",
    "in_review": "Đang kiểm tra",
    "reviewed": "Đã kiểm tra",
    "failed": "Lỗi",
}

DEFAULT_STATUSES = ("needs_review", "in_review", "failed")


def parse_iso_datetime(dt_str: str | None) -> datetime | None:
    """Parse an ISO 8601 datetime string, ensuring timezone-aware UTC datetime."""
    if not dt_str:
        return None
    try:
        dt = datetime.fromisoformat(dt_str)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt
    except Exception:
        return None


def is_sheet_overdue(
    status: str, status_since: str | None, now_dt: datetime | None = None
) -> bool:
    """A sheet is overdue 24 hours after entering Needs review or In review,
    weekends included (spec section 4 / acceptance criterion 45).
    """
    if status not in ("needs_review", "in_review"):
        return False
    dt = parse_iso_datetime(status_since)
    if not dt:
        return False
    if now_dt is None:
        now_dt = datetime.now(timezone.utc)
    return (now_dt - dt).total_seconds() >= 24 * 3600


def format_time_waited(status_since: str | None, now_dt: datetime | None = None) -> str:
    """Format the waiting time into human-readable Vietnamese text."""
    if not status_since:
        return "-"
    dt = parse_iso_datetime(status_since)
    if not dt:
        return "-"
    if now_dt is None:
        now_dt = datetime.now(timezone.utc)
    seconds = max(0, int((now_dt - dt).total_seconds()))
    if seconds < 60:
        return "Vừa xong"
    minutes = seconds // 60
    if minutes < 60:
        return f"{minutes} phút"
    hours = minutes // 60
    rem_minutes = minutes % 60
    if hours < 24:
        if rem_minutes > 0:
            return f"{hours} giờ {rem_minutes} phút"
        return f"{hours} giờ"
    days = hours // 24
    rem_hours = hours % 24
    if rem_hours > 0:
        return f"{days} ngày {rem_hours} giờ"
    return f"{days} ngày"


ZALO_FILTER = "Zalo"  # the machine filter's choice for sheets whose machines are per row
MACHINES_SHOWN = 2  # a Zalo sheet's Máy cell names this many machines, then +N
SPACE_SQL = "' ' || CHAR(9) || CHAR(10) || CHAR(13) || CHAR(160)"  # the blanks WRITTEN_MACHINE (`[\s.-]+`) strips, as SQL sees them
TRIM_SQL = f"TRIM(c.value, {SPACE_SQL})"
ROW_MACHINE_SQL = ("UPPER(" + "REPLACE(" * 7 + TRIM_SQL + ", ' ', ''), CHAR(9), ''), CHAR(10), ''), CHAR(13), ''), CHAR(160), ''), "
                   "'.', ''), '-', '')) ")


def _machine_name(written: str) -> str:
    """A row's machine as the list shows it: T1 for ' t 1 ', any other name as written."""
    normal = WRITTEN_MACHINE.sub("", written).upper()
    return normal if MACHINE.fullmatch(normal) else written.strip()


def _row_machines(conn: sqlite3.Connection, sheet_ids: list[int]) -> dict[int, list[str]]:
    """{sheet id: distinct machine names of its rows, in row order}: one query for the whole list (R4.5)."""
    found: dict[int, dict[str, str]] = {}
    for sheet_id, value in conn.execute(f"""
        SELECT r.sheet_id, c.value FROM rows r JOIN cells c ON c.row_id = r.id AND c.field = 'machine'
        WHERE r.invalid = 0 AND c.value IS NOT NULL AND {TRIM_SQL} != '' AND r.sheet_id IN (SELECT value FROM json_each(?))
        ORDER BY r.sheet_id, r.position, r.id
    """, (json.dumps(sheet_ids),)):
        name = _machine_name(value)
        if not name:  # only blanks ("\t "): no machine written
            continue
        found.setdefault(sheet_id, {}).setdefault(fold(name).replace(" ", ""), name)
    return {sheet_id: list(names.values()) for sheet_id, names in found.items()}


def machines_cell(names: list[str]) -> str:
    """`T6 · Máy Chia`, at most MACHINES_SHOWN names then `+N`; `—` for none."""
    if not names:
        return "—"
    shown = " · ".join(names[:MACHINES_SHOWN])
    return f"{shown} +{len(names) - MACHINES_SHOWN}" if len(names) > MACHINES_SHOWN else shown


def _weight_summaries(conn: sqlite3.Connection, sheet_ids: list[int]) -> dict[int, dict]:
    """{sheet id: {"over": rows over the limit, "ok": rows ok, "pending": a recheck is queued}} from each row's newest
    check, in two queries for the whole list (R4.5)."""
    ids = json.dumps(sheet_ids)
    found = {sheet_id: {"over": 0, "ok": 0, "pending": False} for sheet_id in sheet_ids}
    for sheet_id, over, ok in conn.execute(f"""
        SELECT c.sheet_id, SUM(c.status = 'over_limit'), SUM(c.status = 'ok')
        FROM weight_checks c JOIN rows r ON r.id = c.row_id AND r.invalid = 0
        WHERE c.sheet_id IN (SELECT value FROM json_each(?)) AND c.id = (SELECT MAX(id) FROM weight_checks WHERE row_id = c.row_id)
        GROUP BY c.sheet_id
    """, (ids,)):
        found[sheet_id].update(over=over, ok=ok)
    for (sheet_id,) in conn.execute("SELECT sheet_id FROM weight_recheck WHERE sheet_id IN (SELECT value FROM json_each(?))", (ids,)):
        found[sheet_id]["pending"] = True
    return found


def weight_cell(summary: dict) -> dict:
    """R4.2 (amended): `Đang tính…` FIRST while a recheck is queued (it makes any older result stale), else `N lệch`
    (danger) when any row is over the limit, else `OK` when any row is ok, else `—`. Máy Chia rows are no_rule checks,
    so they count as none of these."""
    if summary["pending"]:
        return {"tone": "neutral", "label": "Đang tính…"}
    if summary["over"]:
        return {"tone": "danger", "label": f"{summary['over']} lệch"}
    if summary["ok"]:
        return {"tone": "success", "label": "OK"}
    return {"tone": "neutral", "label": "—"}


UNCONFIRMED_FILTER = "unconfirmed"  # the status filter's choice for every sheet not yet Reviewed


def get_office_sheets(
    conn: sqlite3.Connection,
    machine: str | None = None,
    production_date: str | None = None,
    shift: int | None = None,
    status: str | None = None,
    overdue_filter: bool | None = None,
    include_all_statuses: bool = False,
    now_dt: datetime | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
) -> list[dict]:
    """Query sheets for office screens.
    Default view shows Needs review, In review and Failed sheets, overdue first.
    Includes machine, date, shift, page, status, uploading shift leader and time waited.
    """
    if now_dt is None:
        now_dt = datetime.now(timezone.utc)

    query = """
        SELECT s.*,
               p.uploaded_by AS uploader_id,
               u.username AS uploader_username,
               p.uploaded_at AS first_uploaded_at,
               pu.username AS picked_up_by_username,
               EXISTS (SELECT 1 FROM events e WHERE e.sheet_id = s.id AND e.action = 'zalo_resend') AS resent,
               """ + needs_check("s.id") + """ AS needs_check
        FROM sheets s
        LEFT JOIN (
            SELECT sheet_id, uploaded_by, uploaded_at
            FROM photos
            WHERE id IN (SELECT MIN(id) FROM photos GROUP BY sheet_id)
        ) p ON s.id = p.sheet_id
        LEFT JOIN users u ON p.uploaded_by = u.id
        LEFT JOIN users pu ON s.picked_up_by = pu.id
    """
    clauses: list[str] = []
    params: list[Any] = []

    if machine == ZALO_FILTER:
        clauses.append("s.machine = '' AND s.form = ?")
        params.append(ZALO_FORM)
    elif machine:  # a sheet's own machine, or any machine written on a row of a Zalo sheet (R4.4)
        clauses.append(f"""(s.machine = ? OR (s.machine = '' AND s.form = ? AND EXISTS (
            SELECT 1 FROM rows r JOIN cells c ON c.row_id = r.id AND c.field = 'machine'
            WHERE r.sheet_id = s.id AND r.invalid = 0 AND ({TRIM_SQL} = ? OR {ROW_MACHINE_SQL} = ?))))""")
        params += [machine, ZALO_FORM, machine.strip(), WRITTEN_MACHINE.sub("", machine).upper()]
    if production_date:
        clauses.append("s.production_date = ?")
        params.append(production_date)
    if date_from:
        clauses.append("s.production_date >= ?")
        params.append(date_from)
    if date_to:
        clauses.append("s.production_date <= ?")
        params.append(date_to)
    if shift is not None:
        clauses.append("s.shift = ?")
        params.append(shift)

    if status == UNCONFIRMED_FILTER:  # the sheets the book warns about
        clauses.append(unconfirmed_sql("s"))
    elif status:
        if status != "all":
            clauses.append("s.status = ?")
            params.append(status)
    elif not include_all_statuses:
        clauses.append("s.status IN ('needs_review', 'in_review', 'failed')")

    if clauses:
        query += " WHERE " + " AND ".join(clauses)

    cursor = conn.execute(query, params)
    rows = cursor.fetchall()

    sheet_ids = [r["id"] for r in rows]
    row_machines = _row_machines(conn, sheet_ids) if sheet_ids else {}
    weights = _weight_summaries(conn, sheet_ids) if sheet_ids else {}

    results = []
    for r in rows:
        zalo = not r["machine"] and r["form"] == ZALO_FORM
        status_str = r["status"]
        status_since = r["status_since"] or r["first_uploaded_at"]
        overdue = is_sheet_overdue(status_str, status_since, now_dt)

        if overdue_filter is not None and overdue != overdue_filter:
            continue

        dt = parse_iso_datetime(status_since)
        wait_sec = (now_dt - dt).total_seconds() if dt else 0.0

        results.append({
            "id": r["id"],
            "form": r["form"],
            "machine": r["machine"],
            "machine_label": machine_label(r["machine"]),
            "machine_cell": (machines_cell(row_machines.get(r["id"], [])) if zalo
                             else machine_label(r["machine"])),
            "zalo": zalo,
            "weight": weight_cell(weights[r["id"]]),
            "resent": bool(r["resent"]),
            "needs_check": bool(r["needs_check"]),
            "production_date": r["production_date"],
            "shift": r["shift"],
            "page_no": r["page_no"],
            "status": status_str,
            "status_label": STATUS_LABELS_VI.get(status_str, status_str),
            "version": r["version"],
            "picked_up_by": r["picked_up_by"],
            "picked_up_by_username": r["picked_up_by_username"],
            "status_since": status_since,
            "uploader_id": r["uploader_id"],
            "uploader_username": r["uploader_username"],
            "is_overdue": overdue,
            "time_waited": format_time_waited(status_since, now_dt),
            "wait_seconds": wait_sec,
        })

    # Sort overdue first, then wait time longest first, then date/shift/page
    results.sort(
        key=lambda s: (
            0 if s["is_overdue"] else 1,
            -s["wait_seconds"],
            s["production_date"],
            s["shift"],
            s["page_no"],
        )
    )
    return results


def _shift_filter(shift: str | None) -> int | None:
    """An empty shift from the live-refresh URL means no filter; anything else must be a whole number."""
    if not shift:
        return None
    try:
        return int(shift)
    except ValueError:
        raise AppError("validation_error", "Dữ liệu không hợp lệ", 422) from None


class PickupRequest(BaseModel):
    takeover: bool = False


class ConfirmRequest(BaseModel):
    version: int


# -----------------------------------------------------------------------------
# HTML Endpoints & HTMX Live Refresh
# -----------------------------------------------------------------------------


def _office_url(
    machine: str | None = None,
    date: str | None = None,
    shift: int | None = None,
    status: str | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
) -> str:
    """Build a /office link preserving active filters."""
    params = []
    if machine:
        params.append(("machine", machine))
    if date:
        params.append(("date", date))
    if shift is not None:
        params.append(("shift", str(shift)))
    if status:
        params.append(("status", status))
    if date_from:
        params.append(("from", date_from))
    if date_to:
        params.append(("to", date_to))
    return "/office?" + urlencode(params) if params else "/office"


def year_choices(conn: sqlite3.Connection, today: date) -> list[int]:
    """The years the period form offers, this one first, down to the year of the oldest sheet: a plain select works in
    every browser and without JavaScript."""
    oldest = conn.execute("SELECT MIN(substr(production_date, 1, 4)) FROM sheets").fetchone()[0]
    first = int(oldest) if oldest and oldest.isdigit() else today.year
    return list(range(today.year, min(max(first, FIRST_YEAR), today.year) - 1, -1))


def render_office_screen(
    request: Request,
    user: dict,
    conn: sqlite3.Connection,
    machine: str | None = None,
    date: str | None = None,
    shift: int | None = None,
    status: str | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
) -> HTMLResponse:
    sheets = get_office_sheets(
        conn=conn,
        machine=machine,
        production_date=date,
        shift=shift,
        status=status,
        include_all_statuses=(status is not None),
        date_from=date_from,
        date_to=date_to,
    )
    queue_sheets = (
        sheets
        if status is None
        else get_office_sheets(
            conn=conn,
            machine=machine,
            production_date=date,
            shift=shift,
            status=None,
            include_all_statuses=False,
            date_from=date_from,
            date_to=date_to,
        )
    )
    summary = {
        "total": len(queue_sheets),
        "needs_review": sum(1 for s in queue_sheets if s["status"] == "needs_review"),
        "in_review": sum(1 for s in queue_sheets if s["status"] == "in_review"),
        "failed": sum(1 for s in queue_sheets if s["status"] == "failed"),
        "scoped": bool(machine or date or shift or date_from or date_to),
        "urls": {
            "total": _office_url(machine=machine, date=date, shift=shift, date_from=date_from, date_to=date_to),
            "needs_review": _office_url(machine=machine, date=date, shift=shift, status="needs_review", date_from=date_from, date_to=date_to),
            "in_review": _office_url(machine=machine, date=date, shift=shift, status="in_review", date_from=date_from, date_to=date_to),
            "failed": _office_url(machine=machine, date=date, shift=shift, status="failed", date_from=date_from, date_to=date_to),
        },
    }
    templates = request.app.state.templates
    yesterday = (datetime.now().date() - timedelta(days=1)).isoformat()
    has_filters = bool(machine or date or shift is not None or status or date_from or date_to)
    return templates.TemplateResponse(
        request=request,
        name="office.html",
        context={
            "user": user,
            "sheets": sheets,
            "summary": summary,
            "has_filters": has_filters,
            "yesterday": yesterday,
            "years": year_choices(conn, datetime.now().date()),
            "this_month": datetime.now().month,
            "filters": {
                "machine": machine or "",
                "date": date or "",
                "shift": shift if shift is not None else "",
                "status": status or "",
                "from": date_from or "",
                "to": date_to or "",
            },
        },
    )


@router.get("/office", response_class=HTMLResponse)
@router.get("/office/sheets", response_class=HTMLResponse)
def office_sheet_list_page(
    request: Request,
    machine: Optional[str] = None,
    date: Optional[str] = None,
    shift: Optional[str] = None,
    status: Optional[str] = None,
    date_from: Optional[str] = Query(None, alias="from"),
    date_to: Optional[str] = Query(None, alias="to"),
    user: dict = Depends(require_role("view_all_sheets")),
    conn: sqlite3.Connection = Depends(get_db),
):
    return render_office_screen(
        request=request,
        user=user,
        conn=conn,
        machine=machine or None,
        date=date or None,
        shift=_shift_filter(shift),
        status=status or None,
        date_from=date_from or None,
        date_to=date_to or None,
    )


@router.get("/office/report")
def office_daily_report_form(
    date: Optional[str] = None,
    user: dict = Depends(require_role("employee", "boss", "admin")),
):
    """The office screen's date form; works without JavaScript (ADR 7)."""
    if not date:
        date = (datetime.now().date() - timedelta(days=1)).isoformat()
    return RedirectResponse(url=f"/api/days/{date}/report", status_code=303)


@router.get("/office/sheets/partial", response_class=HTMLResponse)
@router.get("/office/sheets-partial", response_class=HTMLResponse)
def office_sheets_partial(
    request: Request,
    machine: Optional[str] = None,
    date: Optional[str] = None,
    shift: Optional[str] = None,
    status: Optional[str] = None,
    date_from: Optional[str] = Query(None, alias="from"),
    date_to: Optional[str] = Query(None, alias="to"),
    user: dict = Depends(require_role("view_all_sheets")),
    conn: sqlite3.Connection = Depends(get_db),
):
    status = status or None  # the live-refresh URL sends empty filters
    sheets = get_office_sheets(
        conn=conn,
        machine=machine or None,
        production_date=date or None,
        shift=_shift_filter(shift),
        status=status,
        include_all_statuses=(status is not None),
        date_from=date_from or None,
        date_to=date_to or None,
    )
    templates = request.app.state.templates
    return templates.TemplateResponse(
        request=request,
        name="office_sheets_partial.html",
        context={
            "sheets": sheets,
        },
    )


def render_sheet_detail(request: Request, user: dict, conn: sqlite3.Connection, sheet_id: int, status_code: int = 200,
                        **banners) -> HTMLResponse:
    sheet = get_sheet_by_id(conn, sheet_id)
    if not sheet:
        raise AppError("not_found", "Không tìm thấy biểu mẫu", 404)

    photos = [dict(p) for p in get_photos_for_sheet(conn, sheet_id)]
    photos_dir = getattr(request.app.state, "photos_dir", None)
    if not photos_dir:
        photos_dir = get_default_photos_dir(db_path=getattr(request.app.state, "db_path", None))
    for p in photos:
        display_path = ensure_display_copy(conn, p, photos_dir)
        if display_path:
            p["small_copy_path"] = str(display_path)
    uploader_username = None
    if photos:
        first_uploader_id = photos[0].get("uploaded_by")
        if first_uploader_id:
            uploader_user = get_user_by_id(conn, first_uploader_id)
            if uploader_user:
                uploader_username = uploader_user["username"]

    picked_up_by_username = None
    if sheet["picked_up_by"]:
        pu_user = get_user_by_id(conn, sheet["picked_up_by"])
        if pu_user:
            picked_up_by_username = pu_user["username"]

    status_since = sheet["status_since"]
    now_dt = datetime.now(timezone.utc)
    is_overdue = is_sheet_overdue(sheet["status"], status_since, now_dt)
    time_waited = format_time_waited(status_since, now_dt)
    status_label = STATUS_LABELS_VI.get(sheet["status"], sheet["status"])
    unsure = conn.execute(f"SELECT u.detail FROM events u WHERE u.sheet_id = ? AND {UNSURE_UNMOVED} ORDER BY u.id DESC",
                          (sheet_id,)).fetchone()

    templates = request.app.state.templates
    return templates.TemplateResponse(
        request=request,
        name="office_detail.html",
        status_code=status_code,
        context={
            "user": user,
            "sheet": sheet,
            "machine_label": machine_label(sheet["machine"]),
            "resent": conn.execute("SELECT 1 FROM events WHERE sheet_id = ? AND action = 'zalo_resend'",
                                   (sheet_id,)).fetchone() is not None,
            "needs_check": unsure is not None,
            "needs_check_reason": unsure["detail"] if unsure else None,
            "status_label": status_label,
            "is_overdue": is_overdue,
            "time_waited": time_waited,
            "uploader_username": uploader_username,
            "picked_up_by_username": picked_up_by_username,
            "photos": photos,
            "can_review": user["role"] in ROLE_PERMISSIONS["review_sheet"],
            "can_view_ai_calls": user["role"] in ROLE_PERMISSIONS["view_ai_calls"],
            "can_move": user["role"] in ROLE_PERMISSIONS["move_sheet"] and sheet["status"] != "reviewed",
            "can_confirm_date": user["role"] in ROLE_PERMISSIONS["move_sheet"],
            "table": review_table(conn, sheet_id),
            "history": review_history(conn, sheet_id),
            "confirmed": bool(banners.get("confirmed")),
            "pickup_success": bool(banners.get("pickup_success")),
            "corrected": banners.get("corrected"),
            "saved": banners.get("saved"),
            "moved": bool(banners.get("moved")),
            "date_ok": bool(banners.get("date_ok")),
            "move_form": banners.get("move_form"),
            "upload_error": banners["upload_error"][:300] if banners.get("upload_error") else None,
            "error": banners.get("error"),
        },
    )


@router.get("/office/sheets/{sheet_id}", response_class=HTMLResponse)
def office_sheet_detail_page(
    sheet_id: int,
    request: Request,
    confirmed: Optional[int] = None,
    pickup_success: Optional[int] = None,
    corrected: Optional[int] = None,
    saved: Optional[int] = None,
    moved: Optional[int] = None,
    date_ok: Optional[int] = None,
    upload_error: Optional[str] = None,
    user: dict = Depends(require_role("view_sheet_numbers")),
    conn: sqlite3.Connection = Depends(get_db),
):
    if not get_sheet_by_id(conn, sheet_id):
        raise AppError("not_found", "Không tìm thấy biểu mẫu", 404)

    if user.get("role") == "admin":
        create_event(
            conn=conn,
            user_id=user["id"],
            action="admin_open_sheet",
            sheet_id=sheet_id,
            detail="Admin opened sheet",
        )

    return render_sheet_detail(request, user, conn, sheet_id, confirmed=confirmed, pickup_success=pickup_success,
                               corrected=corrected, saved=saved, moved=moved, date_ok=date_ok,
                               upload_error=upload_error)


def _confirm_date(conn, sheet, user_id) -> None:
    """Record that the office checked the date and shift, when the sheet has an open warning. Changes no sheet data."""
    if conn.execute(f"SELECT 1 FROM events u WHERE u.sheet_id = ? AND {UNSURE_UNMOVED}", (sheet["id"],)).fetchone():
        conn.execute("INSERT INTO events (at, user_id, action, sheet_id, new_value) VALUES (?, ?, ?, ?, ?)",
                     (datetime.now(timezone.utc).isoformat(), user_id, CONFIRMED_EVENT, sheet["id"],
                      _slot(sheet["production_date"], sheet["shift"], sheet["page_no"])))


def _slot(production_date, shift, page_no) -> str:
    return f"{date.fromisoformat(production_date).strftime('%d/%m/%Y')} · Ca {shift} · Trang {page_no}"


@router.post("/office/sheets/{sheet_id}/move", response_class=HTMLResponse)
def office_sheet_move_html(
    sheet_id: int,
    request: Request,
    production_date: str = Form(""),
    shift: str = Form(""),
    page_no: str = Form(""),
    user: dict = Depends(require_role("move_sheet")),
    conn: sqlite3.Connection = Depends(get_db),
):
    """R8: move one sheet to another date, shift and page. A taken slot is refused and nothing changes."""
    if not get_sheet_by_id(conn, sheet_id):
        raise AppError("not_found", "Không tìm thấy biểu mẫu", 404)
    form = {"production_date": production_date, "shift": shift, "page_no": page_no}

    def refuse(message: str, status_code: int) -> HTMLResponse:
        return render_sheet_detail(request, user, conn, sheet_id, status_code=status_code, error=message,
                                   move_form=form)

    try:
        new_date = date.fromisoformat(production_date).isoformat()
        new_shift, new_page = int(shift), int(page_no)
    except ValueError:
        return refuse("Ngày, ca hoặc trang không hợp lệ.", 422)
    if new_shift not in (1, 2) or new_page < 1:
        return refuse("Ca phải là 1 hoặc 2 và trang phải là số từ 1 trở lên.", 422)
    conn.execute("BEGIN IMMEDIATE")
    try:
        sheet = get_sheet_by_id(conn, sheet_id)
        if sheet["status"] == "reviewed":
            conn.rollback()
            return refuse("Biểu mẫu này đã được xác nhận, không sửa được ngày / ca / trang.", 409)
        old = _slot(sheet["production_date"], sheet["shift"], sheet["page_no"])
        new = _slot(new_date, new_shift, new_page)
        taken = conn.execute("""
            SELECT id FROM sheets WHERE form = ? AND machine = ? AND production_date = ? AND shift = ? AND page_no = ?
              AND id != ?
        """, (sheet["form"], sheet["machine"], new_date, new_shift, new_page, sheet_id)).fetchone()
        if taken:
            conn.rollback()
            return refuse(f"Đã có biểu mẫu số {taken['id']} ở {new}. Chưa đổi gì.", 409)
        if old == new:
            _confirm_date(conn, sheet, user["id"])
        else:
            conn.execute("UPDATE sheets SET production_date = ?, shift = ?, page_no = ? WHERE id = ?",
                         (new_date, new_shift, new_page, sheet_id))
            moved_to = date.fromisoformat(new_date)
            for field, value in (("day", moved_to.day), ("month", moved_to.month), ("year", moved_to.year),
                                 ("shift", new_shift)):
                conn.execute("UPDATE page_values SET value = ?, flag = NULL WHERE sheet_id = ? AND field = ?",
                             (str(value), sheet_id, field))
            conn.execute("""
                INSERT INTO events (at, user_id, action, sheet_id, old_value, new_value) VALUES (?, ?, ?, ?, ?, ?)
            """, (datetime.now(timezone.utc).isoformat(), user["id"], MOVED_EVENT, sheet_id, old, new))
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    return RedirectResponse(url=f"/office/sheets/{sheet_id}?moved=1", status_code=303)


@router.post("/office/sheets/{sheet_id}/date-ok")
def office_sheet_date_ok_html(
    sheet_id: int,
    user: dict = Depends(require_role("move_sheet")),
    conn: sqlite3.Connection = Depends(get_db),
):
    """The office says the flagged date and shift are right. Works on any sheet, confirmed ones too."""
    conn.execute("BEGIN IMMEDIATE")
    try:
        sheet = get_sheet_by_id(conn, sheet_id)
        if not sheet:
            conn.rollback()
            raise AppError("not_found", "Không tìm thấy biểu mẫu", 404)
        _confirm_date(conn, sheet, user["id"])
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    return RedirectResponse(url=f"/office/sheets/{sheet_id}?date_ok=1", status_code=303)


@router.post("/office/sheets/{sheet_id}/pickup")
def office_sheet_pickup_html(
    sheet_id: int,
    takeover: bool = Form(False),
    user: dict = Depends(require_role("review_sheet")),
    conn: sqlite3.Connection = Depends(get_db),
):
    _perform_pickup(conn, sheet_id, user, takeover=takeover)
    return RedirectResponse(
        url=f"/office/sheets/{sheet_id}?pickup_success=1", status_code=303
    )


@router.post("/office/sheets/{sheet_id}/confirm")
def office_sheet_confirm_html(
    sheet_id: int,
    version: int = Form(...),
    user: dict = Depends(require_role("review_sheet")),
    conn: sqlite3.Connection = Depends(get_db),
):
    try:
        _perform_confirm(conn, sheet_id, user, version=version)
    except AppError as error:
        if error.status_code != 409:
            raise
        # A colleague confirmed or corrected it since this page was opened: back to the sheet with the reason.
        sheet = get_sheet_by_id(conn, sheet_id)
        message = "Biểu mẫu này đã được xác nhận." if sheet["status"] == "reviewed" else error.message
        return RedirectResponse(url=f"/office/sheets/{sheet_id}?upload_error={quote(message)}", status_code=303)
    return RedirectResponse(url=f"/office/sheets/{sheet_id}?confirmed=1", status_code=303)


# -----------------------------------------------------------------------------
# API Endpoints
# -----------------------------------------------------------------------------


@router.get("/api/sheets")
def api_sheets(
    machine: Optional[str] = None,
    date: Optional[str] = None,
    shift: Optional[int] = None,
    status: Optional[str] = None,
    overdue: Optional[bool] = None,
    user: dict = Depends(require_role("view_all_sheets")),
    conn: sqlite3.Connection = Depends(get_db),
):
    """GET /api/sheets?machine=&date=&shift=&status=&overdue=
    Returns [{id, machine, production_date, shift, page_no, status, version, picked_up_by, overdue}]
    """
    sheets = get_office_sheets(
        conn=conn,
        machine=machine,
        production_date=date,
        shift=shift,
        status=status,
        overdue_filter=overdue,
        include_all_statuses=True,
    )
    return [
        {
            "id": s["id"],
            "machine": s["machine"],
            "production_date": s["production_date"],
            "shift": s["shift"],
            "page_no": s["page_no"],
            "status": s["status"],
            "version": s["version"],
            "picked_up_by": s["picked_up_by"],
            "overdue": s["is_overdue"],
        }
        for s in sheets
    ]


@router.get("/api/sheets/{sheet_id}")
def api_sheet_detail(
    sheet_id: int,
    request: Request,
    user: dict = Depends(require_role("view_sheet_numbers")),
    conn: sqlite3.Connection = Depends(get_db),
):
    sheet = get_sheet_by_id(conn, sheet_id)
    if not sheet:
        raise AppError("not_found", "Không tìm thấy biểu mẫu", 404)

    if user.get("role") == "admin":
        create_event(
            conn=conn,
            user_id=user["id"],
            action="admin_open_sheet",
            sheet_id=sheet_id,
            detail="Admin opened sheet",
        )

    photos = [dict(p) for p in get_photos_for_sheet(conn, sheet_id)]
    photos_dir = getattr(request.app.state, "photos_dir", None)
    if not photos_dir:
        photos_dir = get_default_photos_dir(db_path=getattr(request.app.state, "db_path", None))
    for p in photos:
        display_path = ensure_display_copy(conn, p, photos_dir)
        if display_path:
            p["small_copy_path"] = str(display_path)
    rows = get_sheet_data(conn, sheet_id)
    return {
        "id": sheet["id"],
        "form": sheet["form"],
        "machine": sheet["machine"],
        "production_date": sheet["production_date"],
        "shift": sheet["shift"],
        "page_no": sheet["page_no"],
        "status": sheet["status"],
        "version": sheet["version"],
        "picked_up_by": sheet["picked_up_by"],
        "status_since": sheet["status_since"],
        "photos": photos,
        "rows": rows,
    }


def _perform_pickup(
    conn: sqlite3.Connection,
    sheet_id: int,
    user: dict,
    takeover: bool = False,
) -> dict:
    sheet = get_sheet_by_id(conn, sheet_id)
    if not sheet:
        raise AppError("not_found", "Không tìm thấy biểu mẫu", 404)

    if sheet["picked_up_by"] and sheet["picked_up_by"] != user["id"]:
        if not takeover:
            raise AppError(
                code="already_picked_up",
                message="Bảng này đã có người kiểm tra",
                status_code=409,
            )
        action = "takeover"
    else:
        action = "pickup"

    # Preserve status_since if entering/in review
    status_since = sheet["status_since"] or datetime.now(timezone.utc).isoformat()
    update_sheet_status(
        conn=conn,
        sheet_id=sheet_id,
        status="in_review",
        picked_up_by=user["id"],
        status_since=status_since,
    )
    create_event(
        conn=conn,
        user_id=user["id"],
        action=action,
        sheet_id=sheet_id,
        detail=f"{action} by user {user['id']}",
    )
    return {"status": "in_review", "picked_up_by": user["id"]}


@router.post("/api/sheets/{sheet_id}/pickup")
def api_sheet_pickup(
    sheet_id: int,
    payload: Optional[PickupRequest] = None,
    user: dict = Depends(require_role("review_sheet")),
    conn: sqlite3.Connection = Depends(get_db),
):
    takeover = payload.takeover if payload else False
    return _perform_pickup(conn, sheet_id, user, takeover=takeover)


def _perform_confirm(
    conn: sqlite3.Connection,
    sheet_id: int,
    user: dict,
    version: int,
) -> dict:
    sheet = get_sheet_by_id(conn, sheet_id)
    if not sheet:
        raise AppError("not_found", "Không tìm thấy biểu mẫu", 404)

    if version != sheet["version"]:
        raise AppError(
            code="stale_version",
            message="Dữ liệu đã thay đổi kể từ khi tải xuống. Vui lòng tải lại tệp mới nhất.",
            status_code=409,
        )

    if sheet["status"] not in ("needs_review", "in_review"):
        raise AppError(
            code="not_reviewable",
            message="Chỉ xác nhận được bảng đang chờ hoặc đang kiểm tra",
            status_code=409,
        )

    old_status = sheet["status"]
    update_sheet_status(
        conn=conn,
        sheet_id=sheet_id,
        status="reviewed",
        picked_up_by=sheet["picked_up_by"] or user["id"],
    )
    create_event(
        conn=conn,
        user_id=user["id"],
        action="confirm",
        sheet_id=sheet_id,
        old_value=old_status,
        new_value="reviewed",
        detail=f"Confirmed version {version}",
    )
    return {"version": sheet["version"], "status": "reviewed"}


@router.post("/api/sheets/{sheet_id}/confirm")
def api_sheet_confirm(
    sheet_id: int,
    payload: ConfirmRequest,
    user: dict = Depends(require_role("review_sheet")),
    conn: sqlite3.Connection = Depends(get_db),
):
    return _perform_confirm(conn, sheet_id, user, version=payload.version)


@router.get("/api/sheets/{sheet_id}/excel")
@router.get("/office/sheets/{sheet_id}/excel")
def sheet_excel_download(
    sheet_id: int,
    user: dict = Depends(require_role("review_sheet")),
    conn: sqlite3.Connection = Depends(get_db),
):
    sheet = get_sheet_by_id(conn, sheet_id)
    if not sheet:
        raise AppError("not_found", "Không tìm thấy biểu mẫu", 404)

    prod_date = sheet["production_date"]
    if isinstance(prod_date, str):
        prod_date = date.fromisoformat(prod_date)

    sheet_dict = {
        "sheet_id": sheet["id"],
        "version": sheet["version"],
        "form": sheet["form"],
        "machine": sheet["machine"],
        "production_date": prod_date,
        "shift": sheet["shift"],
        "page_no": sheet["page_no"],
    }
    rows = get_sheet_data(conn, sheet["id"])
    wb = build_page_workbook(sheet_dict, rows)
    buf = io.BytesIO()
    wb.save(buf)
    excel_bytes = buf.getvalue()
    filename = page_filename(sheet["machine"], prod_date, sheet["shift"], sheet["page_no"])

    return Response(
        content=excel_bytes,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "X-Sheet-Version": str(sheet["version"]),
        },
    )


# -----------------------------------------------------------------------------
# Photo Serving
# -----------------------------------------------------------------------------


def resolve_photo_file(photo_path_str: str | None, photos_dir: Path | str | None) -> Path | None:
    if not photo_path_str:
        return None
    p = Path(photo_path_str)
    if p.is_file():
        return p
    if photos_dir:
        photos_dir = Path(photos_dir)
        if not p.is_absolute():
            candidate = photos_dir / p
            if candidate.is_file():
                return candidate
        candidate_name = photos_dir / p.name
        if candidate_name.is_file():
            return candidate_name
    return None


def ensure_display_copy(
    conn: sqlite3.Connection,
    photo: sqlite3.Row | dict,
    photos_dir: Path | str | None,
) -> Path | None:
    small_path_str = photo.get("small_copy_path") if isinstance(photo, dict) else photo["small_copy_path"]
    existing = resolve_photo_file(small_path_str, photos_dir)
    if existing is not None:
        return existing

    orig_path_str = photo.get("path") if isinstance(photo, dict) else photo["path"]
    orig_file = resolve_photo_file(orig_path_str, photos_dir)
    if orig_file is None:
        return None

    try:
        raw_bytes = orig_file.read_bytes()
        turn = photo.get("turn", 0) if isinstance(photo, dict) else photo["turn"]
        upright_bytes = display_copy(raw_bytes, turn or 0)
    except Exception:
        return None  # the page then shows no picture rather than the sideways original

    target_dir = Path(photos_dir).resolve() if photos_dir else orig_file.parent.resolve()
    target_dir.mkdir(parents=True, exist_ok=True)

    sha = photo.get("sha256") if isinstance(photo, dict) else photo["sha256"]
    if not sha:
        sha = hashlib.sha256(raw_bytes).hexdigest()

    upright_file = (target_dir / f"{sha}_display.jpg").resolve()
    upright_file.write_bytes(upright_bytes)

    photo_id = photo.get("id") if isinstance(photo, dict) else photo["id"]
    update_photo_small_copy_path(conn, photo_id, str(upright_file))

    return upright_file


@router.get("/api/photos/{photo_id}")
@router.get("/photos/{photo_id}")
def view_photo(
    photo_id: int,
    request: Request,
    user: dict = Depends(require_role("view_all_sheets")),
    conn: sqlite3.Connection = Depends(get_db),
):
    photo = get_photo_by_id(conn, photo_id)
    if not photo:
        raise AppError("not_found", "Không tìm thấy ảnh", 404)

    photos_dir = getattr(request.app.state, "photos_dir", None)
    if not photos_dir:
        photos_dir = get_default_photos_dir(db_path=getattr(request.app.state, "db_path", None))

    file_path = resolve_photo_file(photo["path"], photos_dir)
    if not file_path or not file_path.is_file():
        raise AppError("not_found", "Tệp ảnh không tồn tại trên đĩa", 404)

    return FileResponse(path=str(file_path))


@router.get("/api/photos/{photo_id}/display")
@router.get("/photos/{photo_id}/display")
def view_photo_display(
    photo_id: int,
    request: Request,
    user: dict = Depends(require_role("view_all_sheets")),
    conn: sqlite3.Connection = Depends(get_db),
):
    photo = get_photo_by_id(conn, photo_id)
    if not photo:
        raise AppError("not_found", "Không tìm thấy ảnh", 404)

    photos_dir = getattr(request.app.state, "photos_dir", None)
    if not photos_dir:
        photos_dir = get_default_photos_dir(db_path=getattr(request.app.state, "db_path", None))

    display_file = ensure_display_copy(conn, photo, photos_dir)
    if not display_file or not display_file.is_file():
        raise AppError("not_found", "Tệp ảnh không tồn tại trên đĩa", 404)

    return FileResponse(path=str(display_file), media_type="image/jpeg")
