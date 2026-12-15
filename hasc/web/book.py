"""Clean daily report and the book (decision 010, spec v2.1.2): the download endpoints and the office screen's period form.

`/office/book` is the screen's plain GET form target (ADR 7, no JavaScript). A period that has no unconfirmed sheet goes
straight to the download. Otherwise the page says how many sheets wait and links to Hồ sơ, and still offers the download:
warn, never block.
"""

from datetime import date, datetime
import io
import sqlite3
from typing import Optional
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import HTMLResponse, RedirectResponse

from hasc.excel.book import NO_CONFIRMED_DAYS, EmptyPeriod, Period, build_book, confirmed_days, month_of, unconfirmed_count, week_of
from hasc.web.auth import get_db
from hasc.web.errors import AppError
from hasc.web.roles import require_role

router = APIRouter()

REPORT_ROLES = ("employee", "boss", "admin")
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
PERIOD_LABELS = {"day": "Ngày sạch", "week": "Tuần", "month": "Tháng"}


def parse_day(text: str | None) -> date:
    try:
        if text is None or len(text) != 10:
            raise ValueError
        return datetime.strptime(text, "%Y-%m-%d").date()
    except ValueError:
        raise AppError(code="invalid_date", message="Ngày sản xuất không hợp lệ (định dạng YYYY-MM-DD)", status_code=422) from None


def parse_month(text: str | None) -> tuple[int, int]:
    try:
        if text is None or len(text) != 7:
            raise ValueError
        parsed = datetime.strptime(text, "%Y-%m")
        return parsed.year, parsed.month
    except ValueError:
        raise AppError(code="invalid_month", message="Tháng không hợp lệ (định dạng YYYY-MM)", status_code=422) from None


def xlsx_response(workbook, filename: str) -> Response:
    buf = io.BytesIO()
    workbook.save(buf)
    return Response(content=buf.getvalue(), media_type=XLSX,
                    headers={"Content-Disposition": f'attachment; filename="{filename}"'})


def parse_period(period: str | None, day: str | None, month: str | None) -> Period:
    if period == "week":
        return week_of(parse_day(day))
    if period == "month":
        return month_of(*parse_month(month))
    raise AppError(code="invalid_period", message="Kỳ báo cáo không hợp lệ (week hoặc month)", status_code=422)


@router.get("/api/book")
def api_book(
    period: Optional[str] = None,
    date: Optional[str] = None,
    month: Optional[str] = None,
    user: dict = Depends(require_role(*REPORT_ROLES)),
    conn: sqlite3.Connection = Depends(get_db),
):
    chosen = parse_period(period, date, month)
    try:
        workbook = build_book(conn, chosen.first, chosen.last)
    except EmptyPeriod:
        raise AppError(code="no_confirmed_days", message=NO_CONFIRMED_DAYS, status_code=404) from None
    return xlsx_response(workbook, chosen.filename)


def _download_url(kind: str, chosen_day: date | None, chosen: Period | None) -> str:
    if kind == "day":
        return f"/api/days/{chosen_day.isoformat()}/report?clean=1"
    if kind == "week":
        return "/api/book?" + urlencode({"period": "week", "date": chosen.first.isoformat()})
    return "/api/book?" + urlencode({"period": "month", "month": f"{chosen.first:%Y-%m}"})


def _hoso_url(first: date, last: date) -> str:
    return "/office?" + urlencode({"status": "unconfirmed", "from": first.isoformat(), "to": last.isoformat()})


@router.get("/office/book")
def office_book(
    request: Request,
    period: Optional[str] = None,
    date: Optional[str] = None,
    month: Optional[str] = None,
    user: dict = Depends(require_role(*REPORT_ROLES)),
    conn: sqlite3.Connection = Depends(get_db),
):
    """The period form on the office screen: the download, or first the count of sheets still unconfirmed."""
    if period == "day":
        chosen_day = parse_day(date)
        chosen = Period("day", chosen_day, chosen_day)
    else:
        chosen_day = None
        chosen = parse_period(period, date, month)
    waiting = unconfirmed_count(conn, chosen.first, chosen.last)
    has_days = bool(confirmed_days(conn, chosen.first, chosen.last))
    link = _download_url(period, chosen_day, chosen)
    if has_days and not waiting:
        return RedirectResponse(url=link, status_code=303)
    return request.app.state.templates.TemplateResponse(
        request=request,
        name="office_book.html",
        context={
            "user": user,
            "period": period,
            "period_label": PERIOD_LABELS[period],
            "first": chosen.first.isoformat(),
            "last": chosen.last.isoformat(),
            "waiting": waiting,
            "has_days": has_days,
            "empty_message": NO_CONFIRMED_DAYS,
            "download": link,
            "hoso": _hoso_url(chosen.first, chosen.last),
        },
    )
