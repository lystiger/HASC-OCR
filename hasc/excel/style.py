"""Shared look of the .xlsx files: one font, framed tables, a shaded heading, A4 landscape on one page wide.

Styling never changes a value or a flag colour. Data cells are only ever filled for a flag (spec section 6);
headings get a light blue tint, kept clear of the flag yellow, red and grey.
"""

from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.page import PageMargins

FONT_NAME = "Arial"
FONT_SIZE = 10
ACCENT = "516572"  # the website's slate accent
HEADING_FILL = PatternFill(fill_type="solid", start_color="DDEBF7", end_color="DDEBF7")
BAND_FILL = PatternFill(fill_type="solid", start_color=ACCENT, end_color=ACCENT)
THIN = Side(style="thin", color="A6A6A6")
MEDIUM = Side(style="medium", color=ACCENT)
GRID = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)
CENTRE = Alignment(horizontal="center", vertical="center", wrap_text=True)
MIDDLE = Alignment(vertical="center", wrap_text=True, indent=1)
ROW_HEIGHT = 18
KG_FORMAT = "#,##0.0"


def font(cell, **changes) -> Font:
    """The cell's font in the house face, keeping its colour and weight unless changed."""
    current = cell.font
    values = {"name": FONT_NAME, "size": FONT_SIZE, "bold": current.bold, "italic": current.italic, "color": current.color}
    values.update(changes)
    return Font(**values)


def use_house_font(ws) -> None:
    for row in ws.iter_rows():
        for cell in row:
            if cell.font.name != FONT_NAME or cell.font.size != FONT_SIZE:
                cell.font = font(cell, size=cell.font.size if cell.font.size and cell.font.size > FONT_SIZE + 1 else FONT_SIZE)


def frame(ws, min_row: int, max_row: int, max_col: int, min_col: int = 1) -> None:
    for row in ws.iter_rows(min_row=min_row, max_row=max_row, min_col=min_col, max_col=max_col):
        for cell in row:
            cell.border = GRID


def shade_heading(ws, min_row: int, max_row: int, max_col: int, min_col: int = 1) -> None:
    for row in ws.iter_rows(min_row=min_row, max_row=max_row, min_col=min_col, max_col=max_col):
        for cell in row:
            cell.fill = HEADING_FILL
            cell.font = font(cell, bold=True, color=ACCENT)
            cell.alignment = CENTRE
            cell.border = GRID


MARGINS = dict(left=0.4, right=0.4, top=0.5, bottom=0.5)  # inches
A4_POINTS = (595.3, 841.9)  # portrait width, height
DEFAULT_ROW_POINTS = 15


def content_points(ws) -> tuple[float, float]:
    """The sheet's printed width and height in points: a column of w characters is 7 w + 5 pixels, a pixel 0.75 pt."""
    width = sum(((ws.column_dimensions[get_column_letter(c)].width or 8.43) * 7 + 5) * 0.75 for c in range(1, ws.max_column + 1))
    height = sum(ws.row_dimensions[r].height or DEFAULT_ROW_POINTS for r in range(1, ws.max_row + 1))
    return width, height


def fit_scale(ws, orientation: str) -> float:
    """The zoom Excel's fit-to-one-page gives the sheet on A4 in that orientation (1 is full size)."""
    page_w, page_h = A4_POINTS if orientation == "portrait" else A4_POINTS[::-1]
    avail_w = page_w - (MARGINS["left"] + MARGINS["right"]) * 72
    avail_h = page_h - (MARGINS["top"] + MARGINS["bottom"]) * 72
    width, height = content_points(ws)
    return min(1.0, avail_w / width, avail_h / height)


def print_setup(ws, title_rows: str | None = None, one_page: bool = False) -> None:
    """A4 landscape, fitted to one page wide, headings repeated on every printed page. `one_page` also fits one page
    tall, turning to portrait when a long day prints larger that way."""
    ws.page_setup.orientation = "landscape"
    if one_page and fit_scale(ws, "portrait") > fit_scale(ws, "landscape"):
        ws.page_setup.orientation = "portrait"
    ws.page_setup.paperSize = ws.PAPERSIZE_A4
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 1 if one_page else 0
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.page_margins = PageMargins(**MARGINS)
    ws.print_options.horizontalCentered = True
    if title_rows:
        ws.print_title_rows = title_rows
    ws.sheet_view.showGridLines = False


# The report look (v2.1.5): company line, big title, cards, dark heading rows, bold totals, footer and signatures.
# Data cells never get a fill; the dark heading row is the only filled row of a table.
ALERT = "C00000"  # red text for what needs a person, never a fill
GREY = "6B6B6B"
WHITE = "FFFFFF"
RULE = Side(style="thin", color="D9D9D9")
BOX = Side(style="thin", color="BFBFBF")
RIGHT = Alignment(horizontal="right", vertical="center", wrap_text=True)
LEFT = Alignment(horizontal="left", vertical="center", wrap_text=True, indent=1)
SIGNATURE_CAPTION = "(Ký, ghi rõ họ tên)"


def spans(first: int, last: int, parts: int) -> list[tuple[int, int]]:
    """Split columns first..last into `parts` neighbouring runs, the wider runs first."""
    base, extra = divmod(last - first + 1, parts)
    runs, start = [], first
    for index in range(parts):
        end = start + base + (index < extra) - 1
        runs.append((start, end))
        start = end + 1
    return runs


def put(ws, row: int, first: int, last: int, value=None, **look) -> None:
    """Write `value` in the merged run first..last of `row` with the house font and `look` (size, bold, color, align)."""
    if last > first:
        ws.merge_cells(start_row=row, start_column=first, end_row=row, end_column=last)
    cell = ws.cell(row=row, column=first, value=value)
    cell.font = font(cell, size=look.get("size", FONT_SIZE), bold=look.get("bold", False), color=look.get("color"),
                     italic=look.get("italic", False))
    cell.alignment = look.get("align", LEFT)
    if "number_format" in look:
        cell.number_format = look["number_format"]


def box(ws, first_row: int, first: int, last_row: int, last: int, side=BOX) -> None:
    """A rectangle around the cells; merged runs inside keep their own edges."""
    for row in range(first_row, last_row + 1):
        for column in range(first, last + 1):
            cell = ws.cell(row=row, column=column)
            cell.border = Border(left=side if column == first else cell.border.left,
                                 right=side if column == last else cell.border.right,
                                 top=side if row == first_row else cell.border.top,
                                 bottom=side if row == last_row else cell.border.bottom)


def header_block(ws, last_column: int, company: str, form_no: str, title: str, kind: str, right_width: int = 2) -> None:
    """Rows 1-3: company line and form number, the big title and the download type, then a heavy rule."""
    left_end = last_column - right_width
    put(ws, 1, 1, left_end, company, size=9, bold=True, color=GREY)
    put(ws, 1, left_end + 1, last_column, form_no, size=9, color=GREY, align=RIGHT)
    put(ws, 2, 1, left_end, title, size=16, bold=True, color=ACCENT)
    put(ws, 2, left_end + 1, last_column, kind, size=11, bold=True, color=ACCENT, align=RIGHT)
    ws.row_dimensions[1].height = 16
    ws.row_dimensions[2].height = 30
    ws.row_dimensions[3].height = 6
    for column in range(1, last_column + 1):
        ws.cell(row=3, column=column).border = Border(top=MEDIUM)


def cards(ws, row: int, last_column: int, items) -> int:
    """A strip of total cards over two rows (label, number). Items are (label, value, number_format, alert).
    Returns the next free row."""
    for (first, last), (label, value, number_format, alert) in zip(spans(1, last_column, len(items)), items):
        put(ws, row, first, last, label, size=9, color=GREY)
        put(ws, row + 1, first, last, value, size=14, bold=True, color=ALERT if alert else ACCENT,
            number_format=number_format)
        box(ws, row, first, row + 1, last)
    ws.row_dimensions[row].height = 16
    ws.row_dimensions[row + 1].height = 26
    return row + 2


def heading_row(ws, row: int, headings, last_column: int, numeric=()) -> None:
    """The dark heading row of a table: white bold text on the slate accent."""
    for column, text in enumerate(headings, start=1):
        cell = ws.cell(row=row, column=column, value=text)
        cell.fill = BAND_FILL
        cell.font = font(cell, bold=True, color=WHITE)
        cell.alignment = Alignment(horizontal="right" if column in numeric else "center", vertical="center", wrap_text=True)
        cell.border = GRID
    ws.row_dimensions[row].height = 32


def total_row(ws, row: int, label: str, label_end: int, values: dict, last_column: int) -> None:
    """A bold total row: the label over columns 1..label_end, numbers by column as (value, number_format)."""
    put(ws, row, 1, label_end, label, bold=True, color=ACCENT)
    for column in range(1, last_column + 1):
        cell = ws.cell(row=row, column=column)
        cell.border = Border(left=THIN, right=THIN, top=MEDIUM, bottom=MEDIUM)
        if column in values:
            cell.value, cell.number_format = values[column]
            cell.font = font(cell, bold=True, color=ACCENT)
            cell.alignment = RIGHT
    ws.row_dimensions[row].height = ROW_HEIGHT + 2


def footer(ws, row: int, last_column: int, note: str, roles) -> int:
    """A note line, then one box per signing role (label, room to sign, caption). Returns the next free row."""
    put(ws, row, 1, last_column, note, size=9, italic=True, color=GREY)
    top = row + 2
    for (first, last), role in zip(spans(1, last_column, len(roles)), roles):
        put(ws, top, first, last, role, bold=True, color=ACCENT, align=CENTRE)
        put(ws, top + 1, first, last)
        put(ws, top + 2, first, last, SIGNATURE_CAPTION, size=8, color=GREY, align=CENTRE)
        box(ws, top, first, top + 2, last)
    ws.row_dimensions[top].height = 20
    ws.row_dimensions[top + 1].height = 44
    ws.row_dimensions[top + 2].height = 16
    return top + 3
