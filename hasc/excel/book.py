"""The book (decision 010): the clean daily report of each day in a week or a month, one worksheet per day.

Only days with a Reviewed sheet get a worksheet, named `dd-mm`, each fitted to one A4 page. When the period still has
sheets that are not Reviewed, every worksheet carries one line under the date saying how many (warn, never block).

The book of every sheet (`clean=False`, v2.1.3 "Tất cả") writes the working daily of each day that has any sheet that
is not made only of invalid photos, with no warning or skipped-day line: the lines themselves say `Chưa xác nhận`.

Both books start with the worksheet `Tổng hợp` (v2.1.5): the period's total cards, then a table by machine and one by
customer. It counts through the same `_collect` as the day worksheets, so its numbers are the days' numbers added up.
"""

from calendar import monthrange
from dataclasses import dataclass
from datetime import date, timedelta
from openpyxl import Workbook
from openpyxl.styles import Border
from openpyxl.utils import get_column_letter

from hasc.excel import style
from hasc.excel.daily_report import (
    CARD_BAG, CARD_FILM, CARD_OVER, COMPANY, FOOTER_NOTES, KIND_ALL, KIND_PRINT, MACHINES, SIGNATURES, SKIPPED_DAYS_LINE, TOTAL,
    UNCONFIRMED_WARNING, UNKNOWN_MACHINE, WARNING_ROW, _collect, _warning_line, card_items, flat, write_day,
)

NO_CONFIRMED_DAYS = "Chưa có biểu mẫu đã xác nhận trong kỳ này"
NO_SHEET_DAYS = "Chưa có biểu mẫu nào trong kỳ này"
SUMMARY_SHEET = "Tổng hợp"
SUMMARY_TITLES = {"week": "BÁO CÁO SẢN XUẤT TUẦN", "month": "BÁO CÁO SẢN XUẤT THÁNG"}
BY_MACHINE, BY_CUSTOMER = "Theo máy", "Theo khách hàng"
UNKNOWN_CUSTOMER = "Không rõ"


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
    write_summary(wb.create_sheet(SUMMARY_SHEET), conn, first_day, last_day, days, clean=True, unconfirmed=unconfirmed,
                  skipped=skipped)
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
    write_summary(wb.create_sheet(SUMMARY_SHEET), conn, first_day, last_day, days, clean=False)
    for day in days:
        write_day(wb.create_sheet(f"{day:%d-%m}"), conn, day, clean=False, one_page=True)
    return wb


def summary_title(first: date, last: date) -> str:
    """`BÁO CÁO SẢN XUẤT TUẦN dd/mm–dd/mm/yyyy` for a week, `... THÁNG mm/yyyy` for a whole month."""
    if first.day == 1 and last == month_of(first.year, first.month).last:
        return f"{SUMMARY_TITLES['month']} {first:%m/%Y}"
    word = f"{SUMMARY_TITLES['week']} " if (last - first).days == 6 else "BÁO CÁO SẢN XUẤT "
    return f"{word}{first:%d/%m}–{last:%d/%m/%Y}"


def write_summary(ws, conn, first: date, last: date, days: list[date], clean: bool, unconfirmed: int = 0,
                  skipped: list[date] = ()) -> None:
    """The `Tổng hợp` worksheet: cards over the period, then a table by machine and one by customer, each with a bold
    total row. Only the `days` given are counted, each through `_collect` with the same `clean` as its day worksheet."""
    found = [row for day in days for row in flat(_collect(conn, day.isoformat(), clean)[0])]
    headings = ["Máy", "Số cuộn", CARD_FILM, CARD_BAG] + [CARD_OVER] * clean
    last_column = len(headings)
    style.header_block(ws, last_column, COMPANY, "", summary_title(first, last), KIND_PRINT if clean else KIND_ALL,
                       right_width=1)
    ws["A2"].font = style.font(ws["A2"], size=14)
    if unconfirmed:
        warning = UNCONFIRMED_WARNING.format(unconfirmed)
        if skipped:
            warning += "\n" + SKIPPED_DAYS_LINE.format(", ".join(f"{day:%d/%m}" for day in skipped))
        ws.cell(row=WARNING_ROW, column=1, value=warning)
        _warning_line(ws, last_column)
    else:
        ws.row_dimensions[WARNING_ROW].height = 6
    row = style.cards(ws, WARNING_ROW + 1, last_column, card_items(found, clean))
    ws.row_dimensions[row].height = 8
    row += 1

    by_machine = {}
    for machine, layout, _customer, kg, rolls, over in found:
        _tally(by_machine.setdefault(machine, [0, 0.0, 0.0, 0]), layout, kg, rolls, over)
    machines = [m for m in (*MACHINES, UNKNOWN_MACHINE) if m in by_machine]
    row = _table(ws, row, BY_MACHINE, headings, [(m, *by_machine[m]) for m in machines], last_column, alert_unknown=True)
    row += 1
    by_customer = {}
    for _machine, layout, customer, kg, rolls, over in found:
        _tally(by_customer.setdefault(customer or UNKNOWN_CUSTOMER, [0, 0.0, 0.0, 0]), layout, kg, rolls, over)
    customers = sorted(by_customer, key=lambda c: (-by_customer[c][1], c))
    row = _table(ws, row, BY_CUSTOMER, ["Khách hàng", *headings[1:4]], [(c, *by_customer[c][:3]) for c in customers],
                 4)
    row += 1
    style.footer(ws, row, last_column, FOOTER_NOTES[clean], SIGNATURES)
    for column, width in enumerate((30, 14, 18, 18, 14)[:last_column], start=1):
        ws.column_dimensions[get_column_letter(column)].width = width
    style.print_setup(ws, one_page=True)


def _tally(into: list, layout: str, kg: float, rolls: int, over: int) -> None:
    """into = [rolls, film kg, bag kg, off-weight rolls]."""
    into[0] += rolls
    into[3] += over
    if layout == "form_a":
        into[1] += kg
    elif layout == "back":
        into[2] += kg


def _table(ws, row: int, title: str, headings, rows, last_column: int, alert_unknown: bool = False) -> int:
    """A titled table with a dark heading row, one row per entry (name, rolls, film kg, bag kg[, off-weight]) and a bold
    total row. Returns the next free row."""
    style.put(ws, row, 1, last_column, title, size=11, bold=True, color=style.ACCENT)
    ws.row_dimensions[row].height = 22
    row += 1
    style.heading_row(ws, row, headings, last_column, numeric=range(2, last_column + 1))
    row += 1
    for name, *numbers in rows:
        for column, value in enumerate((name, *numbers[:last_column - 1]), start=1):
            cell = ws.cell(row=row, column=column, value=round(value, 3) if isinstance(value, float) else value)
            cell.border = Border(left=style.BOX, right=style.BOX, top=style.BOX, bottom=style.BOX)
            cell.font = style.font(cell, bold=column == 1)
            cell.alignment = style.LEFT if column == 1 else style.RIGHT
            cell.number_format = style.KG_FORMAT if column in (3, 4) else "0"
        if alert_unknown and name == UNKNOWN_MACHINE:
            ws.cell(row=row, column=1).font = style.font(ws.cell(row=row, column=1), bold=True, color=style.ALERT)
        if last_column == 5 and numbers[3] > 0:
            ws.cell(row=row, column=5).font = style.font(ws.cell(row=row, column=5), color=style.ALERT)
        ws.row_dimensions[row].height = style.ROW_HEIGHT
        row += 1
    sums = [sum(r[1 + i] for r in rows) for i in range(last_column - 1)]
    style.total_row(ws, row, TOTAL, 1, {column: (round(total, 3) if column in (3, 4) else total,
                                                  style.KG_FORMAT if column in (3, 4) else "0")
                                         for column, total in enumerate(sums, start=2)}, last_column)
    return row + 1
