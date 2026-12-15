"""Print proof for the book (spec v2.1.2 acceptance 7): one real-sized day, on its A4 page, as a PDF.

    python scripts/book_print_proof.py <output folder>

LibreOffice is not in the sandbox image, so the worksheet is drawn as HTML from its own cells (values, fills, borders,
merges, column widths, row heights) and printed by Chromium on the page the worksheet asks for: A4, its orientation and
its margins, zoomed to the size Excel's "fit to 1 page wide by 1 tall" gives (the smaller of the width and height
ratios, measured in the browser). This is a stand-in for Excel's own print, not the same program. The page count and the
zoom are printed. Writes book-day.xlsx (git-ignored), book-day.html, book-day.pdf and book-day-page.png (page 1 of the PDF at 110 dpi).
"""
import html
import subprocess
import sys
import tempfile
from datetime import date
from pathlib import Path

sys.path.insert(0, ".")
from openpyxl.utils import get_column_letter  # noqa: E402

from hasc.db import get_connection, create_user  # noqa: E402
from hasc.excel import style  # noqa: E402
from hasc.excel.book import build_book  # noqa: E402
from tests.test_book import Days  # noqa: E402

DAY = date(2026, 12, 14)

# (shift, machine, customer, film, thickness, width, length, rolls, kg per roll)
LINES = [
    (1, "T1", "Song Sao", "PE", 40, 500, 1500, 9, 86.4), (1, "T1", "Việt Thắng", "GT", 35, 450, 1200, 6, 72.1),
    (1, "T1", "Tân Phú", "PE", 30, 600, 1000, 12, 64.8), (1, "T1", "Hoàng Gia", "PE", 25, 380, 1800, 5, 55.2),
    (1, "T1", "Nam Á", "LDPE", 50, 700, 900, 7, 91.0), (1, "T6", "Song Sao", "PE", 40, 500, 1500, 10, 86.0),
    (1, "T6", "An Phát", "GT", 30, 550, 1100, 8, 60.3), (1, "T2", "Đại Dương", "PE", 45, 520, 1400, 6, 78.9),
    (1, "T2", "Phú Mỹ", "PE", 30, 480, 1300, 9, 52.5), (1, "T3", "Bình Minh", "TX", 30, 400, 1000, 4, 40.0),
    (1, "T3", "Song Sao", "PE", 38, 460, 1250, 6, 58.7), (1, "M1", "Kim Long", "PE", 35, 420, 1600, 5, 66.4),
    (1, "M1", "Hoàng Gia", "GT", 40, 500, 1500, 3, 83.0), (1, "M2", "Tân Phú", "PE", 30, 620, 1000, 7, 62.2),
    (2, "T1", "Việt Thắng", "GT", 35, 450, 1200, 8, 72.0), (2, "T1", "Song Sao", "PE", 40, 500, 1500, 11, 86.2),
    (2, "T1", "Nam Á", "LDPE", 50, 700, 900, 6, 90.8), (2, "T6", "An Phát", "GT", 30, 550, 1100, 9, 60.0),
    (2, "T6", "Song Sao", "PE", 40, 500, 1500, 7, 85.9), (2, "T2", "Đại Dương", "PE", 45, 520, 1400, 5, 79.2),
    (2, "T2", "Phú Mỹ", "PE", 30, 480, 1300, 8, 52.8), (2, "T2", "Kim Long", "PE", 35, 420, 1600, 4, 66.0),
    (2, "T3", "Bình Minh", "TX", 30, 400, 1000, 5, 40.4), (2, "M1", "Hoàng Gia", "PE", 25, 380, 1800, 6, 55.0),
    (2, "M2", "Tân Phú", "PE", 30, 620, 1000, 4, 62.0), (2, "M3", "Kim Long", "PE", 35, 420, 1600, 3, 66.1),
]
OVER_LIMIT = {("T1", "Song Sao", 1): 2, ("T6", "An Phát", 1): 1, ("T1", "Song Sao", 2): 3, ("M1", "Hoàng Gia", 2): 1}


class Fixture(Days):
    def addCleanup(self, function, *args):
        pass


def seed(conn_path):
    fx = Fixture()
    fx.open_database(conn_path)
    for shift, machine, customer, film, thickness, width, length, rolls, kg in LINES:
        sheet, photo = fx.sheet(DAY, machine=machine, shift=shift, page_no=len(fx.conn.execute("SELECT id FROM sheets").fetchall()) + 1)
        for index in range(rolls):
            row = fx.roll(sheet, photo, round(kg + (index % 3) * 0.2, 1), customer=customer, length=length)
            for field, value in (("film_type", film), ("thickness_mic", thickness), ("width_mm", width)):
                fx.conn.execute("UPDATE cells SET value = ? WHERE row_id = ? AND field = ?", (str(value), row, field))
            if index < OVER_LIMIT.get((machine, customer, shift), 0):
                fx.check(row, "over_limit")
    waiting, photo = fx.sheet(date(2026, 12, 15), status="needs_review")
    fx.roll(waiting, photo, 70)
    fx.conn.commit()
    return fx.conn


def cell_css(cell, ws):
    parts = []
    fill = cell.fill.start_color.rgb if cell.fill.fill_type else None
    if fill:
        parts.append(f"background:#{fill[-6:]}")
    font = cell.font
    parts.append(f"font-size:{font.size or 10}pt")
    if font.bold:
        parts.append("font-weight:700")
    if font.color is not None and font.color.rgb and isinstance(font.color.rgb, str):
        parts.append(f"color:#{font.color.rgb[-6:]}")
    horizontal = cell.alignment.horizontal or ("right" if isinstance(cell.value, (int, float)) else "left")
    parts.append(f"text-align:{horizontal}")
    parts.append(f"vertical-align:{ {'center': 'middle', 'top': 'top'}.get(cell.alignment.vertical, 'bottom') }")
    parts.append("white-space:normal;overflow-wrap:anywhere" if cell.alignment.wrap_text else "white-space:nowrap")
    if cell.alignment.indent:
        parts.append(f"padding-left:{cell.alignment.indent * 3 + 2}pt")
    for side in ("left", "right", "top", "bottom"):
        edge = getattr(cell.border, side)
        if edge.style:
            width = {"thin": 0.75, "medium": 1.5}.get(edge.style, 0.75)
            color = edge.color.rgb[-6:] if edge.color is not None and isinstance(edge.color.rgb, str) else "000000"
            parts.append(f"border-{side}:{width}pt solid #{color}")
    return ";".join(parts)


def text_of(cell):
    value = cell.value
    if value is None:
        return ""
    if isinstance(value, (int, float)):
        if cell.number_format == "#,##0.0":
            return f"{value:,.1f}"
        return f"{value:g}"
    return html.escape(str(value))


def worksheet_html(ws) -> str:
    merged = {}
    covered = set()
    for rng in ws.merged_cells.ranges:
        merged[(rng.min_row, rng.min_col)] = (rng.max_row - rng.min_row + 1, rng.max_col - rng.min_col + 1)
        covered |= {(r, c) for r in range(rng.min_row, rng.max_row + 1) for c in range(rng.min_col, rng.max_col + 1)} - {(rng.min_row, rng.min_col)}
    cols = "".join(f'<col style="width:{((ws.column_dimensions[get_column_letter(c)].width or 8.43) * 7 + 5) * 0.75:.2f}pt">'
                   for c in range(1, ws.max_column + 1))
    rows = []
    for r in range(1, ws.max_row + 1):
        height = ws.row_dimensions[r].height or style.DEFAULT_ROW_POINTS
        cells = []
        for c in range(1, ws.max_column + 1):
            if (r, c) in covered:
                continue
            cell = ws.cell(r, c)
            span_r, span_c = merged.get((r, c), (1, 1))
            cells.append(f'<td rowspan="{span_r}" colspan="{span_c}" style="{cell_css(cell, ws)}">{text_of(cell)}</td>')
        rows.append(f'<tr style="height:{height}pt">{"".join(cells)}</tr>')
    return f'<table><colgroup>{cols}</colgroup>{"".join(rows)}</table>'


def page_html(ws) -> str:
    landscape = ws.page_setup.orientation == "landscape"
    margins = ws.page_margins
    return f"""<!doctype html><html lang="vi"><meta charset="utf-8"><style>
@page {{ size: A4 {'landscape' if landscape else 'portrait'}; margin: {margins.top}in {margins.right}in {margins.bottom}in {margins.left}in; }}
html, body {{ margin: 0; padding: 0; }}
body {{ font-family: Arial, "Liberation Sans", sans-serif; font-size: 10pt; }}
#stage {{ position: relative; }}
#fit {{ position: absolute; top: 0; left: 0; width: max-content; transform-origin: 0 0; }}
table {{ border-collapse: collapse; table-layout: fixed; }}
td {{ padding: 0 2pt; overflow: hidden; box-sizing: border-box; font-family: Arial, "Liberation Sans", sans-serif; }}
</style><body><div id="stage"><div id="fit">{worksheet_html(ws)}</div></div></body></html>"""


def main(out: Path):
    out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        conn = seed(Path(tmp) / "hasc.db")
        book = build_book(conn, date(2026, 12, 1), date(2026, 12, 31))
        conn.close()
    ws = book["14-12"]
    book.save(out / "book-day.xlsx")
    page = page_html(ws)
    (out / "book-day.html").write_text(page, encoding="utf-8")
    est = {o: style.fit_scale(ws, o) for o in ("portrait", "landscape")}
    print(f"sheet {ws.title}: {ws.max_row} rows, orientation {ws.page_setup.orientation}, "
          f"fit {ws.page_setup.fitToWidth}x{ws.page_setup.fitToHeight}, estimated zoom {est}")
    print(subprocess.run(["node", "scripts/book_print_pdf.js", str(out / "book-day.html"), str(out / "book-day.pdf"),
                          ws.page_setup.orientation, str(ws.page_margins.left), str(ws.page_margins.right),
                          str(ws.page_margins.top), str(ws.page_margins.bottom)],
                         check=True, capture_output=True, text=True).stdout.strip())
    import pymupdf  # only this script needs it: pip install pymupdf
    pdf = pymupdf.open(out / "book-day.pdf")
    pdf[0].get_pixmap(dpi=110).save(out / "book-day-page.png")
    print(f"{len(pdf)} page(s) in book-day.pdf, {pdf[0].rect.width:.0f} x {pdf[0].rect.height:.0f} pt")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
