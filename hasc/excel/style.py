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
    values = {"name": FONT_NAME, "size": FONT_SIZE, "bold": current.bold, "color": current.color}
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
