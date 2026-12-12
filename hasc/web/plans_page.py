"""Kế hoạch: the office page for KHSX imports (decision 013 part 1, spec r4 R8, R10, R11).

Office members upload the plan workbook (.xlsx), see what the worker imported, keep or correct each line that needs a look, and
withdraw an import. Admins restore a withdrawn one. The bytes go into SQLite (hasc.plan_store); the name the browser
sends is shown only. The page never feeds machine lookup.
"""
import re
import sqlite3
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, File, Form, Request, UploadFile
from fastapi.responses import HTMLResponse, RedirectResponse

from hasc import plan_import, plan_store, plan_targets
from hasc.intake import MAX_FILE_SIZE
from hasc.web.auth import get_db
from hasc.web.errors import AppError
from hasc.web.roles import require_role

router = APIRouter()

STATUS_LABELS = {"received": "Đã nhận", "importing": "Đang nhập", "imported": "Đã nhập", "failed": "Lỗi",
                 "withdrawn": "Đã gỡ"}
STATUS_BADGES = {"received": "off", "importing": "off", "imported": "ok", "failed": "danger", "withdrawn": "off"}
SOURCE_LABELS = {"web": "Tải lên từ web", "folder": "Thư mục kế hoạch"}
TIME_SOURCES = {"saved": "giờ lưu trong tệp", "received": "theo giờ nhận"}

IMPORT_FAILED = "Không đọc được tệp Excel (tệp hỏng hoặc không phải KHSX)"
READ_ERROR = f"{plan_import.PlanImportError.__name__}: "  # how plan_store writes the error of a workbook it cannot use
DUPLICATE = "Tệp này đã nhập trước đó"
NO_FILE = "Chưa chọn tệp Excel."
NOT_XLSX_NAME = "Tên tệp phải có đuôi .xlsx."
NOT_XLSX_BYTES = "Tệp này không phải tệp Excel (.xlsx)."
XLSX_MAGIC = b"PK\x03\x04"
TOO_LARGE = f"Tệp quá lớn (tối đa {MAX_FILE_SIZE // (1024 * 1024)} MB)."

FILE_COLUMNS = """
    f.id, f.display_name, f.source, f.received_at, f.plan_time, f.plan_time_source, f.status, f.withdrawn_from,
    f.error, f.lines_standard, f.lines_song_sao, f.lines_ok, f.lines_ask, f.lines_skipped, f.import_seconds, f.withdrawn_at, u.username AS uploader, w.username AS withdrawer,
    (SELECT COUNT(*) FROM plan_lines l WHERE l.file_id = f.id AND l.check_status = 'ask'
        AND EXISTS (SELECT 1 FROM plan_line_edits e WHERE e.line_id = l.id)) AS handled
"""
FILE_JOINS = "plan_files f LEFT JOIN users u ON u.id = f.uploaded_by LEFT JOIN users w ON w.id = f.withdrawn_by"


def _error_text(error):
    """What the office reads: the message of a workbook we could not use (a missing sheet or column), else a general
    line. The raw error of anything else stays in the database."""
    if not error:
        return None
    return error[len(READ_ERROR):] if error.startswith(READ_ERROR) else IMPORT_FAILED


def _file_view(row):
    view = dict(row)
    view["status_label"] = STATUS_LABELS[view["status"]]
    view["status_badge"] = STATUS_BADGES[view["status"]]
    view["source_label"] = SOURCE_LABELS[view["source"]]
    view["time_source_label"] = TIME_SOURCES.get(view["plan_time_source"])
    view["error"] = _error_text(view["error"])
    if view["status"] in ("imported", "withdrawn") and view["lines_ask"] is not None:
        view["lines_total"] = view["lines_standard"] + view["lines_song_sao"]
        view["open"] = view["lines_ask"] - view["handled"]
    return view


def _get_file(conn, file_id):
    row = conn.execute(f"SELECT {FILE_COLUMNS} FROM {FILE_JOINS} WHERE f.id = ?", (file_id,)).fetchone()
    if row is None:
        raise AppError("not_found", "Không tìm thấy bản nhập kế hoạch", 404)
    return _file_view(row)


def _line_view(row, file_withdrawn):
    view = dict(row)
    values = {name: row[name] for name in plan_import.NUMBERS}
    formula = plan_import.formula_value(plan_import.Line(row["sheet"], row["row"], row["layout"], row["machine"],
                                                         values=values))
    view["formula_text"] = None if formula is None else plan_import.one_decimal(formula)
    view["kl_shown"] = plan_import.kg_text(row["kl"])
    view["target_text"] = plan_import.kg_text(row["target"])
    view["can_keep"] = row["check_rule"] in plan_targets.KEEP_RULES
    view["open"] = row["check_status"] == "ask" and row["last_action"] is None
    view["handled"] = row["check_status"] == "ask" and row["last_action"] is not None
    view["editable"] = row["check_status"] == "ask" and not file_withdrawn
    if row["last_action"] == "keep":
        view["handled_text"] = "Đã giữ"
    elif row["last_action"] == "correct":
        view["handled_text"] = f"Đã sửa: {plan_import.kg_text(row['last_value'])}"
    return view


def _lines(conn, file_id, file_withdrawn):
    rows = conn.execute(f"""
        SELECT l.*, {plan_targets.TARGET} AS target, e.action AS last_action, e.value AS last_value, e.at AS last_at,
               eu.username AS last_user
        FROM {plan_targets.LINES_WITH_TARGET} LEFT JOIN users eu ON eu.id = e.user_id
        WHERE l.file_id = ? ORDER BY l.id
    """, (file_id,)).fetchall()
    return [_line_view(row, file_withdrawn) for row in rows]


def _render(request, user, name, status_code=200, **context):
    return request.app.state.templates.TemplateResponse(
        request=request, name=name, status_code=status_code, context={"user": user, **context})


def render_list(request, user, conn, status_code=200, error=None, duplicate_id=None, uploaded=False):
    rows = conn.execute(f"SELECT {FILE_COLUMNS} FROM {FILE_JOINS} ORDER BY f.received_at DESC, f.id DESC").fetchall()
    return _render(request, user, "plans.html", status_code, files=[_file_view(r) for r in rows], error=error,
                   duplicate_id=duplicate_id, uploaded=uploaded, max_mb=MAX_FILE_SIZE // (1024 * 1024))


def render_detail(request, user, conn, file_id, status_code=200, error=None, done=None):
    file = _get_file(conn, file_id)
    lines = _lines(conn, file_id, file["status"] == "withdrawn")
    return _render(request, user, "plan_detail.html", status_code, file=file, lines=lines,
                   open_lines=[l for l in lines if l["open"]], handled_lines=[l for l in lines if l["handled"]],
                   error=error, done=done)


def _display_name(filename):
    """What the browser called the file, for display: last path part, no control characters, at most 200 characters."""
    return re.sub(r"[\x00-\x1f\x7f]", "", filename.replace("\\", "/").rsplit("/", 1)[-1])[:200]


@router.get("/office/plans", response_class=HTMLResponse)
def plans_page(request: Request, uploaded: int = 0, user: dict = Depends(require_role("manage_plans")),
               conn: sqlite3.Connection = Depends(get_db)):
    return render_list(request, user, conn, uploaded=bool(uploaded))


@router.post("/office/plans/upload", response_class=HTMLResponse)
def plans_upload(request: Request, file: UploadFile | None = File(None),
                 user: dict = Depends(require_role("manage_plans")), conn: sqlite3.Connection = Depends(get_db)):
    def refuse(message, status_code=422, duplicate_id=None):
        return render_list(request, user, conn, status_code, error=message, duplicate_id=duplicate_id)

    if file is None or not file.filename:
        return refuse(NO_FILE)
    if not file.filename.lower().endswith(plan_store.PLAN_SUFFIX):
        return refuse(NOT_XLSX_NAME)
    data = file.file.read(MAX_FILE_SIZE + 1)
    if len(data) > MAX_FILE_SIZE:
        return refuse(TOO_LARGE, 413)
    if not data.startswith(XLSX_MAGIC):
        return refuse(NOT_XLSX_BYTES)
    file_id, created = plan_store.store_file(conn, data, _display_name(file.filename) or "KHSX.xlsx", "web",
                                             user["id"], datetime.now(timezone.utc))
    if not created:
        return refuse(DUPLICATE, 409, duplicate_id=file_id)
    return RedirectResponse(url="/office/plans?uploaded=1", status_code=303)


@router.get("/office/plans/{file_id}", response_class=HTMLResponse)
def plan_detail(file_id: int, request: Request, done: str | None = None,
                user: dict = Depends(require_role("manage_plans")), conn: sqlite3.Connection = Depends(get_db)):
    return render_detail(request, user, conn, file_id, done=done if done in ("keep", "correct") else None)


def _back(file_id, back):
    return RedirectResponse(url="/office/plans" if back == "list" else f"/office/plans/{file_id}", status_code=303)


@router.post("/office/plans/{file_id}/withdraw")
def plan_withdraw(file_id: int, back: str = Form(""), user: dict = Depends(require_role("manage_plans")),
                  conn: sqlite3.Connection = Depends(get_db)):
    _get_file(conn, file_id)
    plan_store.withdraw(conn, file_id, user["id"], datetime.now(timezone.utc))
    return _back(file_id, back)


@router.post("/office/plans/{file_id}/restore")
def plan_restore(file_id: int, back: str = Form(""), user: dict = Depends(require_role("admin")),
                 conn: sqlite3.Connection = Depends(get_db)):
    _get_file(conn, file_id)
    plan_store.restore(conn, file_id)
    return _back(file_id, back)


@router.post("/office/plans/{file_id}/retry")
def plan_retry(file_id: int, back: str = Form(""), user: dict = Depends(require_role("manage_plans")),
               conn: sqlite3.Connection = Depends(get_db)):
    _get_file(conn, file_id)
    plan_store.retry(conn, file_id)
    return _back(file_id, back)


def _edit_line(request, user, conn, file_id, line_id, action):
    _get_file(conn, file_id)
    if conn.execute("SELECT 1 FROM plan_lines WHERE id = ? AND file_id = ?", (line_id, file_id)).fetchone() is None:
        raise AppError("not_found", "Không tìm thấy dòng kế hoạch", 404)
    try:
        action()
    except plan_targets.EditRefused as refused:
        return render_detail(request, user, conn, file_id, status_code=409 if refused.stale else 422,
                             error=refused.message)
    return None


@router.post("/office/plans/{file_id}/lines/{line_id}/keep")
def plan_keep(file_id: int, line_id: int, request: Request, version: int = Form(...),
              user: dict = Depends(require_role("manage_plans")), conn: sqlite3.Connection = Depends(get_db)):
    refused = _edit_line(request, user, conn, file_id, line_id, lambda: plan_targets.keep_printed(
        conn, line_id, version, user["id"], datetime.now(timezone.utc)))
    return refused or RedirectResponse(url=f"/office/plans/{file_id}?done=keep#line-{line_id}", status_code=303)


@router.post("/office/plans/{file_id}/lines/{line_id}/correct")
def plan_correct(file_id: int, line_id: int, request: Request, version: int = Form(...), value: str = Form(""),
                 user: dict = Depends(require_role("manage_plans")), conn: sqlite3.Connection = Depends(get_db)):
    refused = _edit_line(request, user, conn, file_id, line_id, lambda: plan_targets.correct(
        conn, line_id, version, user["id"], datetime.now(timezone.utc), value))
    return refused or RedirectResponse(url=f"/office/plans/{file_id}?done=correct#line-{line_id}", status_code=303)
