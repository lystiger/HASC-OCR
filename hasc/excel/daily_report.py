"""Build the daily report "Báo cáo sản xuất ngày" (form HASC281224) for one production date.

Each shift block has one line per machine + customer + film type + product code, weighing the sum of
net_kg over the valid rows of valid photos. Pending goods, waste and the signature are left blank for
the office. A line that includes a sheet not yet Reviewed is marked `Chưa xác nhận`.

Clean mode (`clean=True`, decision 010) counts only Reviewed sheets, so no line is marked `Chưa xác nhận`, and a
line says `N cuộn lệch cân` for the rolls whose newest weight check is `over_limit`.

A row's machine is the one written in its Máy cell (form A rev 3 writes it on the first row and whenever the
machine changes), carried down the page; rows before any written machine use the machine picked at upload.

A Zalo sheet has no machine of its own: each row's Máy cell holds it (written, or the plan's, set by the worker).
Rows with no usable machine go under UNKNOWN_MACHINE, and a Zalo sheet's product details carry down within that
sheet only.
"""

from collections import defaultdict
from datetime import date
import re
from openpyxl import Workbook
from openpyxl.styles import Alignment, Border
from openpyxl.utils import get_column_letter

from hasc.db import get_photos_for_sheet, get_sheet_data, get_user_by_id, list_sheets
from hasc.excel import style
from hasc.intake import is_zalo_sheet

FORM_NO = "HASC281224"
COMPANY = "HASC (Vietnam.Co.Ltd)"  # the text on HASC's logo; the paper form carries no company name
TITLE = "BÁO CÁO SẢN XUẤT NGÀY"
KIND_PRINT = "Bản in"
KIND_ALL = "Tất cả"
FOOTER_NOTES = {True: "Số liệu từ biểu mẫu đã xác nhận", False: "Gồm cả biểu mẫu chưa xác nhận"}
SIGNATURES = ("Người lập", "Trưởng ca", "Quản đốc")
NO_ROLLS = "Không có cuộn nào"
TOTAL = "Tổng cộng"
MISSING = "—"
CARD_FILM, CARD_ROLLS, CARD_BAG, CARD_MACHINES, CARD_OVER = "Cuộn màng (kg)", "Số cuộn", "Túi (kg)", "Số máy chạy", "Lệch cân"
SHIFTS = (1, 2)
MACHINES = ("T1", "T6", "T2", "T3", "M1", "M2", "M3")
HEADINGS = (
    "Máy",
    "Khách hàng",
    "Loại hàng, Màu",
    "Mã hàng (Khổ x Dày x Gh x dài)",
    "Khối lượng (kg)",
    "Hàng chờ xử lý (kg)",
    "Số cuộn sản xuất",
    "Phế phát sinh (kg)",
    "Ghi chú",
    "Ký xác nhận",
)
COLUMN_WIDTHS = (13, 24, 22, 34, 16, 18, 10, 18, 22, 18)
UNKNOWN_MACHINE = "chưa rõ máy"
PENDING_NOTE = "Chưa xác nhận"
UNREAD_NOTE = "Có khối lượng chưa đọc được, chưa cộng"
UNCLEAR_MACHINE_NOTE = "Máy ghi không rõ: {}"
OVER_LIMIT_NOTE = "{} cuộn lệch cân"
UNCONFIRMED_WARNING = "{} biểu mẫu chưa xác nhận trên hệ thống, hãy xác nhận trước khi in"
SKIPPED_DAYS_LINE = "Ngày chưa có báo cáo đã xác nhận: {}"
WARNING_ROW = 4
NET_COLUMN = 5
ROLLS_COLUMN = 7
NOTE_COLUMN = 9
NUMBER_COLUMNS = (NET_COLUMN, 6, ROLLS_COLUMN, 8)
CARRIED_FIELDS = ("customer", "film_type", "thickness_mic", "width_mm", "length_mm")


def daily_report_filename(production_date: date, clean: bool = False, all_sheets: bool = False) -> str:
    suffix = "-ban-in" if clean else "-tat-ca" if all_sheets else ""
    return f"HASC_BaoCaoNgay_{production_date.isoformat()}{suffix}.xlsx"


def _text(cells: dict, field: str) -> str:
    value = cells.get(field, {}).get("value")
    return "" if value is None else str(value)


def _number(text: str) -> float | None:
    try:
        return float(text.replace(",", ".")) if text else None
    except ValueError:
        return None


def _written_machine(cells: dict) -> str:
    """The Máy cell as written, normalised so " t 6 " reads as T6."""
    return re.sub(r"[\s.\-]", "", _text(cells, "machine")).upper()


def _from_valid_photos(cells: dict, valid_photo_ids: set[int]) -> bool:
    sources = {cell.get("source_photo_id") for cell in cells.values() if cell.get("source_photo_id") is not None}
    return sources <= valid_photo_ids


def _over_limit_rows(conn, sheet_id: int) -> set[int]:
    """Ids of the sheet's rows whose newest weight check is `over_limit` (an older check is history)."""
    found = conn.execute(
        """SELECT c.row_id FROM weight_checks c
           WHERE c.sheet_id = ? AND c.status = 'over_limit'
             AND c.id = (SELECT MAX(id) FROM weight_checks WHERE row_id = c.row_id)""",
        (sheet_id,),
    )
    return {row[0] for row in found}


def _collect(conn, production_date: str, clean: bool = False):
    """Return (lines, leaders). lines maps (shift, machine) to {(layout, customer, film_type, code): totals};
    leaders maps each shift to the ids of the users who uploaded its valid photos, first upload first.
    With `clean` only Reviewed sheets count."""
    lines = defaultdict(dict)
    leaders = defaultdict(list)
    carried_by_section = {}
    for sheet in sorted(list_sheets(conn, production_date=production_date), key=lambda s: (s["shift"], s["machine"], s["page_no"])):
        zalo = is_zalo_sheet(sheet)
        if not zalo and sheet["machine"] not in MACHINES:
            continue
        if clean and sheet["status"] != "reviewed":
            continue
        over_limit = _over_limit_rows(conn, sheet["id"]) if clean else set()
        photos = [photo for photo in get_photos_for_sheet(conn, sheet["id"]) if not photo["invalid"]]
        valid_photo_ids = {photo["id"] for photo in photos}
        for photo in photos:
            if photo["uploaded_by"] is not None and photo["uploaded_by"] not in leaders[sheet["shift"]]:
                leaders[sheet["shift"]].append(photo["uploaded_by"])
        layout = sheet["layout"] or "form_a"
        machine = sheet["machine"]
        # Product details carry down by the machine picked at upload, so a row that only writes a new Máy
        # keeps the product above it.
        section_key = ("zalo", sheet["id"]) if zalo else (sheet["shift"], sheet["machine"], layout)
        carried = carried_by_section.setdefault(section_key, {})
        for row in get_sheet_data(conn, sheet["id"]):
            cells = row["cells"]
            if not _from_valid_photos(cells, valid_photo_ids):
                continue
            written = _written_machine(cells)
            if zalo:
                machine = written if written in MACHINES else UNKNOWN_MACHINE
            elif written in MACHINES:
                machine = written
            section = lines[(sheet["shift"], machine)]
            for field in CARRIED_FIELDS:
                val = cells.get(field, {}).get("value")
                if val is not None and str(val).strip():
                    carried[field] = str(val).strip()
                elif field in carried:
                    cells[field] = {"value": carried[field]}
            thickness, width = _text(cells, "thickness_mic"), _text(cells, "width_mm")
            if layout == "back":
                code = f"{thickness}mic x R{width}"
            else:
                code = f"{thickness}x{width}x{_text(cells, 'length_mm')}"
            key = (layout, _text(cells, "customer"), _text(cells, "film_type"), code)
            line = section.setdefault(key, {"net": 0.0, "rolls": 0, "unconfirmed": False, "unread": False,
                                            "unclear_machines": [], "zalo": False, "over_limit": 0})
            line["zalo"] = line["zalo"] or zalo
            as_written = _text(cells, "machine").strip()
            if written and written not in MACHINES and as_written not in line["unclear_machines"]:
                line["unclear_machines"].append(as_written)
            net = _number(_text(cells, "net_kg"))
            line["net"] += net or 0
            unreadable = cells.get("net_kg", {}).get("flag") == "unreadable"
            line["unread"] = line["unread"] or unreadable or (net is None and bool(_text(cells, "net_kg")))
            line["rolls"] += 1
            line["over_limit"] += row["id"] in over_limit
            line["unconfirmed"] = line["unconfirmed"] or sheet["status"] != "reviewed"
    return lines, leaders


def build_daily_report(conn, production_date: date, clean: bool = False) -> Workbook:
    wb = Workbook()
    ws = wb.active
    ws.title = "Báo cáo"
    write_day(ws, conn, production_date, clean=clean)
    return wb


def flat(lines):
    """Every counted line as (machine, layout, customer, kg, rolls, over_limit)."""
    for (_shift, machine), section in lines.items():
        for (layout, customer, _film, _code), line in section.items():
            yield machine, layout, customer.strip(), line["net"], line["rolls"], line["over_limit"]


def card_items(found, clean: bool) -> list[tuple]:
    """The total cards of a day or a period, from `flat` rows: (label, value, number format, alert). The bag card shows
    only when there are bags; the off-weight card only where it is computed (clean)."""
    found = list(found)
    film = round(sum(kg for _, layout, _, kg, _, _ in found if layout == "form_a"), 3)
    bags = round(sum(kg for _, layout, _, kg, _, _ in found if layout == "back"), 3)
    off = sum(over for *_, over in found)
    machines = {machine for machine, *_ in found} - {UNKNOWN_MACHINE}
    items = [(CARD_FILM, film, style.KG_FORMAT, False), (CARD_ROLLS, sum(n for *_, n, _ in found), "0", False)]
    if bags > 0:
        items.append((CARD_BAG, bags, style.KG_FORMAT, False))
    items.append((CARD_MACHINES, len(machines), "0", False))
    if clean:
        items.append((CARD_OVER, off, "0", off > 0))
    return items


def write_day(ws, conn, production_date: date, clean: bool = False, unconfirmed: int = 0, one_page: bool = True,
              skipped: list[date] = ()) -> None:
    """Fill `ws` with the day's report. Download type: `clean` is the bản in (every machine listed, room to write by hand,
    a signature column, confirmed sheets only), otherwise tất cả (machines without a roll left out, no signature column).
    `unconfirmed` (the book) adds the warning line under the title, and `skipped` (days of the period with no worksheet
    because nothing on them is confirmed) a second line in the same cell; a skipped day always has a waiting sheet, so it
    never comes without the warning. `one_page` fits the sheet to one A4 page, wide and tall."""
    lines, leaders = _collect(conn, production_date.isoformat(), clean)
    headings = HEADINGS if clean else HEADINGS[:-1]
    last_column = len(headings)
    style.header_block(ws, last_column, COMPANY, f"No: {FORM_NO}", f"{TITLE} {production_date.strftime('%d/%m/%Y')}",
                       KIND_PRINT if clean else KIND_ALL)
    if unconfirmed:
        warning = UNCONFIRMED_WARNING.format(unconfirmed)
        if skipped:
            warning += "\n" + SKIPPED_DAYS_LINE.format(", ".join(f"{day:%d/%m}" for day in skipped))
        ws.cell(row=WARNING_ROW, column=1, value=warning)
        _warning_line(ws, last_column)
    else:
        ws.row_dimensions[WARNING_ROW].height = 6
    row = style.cards(ws, WARNING_ROW + 1, last_column, card_items(flat(lines), clean))
    ws.row_dimensions[row].height = 8
    row += 1

    for shift in SHIFTS:
        names = ", ".join(get_user_by_id(conn, user_id)["username"] for user_id in leaders[shift])
        style.put(ws, row, 1, 3, f"Ca sản xuất: {shift}", size=11, bold=True, color=style.ACCENT)
        style.put(ws, row, 4, last_column, f"Trưởng ca: {names}", size=10, bold=True, color=style.ACCENT, align=style.RIGHT)
        ws.row_dimensions[row].height = 22
        row += 1
        style.heading_row(ws, row, headings, last_column, numeric=NUMBER_COLUMNS)
        row += 1
        first_line = row
        kg = rolls = 0
        shown = [m for m in MACHINES if clean or lines.get((shift, m))] + [UNKNOWN_MACHINE] * bool(lines.get((shift, UNKNOWN_MACHINE)))
        if not shown:
            style.put(ws, row, 1, last_column, NO_ROLLS, italic=True, color=style.GREY, align=style.CENTRE)
            _lines_look(ws, row, row, last_column)
            row += 1
        for machine in shown:
            section = lines.get((shift, machine))
            if not section:
                ws.cell(row=row, column=1, value=machine)
                _line_look(ws, row, last_column, None)
                ws.row_dimensions[row].height = 24
                row += 1
                continue
            for key in sorted(section, key=lambda k: (k[0] != "form_a", k[1], k[2], k[3])):
                line = section[key]
                notes = [PENDING_NOTE] * line["unconfirmed"] + [UNREAD_NOTE] * line["unread"]
                notes += [UNCLEAR_MACHINE_NOTE.format(value) for value in line["unclear_machines"]]
                notes += [OVER_LIMIT_NOTE.format(line["over_limit"])] * bool(line["over_limit"])
                note = "; ".join(notes) or None
                values = [machine, key[1] or MISSING, key[2] or MISSING, key[3], round(line["net"], 3), None, line["rolls"],
                          None, note]
                for column, value in enumerate(values, start=1):
                    ws.cell(row=row, column=column, value=value)
                alert = machine == UNKNOWN_MACHINE or line["unclear_machines"] or line["over_limit"] or line["unread"]
                _line_look(ws, row, last_column, "alert" if alert else "grey" if line["unconfirmed"] else None)
                note_lines = max(1, -(-len(note or "") // (COLUMN_WIDTHS[NOTE_COLUMN - 1] - 2)))
                ws.row_dimensions[row].height = style.ROW_HEIGHT * note_lines
                kg += line["net"]
                rolls += line["rolls"]
                row += 1
        _group_ends(ws, first_line, row - 1, last_column)
        style.total_row(ws, row, TOTAL, NET_COLUMN - 1,
                        {NET_COLUMN: (round(kg, 3), style.KG_FORMAT), ROLLS_COLUMN: (rolls, "0")}, last_column)
        row += 2

    style.footer(ws, row, last_column, FOOTER_NOTES[clean], SIGNATURES)
    for index, width in enumerate(COLUMN_WIDTHS[:last_column], start=1):
        ws.column_dimensions[get_column_letter(index)].width = width
    style.print_setup(ws, one_page=one_page)


def _line_look(ws, row: int, last_column: int, tone) -> None:
    """One line of a table: thin lines, the machine in bold, numbers on the right, red for an alert, grey for pending.
    No fill: a data cell only ever gets a fill for a flag (spec section 6)."""
    for column in range(1, last_column + 1):
        cell = ws.cell(row=row, column=column)
        cell.border = Border(left=style.BOX, right=style.BOX, top=style.BOX, bottom=style.BOX)
        cell.font = style.font(cell, bold=column == 1)
        cell.alignment = style.RIGHT if column in NUMBER_COLUMNS else style.LEFT
    ws.cell(row=row, column=NET_COLUMN).number_format = style.KG_FORMAT
    ws.cell(row=row, column=ROLLS_COLUMN).number_format = "0"
    note, machine = ws.cell(row=row, column=NOTE_COLUMN), ws.cell(row=row, column=1)
    if tone == "alert" and note.value:
        note.font = style.font(note, color=style.ALERT)
    elif tone == "grey":
        note.font = style.font(note, color=style.GREY)
    if machine.value == UNKNOWN_MACHINE:
        machine.font = style.font(machine, color=style.ALERT)


def _lines_look(ws, first: int, last: int, last_column: int) -> None:
    for row in range(first, last + 1):
        for column in range(1, last_column + 1):
            ws.cell(row=row, column=column).border = Border(left=style.BOX, right=style.BOX, top=style.BOX, bottom=style.BOX)


def _group_ends(ws, first: int, last: int, last_column: int) -> None:
    """A darker line under the last line of each machine, so its lines read as one group."""
    for row in range(first, last + 1):
        below = ws.cell(row=row + 1, column=1).value
        if row == last or (below and below != ws.cell(row=row, column=1).value):
            for column in range(1, last_column + 1):
                cell = ws.cell(row=row, column=column)
                cell.border = Border(left=cell.border.left, right=cell.border.right, top=cell.border.top, bottom=style.MEDIUM)


def _warning_line(ws, last_column: int) -> None:
    ws.merge_cells(start_row=WARNING_ROW, start_column=1, end_row=WARNING_ROW, end_column=last_column)
    cell = ws.cell(row=WARNING_ROW, column=1)
    cell.font = style.font(cell, bold=True, color=style.ALERT)
    lines = str(cell.value).count("\n") + 1
    cell.alignment = Alignment(vertical="center", wrap_text=lines > 1)
    ws.row_dimensions[WARNING_ROW].height = 20 * lines
