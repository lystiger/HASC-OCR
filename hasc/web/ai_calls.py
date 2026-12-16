"""AI call traces for admins (decision 011, R4): the latest calls on /ai and one call's detail with its raw reply."""
import re
import sqlite3

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse

from hasc.web.auth import get_db
from hasc.web.errors import AppError
from hasc.web.roles import require_role

router = APIRouter()

LIMIT = 50
KINDS = {"turn": "Kiểm tra chiều ảnh", "read": "Đọc", "read_second": "Đọc lại", "gate": "Cổng Zalo"}
OUTCOMES = {"ok": "OK", "invalid_reply": "Trả lời không dùng được", "transport_error": "Lỗi kết nối",
            "timeout": "Quá thời gian", "interrupted": "Bị ngắt"}
LIST_COLUMNS = ("id, at, kind, model, attempt, latency_ms, prompt_tokens, completion_tokens, cost_usd, outcome, "
                "photo_id, read_job_id, gate_call_id")  # never raw_reply: the list carries none


RATE_LIMIT = re.compile(r"\b429\b|quota|rate[ _-]?limit|too many requests", re.IGNORECASE)
SERVER_ERROR = re.compile(r"\b(5\d\d)\b")


def plain_error(outcome: str | None, error: str | None) -> str | None:
    """The reason a call failed in the office's words (ux_rules: never the raw English error); None for a call that
    worked. The raw text stays under `Chi tiết kỹ thuật` for the admin."""
    if outcome == "ok":
        return None
    if outcome == "timeout":
        return "AI không trả lời kịp"
    text = error or ""
    if RATE_LIMIT.search(text):
        return "Hết lượt gọi AI"
    if found := SERVER_ERROR.search(text):
        return f"Máy chủ AI lỗi ({found[1]})"
    if outcome == "invalid_reply":
        return "AI trả lời sai dạng"
    return "Lỗi khác"


def calls_overview(conn: sqlite3.Connection, query) -> dict:
    """The latest 50 calls, filtered by ?kind=, ?outcome= and ?sheet= (the sheet's photos)."""
    kind = query.get("kind") if query.get("kind") in KINDS else None
    outcome = query.get("outcome") if query.get("outcome") in OUTCOMES else None
    sheet = int(query["sheet"]) if str(query.get("sheet") or "").isdigit() else None
    where, params = [], []
    for clause, value in (("kind = ?", kind), ("outcome = ?", outcome)):
        if value:
            where.append(clause)
            params.append(value)
    if sheet:
        where.append("photo_id IN (SELECT id FROM photos WHERE sheet_id = ?)")
        params.append(sheet)
    rows = conn.execute(f"""
        SELECT {LIST_COLUMNS} FROM ai_calls {'WHERE ' + ' AND '.join(where) if where else ''}
        ORDER BY id DESC LIMIT {LIMIT}
    """, params).fetchall()
    return {"rows": [dict(r) for r in rows], "kind": kind, "outcome": outcome, "sheet": sheet,
            "kinds": KINDS, "outcomes": OUTCOMES}


@router.get("/ai/calls/{call_id}", response_class=HTMLResponse)
def ai_call_detail(call_id: int, request: Request, user: dict = Depends(require_role("view_ai_calls")),
                   conn: sqlite3.Connection = Depends(get_db)):
    call = conn.execute("SELECT * FROM ai_calls WHERE id = ?", (call_id,)).fetchone()
    if not call:
        raise AppError("not_found", "Không tìm thấy lượt gọi AI", 404)
    sheet = conn.execute("SELECT sheet_id FROM photos WHERE id = ?", (call["photo_id"],)).fetchone() \
        if call["photo_id"] else None
    return request.app.state.templates.TemplateResponse(
        request=request, name="ai_call.html",
        context={"user": user, "call": dict(call), "error_summary": plain_error(call["outcome"], call["error"]),
                 "kinds": KINDS, "outcomes": OUTCOMES,
                 "sheet_id": sheet["sheet_id"] if sheet else None})
