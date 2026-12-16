"""Clean daily report and the book (decision 010, spec v2.1.2): the download endpoints and the office screen's period form.

`/office/book` is the screen's plain GET form target (ADR 7, no JavaScript). The form's `scope` is `checked` (the
default: Đã kiểm tra) or `all` (Tất cả, v2.1.3: every sheet, unconfirmed lines marked). A checked period that has no
unconfirmed sheet goes straight to the download. Otherwise the page says how many sheets wait and links to Hồ sơ, and
still offers the download: warn, never block. The unconfirmed count belongs to `checked` only; `all` downloads at once.
"""

from datetime import date
import io
import re
import sqlite3
from typing import Optional
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import HTMLResponse, RedirectResponse

from hasc.excel.book import (NO_CONFIRMED_DAYS, NO_SHEET_DAYS, EmptyPeriod, Period, build_book, confirmed_days, month_of,
                            sheet_days, unconfirmed_count, week_of)
from hasc.web.auth import get_db
from hasc.web.errors import AppError
from hasc.web.roles import require_role

router = APIRouter()

REPORT_ROLES = ("employee", "boss", "admin")
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
PERIOD_LABELS = {"day": "Ngày", "week": "Tuần", "month": "Tháng"}
SCOPES = ("checked", "all")


FIRST_YEAR, LAST_YEAR = 2000, 2999
DAY_FORM = re.compile(r"([0-9]{4})-([0-9]{2})-([0-9]{2})")
MONTH_FORM = re.compile(r"([0-9]{4})-([0-9]{2})")


def parse_day(text: str | None) -> date:
    """Exactly YYYY-MM-DD, a real day, in 2000-2999: the year is four digits in every file name and link."""
    found = DAY_FORM.fullmatch(text or "")
    try:
        if not found or not FIRST_YEAR <= int(found[1]) <= LAST_YEAR:
            raise ValueError
        return date(int(found[1]), int(found[2]), int(found[3]))
    except ValueError:
        raise AppError(code="invalid_date", message="Ngày sản xuất không hợp lệ (định dạng YYYY-MM-DD)", status_code=422) from None


def parse_month(text: str | None) -> tuple[int, int]:
    found = MONTH_FORM.fullmatch(text or "")
    if not found or not FIRST_YEAR <= int(found[1]) <= LAST_YEAR or not 1 <= int(found[2]) <= 12:
        raise AppError(code="invalid_month", message="Tháng không hợp lệ (định dạng YYYY-MM)", status_code=422)
    return int(found[1]), int(found[2])


def parse_year_month(year: str | None, month: str | None) -> tuple[int, int]:
    """The office form's pair of selects: a four-digit year and a month of one or two digits."""
    return parse_month(f"{year}-{(month or ''):0>2}")


def xlsx_response(workbook, filename: str) -> Response:
    buf = io.BytesIO()
    workbook.save(buf)
    return Response(content=buf.getvalue(), media_type=XLSX,
                    headers={"Content-Disposition": f'attachment; filename="{filename}"'})


EMPTY_NEXT_STEP = "Quay lại Hồ sơ để chọn kỳ khác."


def parse_scope(text: str | None) -> str:
    """`checked` (Đã kiểm tra, the default) or `all` (Tất cả)."""
    if text in (None, ""):
        return "checked"
    if text not in SCOPES:
        raise AppError(code="invalid_scope", message="Lựa chọn biểu mẫu không hợp lệ. Chọn Đã kiểm tra hoặc Tất cả.", status_code=422)
    return text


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
    scope: Optional[str] = None,
    user: dict = Depends(require_role(*REPORT_ROLES)),
    conn: sqlite3.Connection = Depends(get_db),
):
    chosen = parse_period(period, date, month)
    every = parse_scope(scope) == "all"
    try:
        workbook = build_book(conn, chosen.first, chosen.last, clean=not every)
    except EmptyPeriod:
        raise (AppError(code="no_sheets", message=NO_SHEET_DAYS, status_code=404) if every else
               AppError(code="no_confirmed_days", message=NO_CONFIRMED_DAYS, status_code=404)) from None
    return xlsx_response(workbook, chosen.named(all_sheets=every))


def _download_url(kind: str, chosen_day: date | None, chosen: Period | None, every: bool = False) -> str:
    extra = {"scope": "all"} if every else {}
    if kind == "day":
        return f"/api/days/{chosen_day.isoformat()}/report?" + ("scope=all" if every else "clean=1")
    if kind == "week":
        # the picked day, not Monday: the week of 2000-01-01 starts in 1999, which the API would refuse (TEST F06)
        return "/api/book?" + urlencode({"period": "week", "date": chosen_day.isoformat(), **extra})
    return "/api/book?" + urlencode({"period": "month", "month": f"{chosen.first:%Y-%m}", **extra})


def _hoso_url(first: date, last: date) -> str:
    return "/office?" + urlencode({"status": "unconfirmed", "from": first.isoformat(), "to": last.isoformat()})


@router.get("/office/book")
def office_book(
    request: Request,
    period: Optional[str] = None,
    date: Optional[str] = None,
    month: Optional[str] = None,
    year: Optional[str] = None,
    scope: Optional[str] = None,
    user: dict = Depends(require_role(*REPORT_ROLES)),
    conn: sqlite3.Connection = Depends(get_db),
):
    """The period form on the office screen: the download, or first the count of sheets still unconfirmed (Đã kiểm tra
    only: Tất cả has nothing to confirm)."""
    every = parse_scope(scope) == "all"
    if period == "day":
        chosen_day = parse_day(date)
        chosen = Period("day", chosen_day, chosen_day)
    else:
        chosen_day = parse_day(date) if period == "week" else None
        if period == "month" and year is not None:
            chosen = month_of(*parse_year_month(year, month))
        else:
            chosen = parse_period(period, date, month)
    link = _download_url(period, chosen_day, chosen, every)
    if every:
        if period == "day" or sheet_days(conn, chosen.first, chosen.last):
            return RedirectResponse(url=link, status_code=303)
        waiting, has_days, empty_message = 0, False, f"{NO_SHEET_DAYS}. {EMPTY_NEXT_STEP}"
    else:
        waiting = unconfirmed_count(conn, chosen.first, chosen.last)
        has_days = bool(confirmed_days(conn, chosen.first, chosen.last))
        empty_message = NO_CONFIRMED_DAYS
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
            "every": every,
            "empty_message": empty_message,
            "download": link,
            "hoso": _hoso_url(chosen.first, chosen.last),
        },
    )
