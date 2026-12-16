"""A rough picture of every worksheet of an .xlsx, one A4 page each, drawn from its cells in Chromium.

    PYTHONPATH=. python scripts/report_preview.py <file.xlsx>... [--out folder]

This is NOT a LibreOffice or Excel render: it only reads widths, heights, merges, fonts, fills, borders and the
fit-to-page setup with openpyxl and lays them out in HTML, so it shows layout, overflow and cut text early. Whether a
sheet really prints on one page is proved by `soffice --headless --convert-to pdf` on a machine that has it. Needs
`playwright` for Node (NODE_PATH from `npm root -g`).
"""
import argparse
import html
import os
from pathlib import Path
import subprocess

from openpyxl import load_workbook
from openpyxl.utils import get_column_letter

from hasc.excel import style

PX_PER_POINT = 96 / 72
A4_PX = (794, 1123)  # portrait, at 96 dpi
BORDER_PX = {"thin": 1, "medium": 2, "thick": 3, "hair": 1}
SHOT = """
const { chromium } = require("playwright");
(async () => {
  const [file, out] = process.argv.slice(2);
  const browser = await chromium.launch();
  const page = await browser.newPage({ deviceScaleFactor: 2 });
  await page.goto("file://" + file);
  const pages = await page.$$(".page");
  for (let i = 0; i < pages.length; i++) await pages[i].screenshot({ path: `${out}-${String(i + 1).padStart(2, "0")}.png` });
  await browser.close();
})();
"""
STYLE = ("<!doctype html><meta charset=utf-8><style>body{margin:0;background:#888}.page{position:relative;background:#fff;"
         "margin:0 0 12px;overflow:hidden}.note{position:absolute;right:6px;bottom:2px;font:10px sans-serif;color:#999}"
         "td{padding-top:0;padding-bottom:0}</style>")


def edge(side):
    if side is None or side.style is None:
        return "none"
    colour = side.color.rgb[-6:] if side.color is not None and isinstance(side.color.rgb, str) else "000000"
    return f"{BORDER_PX.get(side.style, 1)}px solid #{colour}"


def text_of(cell):
    value = cell.value
    if isinstance(value, float | int) and not isinstance(value, bool):
        return f"{value:,.1f}" if cell.number_format == style.KG_FORMAT else f"{value:g}"
    return "" if value is None else str(value)


def sheet_html(ws) -> str:
    covered, spans = set(), {}
    for merged in ws.merged_cells.ranges:
        spans[(merged.min_row, merged.min_col)] = (merged.max_row - merged.min_row + 1, merged.max_col - merged.min_col + 1)
        covered |= {(r, c) for r in range(merged.min_row, merged.max_row + 1) for c in range(merged.min_col, merged.max_col + 1)}
        covered.discard((merged.min_row, merged.min_col))
    widths = [((ws.column_dimensions[get_column_letter(c)].width or 8.43) * 7 + 5) for c in range(1, ws.max_column + 1)]
    heights = [(ws.row_dimensions[r].height or style.DEFAULT_ROW_POINTS) * PX_PER_POINT for r in range(1, ws.max_row + 1)]
    rows = []
    for r in range(1, ws.max_row + 1):
        cells = []
        for c in range(1, ws.max_column + 1):
            if (r, c) in covered:
                continue
            cell = ws.cell(r, c)
            rs, cs = spans.get((r, c), (1, 1))
            rgb = cell.font.color.rgb if cell.font.color is not None else None
            colour = rgb[-6:] if isinstance(rgb, str) else "000000"
            fill = f"background:#{cell.fill.start_color.rgb[-6:]};" if cell.fill.fill_type else ""
            al = cell.alignment
            justify = {"center": "center", "right": "right"}.get(al.horizontal, "left")
            valign = {"center": "middle", "top": "top"}.get(al.vertical, "bottom")
            css = (f"font:{'bold ' if cell.font.bold else ''}{'italic ' if cell.font.italic else ''}"
                   f"{(cell.font.size or 10) * PX_PER_POINT:.1f}px {cell.font.name or 'Arial'},Helvetica,sans-serif;"
                   f"color:#{colour};{fill}text-align:{justify};vertical-align:{valign};"
                   f"white-space:{'normal' if al.wrap_text else 'nowrap'};padding-left:{(al.indent or 0) * 6 + 2}px;"
                   f"padding-right:2px;overflow:hidden;border-left:{edge(cell.border.left)};"
                   f"border-right:{edge(cell.border.right)};border-top:{edge(cell.border.top)};"
                   f"border-bottom:{edge(cell.border.bottom)};")
            text = html.escape(text_of(cell)).replace("\n", "<br>")
            cells.append(f'<td rowspan="{rs}" colspan="{cs}" style="{css}">{text}</td>')
        rows.append(f'<tr style="height:{heights[r - 1]:.1f}px">{"".join(cells)}</tr>')
    width, height = sum(widths), sum(heights)
    portrait = ws.page_setup.orientation == "portrait"
    page_w, page_h = A4_PX if portrait else A4_PX[::-1]
    margin_x, margin_y = style.MARGINS["left"] * 96, style.MARGINS["top"] * 96
    scale = min(1.0, (page_w - 2 * margin_x) / width, (page_h - 2 * margin_y) / height)
    left = (page_w - width * scale) / 2
    cols = "".join(f'<col style="width:{w:.1f}px">' for w in widths)
    return (f'<div class="page" style="width:{page_w}px;height:{page_h}px">'
            f'<div style="position:absolute;left:{left:.1f}px;top:{margin_y}px;transform-origin:0 0;'
            f'transform:scale({scale:.4f})"><table style="border-collapse:collapse;table-layout:fixed;'
            f'width:{width:.1f}px">{cols}{"".join(rows)}</table></div>'
            f'<div class="note">{html.escape(ws.title)} · scale {scale:.0%} · {"portrait" if portrait else "landscape"}</div></div>')


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("files", nargs="+")
    parser.add_argument("--out", default="evidence/v2.1.5/renders")
    args = parser.parse_args()
    out = Path(args.out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    node_path = subprocess.run(["npm", "root", "-g"], capture_output=True, text=True, check=True).stdout.strip()
    shot = out / "shot.js"
    shot.write_text(SHOT)
    try:
        for name in args.files:
            path = Path(name).resolve()
            wb = load_workbook(path)
            page = out / f"{path.stem}-preview.html"
            page.write_text(STYLE + "".join(sheet_html(ws) for ws in wb), encoding="utf-8")
            subprocess.run(["node", str(shot), str(page), str(out / f"{path.stem}-preview")], check=True,
                           env={**os.environ, "NODE_PATH": node_path})
            print(f"{path.name}: {len(wb.sheetnames)} sheet(s)")
    finally:
        shot.unlink()


if __name__ == "__main__":
    main()
