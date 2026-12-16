"""The book (decision 010): the clean daily report of each day in a week or a month, one worksheet per day.

Only days with a Reviewed sheet get a worksheet, named `dd-mm`, each fitted to one A4 page. When the period still has
sheets that are not Reviewed, every worksheet carries one line under the date saying how many (warn, never block).

The book of every sheet (`clean=False`, v2.1.3 "Tất cả") writes the working daily of each day that has any sheet that
is not made only of invalid photos, with no warning or skipped-day line: the lines themselves say `Chưa xác nhận`.
"""

from calendar import monthrange
from dataclasses import dataclass
from datetime import date, timedelta
from openpyxl import Workbook

from hasc.excel.daily_report import write_day

NO_CONFIRMED_DAYS = "Chưa có biểu mẫu đã xác nhận trong kỳ này"
NO_SHEET_DAYS = "Chưa có biểu mẫu nào trong kỳ này"


class EmptyPeriod(Exception):
    """No sheet of the period is Reviewed, so there is no book to make."""


@dataclass(frozen=True)
class Period:
    kind: str  # "week" or "month"
    first: date
    last: date

    @property
    def filename(self) -> str:
        return self.named()

    def named(self, all_sheets: bool = False) -> str:
        start = self.first.isoformat() if self.kind == "week" else f"{self.first:%Y-%m}"
        suffix = "-tat-ca" if all_sheets else "-ban-in"
        return f"bao-cao-{'tuan' if self.kind == 'week' else 'thang'}-{start}{suffix}.xlsx"


def week_of(day: date) -> Period:
    """The Monday to Sunday week that holds `day`."""
    monday = day - timedelta(days=day.weekday())
    return Period("week", monday, monday + timedelta(days=6))


def month_of(year: int, month: int) -> Period:
    return Period("month", date(year, month, 1), date(year, month, monthrange(year, month)[1]))


def not_invalid_sql(alias: str = "sheets") -> str:
    """A sheet that is not made only of invalid photos. A sheet with no photo yet counts."""
    photos = f"SELECT 1 FROM photos p WHERE p.sheet_id = {alias}.id"
    return f"(NOT EXISTS ({photos}) OR EXISTS ({photos} AND p.invalid = 0))"


def unconfirmed_sql(alias: str = "sheets") -> str:
    """A sheet that waits for confirmation: not Reviewed, and not made only of invalid photos. A sheet with no photo yet
    waits too. One rule for the count in the book, the screen and the Hồ sơ list the office screen links to."""
    return f"({alias}.status != 'reviewed' AND {not_invalid_sql(alias)})"


def unconfirmed_count(conn, first: date, last: date) -> int:
    return conn.execute(
        f"SELECT COUNT(*) FROM sheets WHERE production_date BETWEEN ? AND ? AND {unconfirmed_sql()}",
        (first.isoformat(), last.isoformat()),
    ).fetchone()[0]


def _days(found) -> list[date]:
    """Stored days as dates. Migration 018 pads the unpadded days old uploads stored ("2026-12-2"); one it could not pad
    (its padded twin exists) is left out rather than failing the whole book, since no day's report can find it."""
    days = []
    for (text,) in found:
        try:
            days.append(date.fromisoformat(text))
        except (TypeError, ValueError):
            continue
    return days


def confirmed_days(conn, first: date, last: date) -> list[date]:
    found = conn.execute(
        "SELECT DISTINCT production_date FROM sheets WHERE status = 'reviewed' AND production_date BETWEEN ? AND ? "
        "ORDER BY production_date",
        (first.isoformat(), last.isoformat()),
    )
    return _days(found)


def sheet_days(conn, first: date, last: date) -> list[date]:
    """Days with any sheet that is not made only of invalid photos, reviewed or not (the book of every sheet)."""
    found = conn.execute(
        f"SELECT DISTINCT production_date FROM sheets WHERE production_date BETWEEN ? AND ? AND {not_invalid_sql()} "
        "ORDER BY production_date",
        (first.isoformat(), last.isoformat()),
    )
    return _days(found)


def skipped_days(conn, first: date, last: date) -> list[date]:
    """Days with a sheet that waits but no Reviewed sheet, so they get no worksheet (D10). A day with no sheet at all
    (weekend, holiday, no machine running) is not listed."""
    found = conn.execute(
        f"SELECT DISTINCT production_date FROM sheets WHERE production_date BETWEEN ? AND ? AND {unconfirmed_sql()} "
        "AND production_date NOT IN (SELECT production_date FROM sheets WHERE status = 'reviewed') "
        "ORDER BY production_date",
        (first.isoformat(), last.isoformat()),
    )
    return _days(found)


def build_book(conn, first_day: date, last_day: date, clean: bool = True) -> Workbook:
    if not clean:
        return _build_all(conn, first_day, last_day)
    days = confirmed_days(conn, first_day, last_day)
    if not days:
        raise EmptyPeriod(NO_CONFIRMED_DAYS)
    unconfirmed = unconfirmed_count(conn, first_day, last_day)
    skipped = skipped_days(conn, first_day, last_day)
    wb = Workbook()
    wb.remove(wb.active)
    for day in days:
        write_day(wb.create_sheet(f"{day:%d-%m}"), conn, day, clean=True, unconfirmed=unconfirmed, one_page=True,
                  skipped=skipped)
    return wb


def _build_all(conn, first_day: date, last_day: date) -> Workbook:
    days = sheet_days(conn, first_day, last_day)
    if not days:
        raise EmptyPeriod(NO_SHEET_DAYS)
    wb = Workbook()
    wb.remove(wb.active)
    for day in days:
        write_day(wb.create_sheet(f"{day:%d-%m}"), conn, day, clean=False, one_page=True)
    return wb
