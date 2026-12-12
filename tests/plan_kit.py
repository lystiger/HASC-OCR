"""Made-up KHSX plan workbooks for the import tests. No real plan, customer or product appears anywhere.

The workbooks follow the real one's structure (spec r4, "Facts from the real workbook"): a month sheet with its header
on row 11, header texts with line breaks and stray spaces, columns A to P, formulas in `Chạy số mét`, `KL/cuộn` and
`Tổng KL`; a `khsx song sao` sheet with an unlabelled width column right of `Ống Rộng`. openpyxl writes a formula with
no value saved beside it, so `workbook` puts each formula's cached value into the sheet XML afterwards, the way Excel
saves it. A `Formula` with `cached=None` stays unsaved, as in a file no Excel has calculated.
"""
import io
import re
import zipfile
from datetime import datetime, timezone
from xml.sax.saxutils import escape

import openpyxl
from openpyxl.utils import get_column_letter

HEADER_ROW = 11
FIRST_LINE_ROW = 12
SAVED = datetime(2026, 12, 11, 5, 49, 5, tzinfo=timezone.utc)
KL_FORMULA = "=SUM(G-1)*H*0.92*J*0.000001"
NUMBER_NAMES = ("thickness", "width", "per_core", "metres", "rolls", "total_metres", "kl", "total_kl")


class Formula:
    """A formula cell and the value Excel saved for it (None: not saved)."""

    def __init__(self, text, cached=None):
        self.text, self.cached = text, cached


# Column headers as the real sheet has them: line breaks, double spaces, a typo (`lươt`).
STANDARD_HEADER = ["Máy", "Khách hàng", "Ngày\nnhận đơn", "Loại\nSản Phẩm", "CT\nMã số", "Lõi", "Dày\nmic",
                   "Rộng\n/mm", "Số Cuộn/1 lươt", "Chạy số\nmét", "Số cuộn", "Tổng\nmét", "KL/cuộn",
                   "Tổng KL (kg)", "Note", "Corona"]
SONG_SAO_HEADER = ["STT", "Khách hàng", "Ngày\nnhận đơn", "Loại\nSản Phẩm", "CT\nMã số", "Lõi", "Dày\nmic",
                   "Ống\nRộng", None, "Xẻ nắp", "Set Dao", "Set Dao", "Số cuộn/1 lượt", "Chạy số  mét",
                   "Chạy số cuộn", "KL/1 cuộn", "Tổng KL"]
TITLE_ROWS = {1: ["KẾ HOẠCH SẢN XUẤT"], 7: [None, "Ngày Cập Nhật", Formula("=TODAY()")], 9: ["Ghi chú chung"]}

GOOD = (45, 1200, 1, Formula("=(L/K)+20", 1005), 10, 10000, Formula(KL_FORMULA, 49.7), Formula("=G*0.000001*0.92*H*L", 497))


def numbers(**over):
    """The eight standard numbers of the default line (thickness 45, width 1200, 1005 m a roll, 49.7 kg against a
    formula of 48.8 to 49.7), with any of them replaced by name."""
    values = dict(zip(NUMBER_NAMES, GOOD))
    unknown = set(over) - set(values)
    assert not unknown, unknown
    return tuple({**values, **over}[name] for name in NUMBER_NAMES)


def standard(machine="T1", customer="ACME", received="14.10", product="PE trong", code="CT101", core="thêm",
             numbers=GOOD, note=None, corona=None):
    """One standard KHSX line as the 16 cells A to P."""
    assert len(numbers) == 8
    return [machine, customer, received, product, code, core, *numbers, note, corona]


def song_sao(machine="T6", customer="ACME", received="14.10", product="Song Sao", code="CT201", core=None,
             numbers=(30, 1000, 1, 1000, 2, Formula("=G*I*0.93*N*0.000001", 27.9), Formula("=O*P", 55.8)), note=None):
    """One Song Sao line as the cells A to Q. `numbers` are thickness, width, per core, metres, rolls, KL, total KL;
    the width goes to the unlabelled column I (`=K+L`), `Ống Rộng` in H is its mean."""
    thickness, width, per_core, metres, rolls, kl, total_kl = numbers
    shown = width.cached if isinstance(width, Formula) else width
    return [machine, customer, received, product, code, core, thickness, Formula("=(I+I')/2", shown),
            width if isinstance(width, Formula) else Formula("=K+L", width), 0, 500, 500, per_core, metres, rolls, kl,
            total_kl]


def _inject(sheet_xml, cached):
    for coord, value in cached.items():
        sheet_xml, count = re.subn(rf'(<c r="{coord}"[^>]*><f>[^<]*</f>)<v ?/>', rf"\g<1><v>{escape(repr(float(value)))}</v>",
                                   sheet_xml)
        assert count == 1, coord
    return sheet_xml


def _set_modified(core_xml, saved):
    """openpyxl stamps the time of saving; put the wanted one there (a datetime, a raw text, or None: no element)."""
    if isinstance(saved, datetime):
        saved = saved.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    element = "" if saved is None else f'<dcterms:modified xsi:type="dcterms:W3CDTF">{escape(saved)}</dcterms:modified>'
    core_xml, count = re.subn(r"<dcterms:modified[^>]*>[^<]*</dcterms:modified>", lambda _: element, core_xml)
    assert count == 1
    return core_xml


def workbook(sheets, saved=SAVED, protected=(), merges=None):
    """The bytes of an .xlsx. `sheets` maps a sheet name to {row number: [cells from column A]}; a cell is a value,
    a Formula or None. `merges` maps a sheet name to its merged ranges ("B12:B13"); as in Excel, every cell of a range but
    the top-left one is emptied, so a Formula goes in the top-left cell only. `saved` is the time written to docProps/core.xml: a datetime, a raw text (an unreadable one), or None (absent)."""
    book = openpyxl.Workbook()
    book.remove(book.active)
    cached = []
    for name, rows in sheets.items():
        sheet = book.create_sheet(name)
        saved_values = {}
        for number, cells in rows.items():
            for column, cell in enumerate(cells, 1):
                if cell is None:
                    continue
                coord = f"{get_column_letter(column)}{number}"
                if isinstance(cell, Formula):
                    sheet[coord] = cell.text
                    if cell.cached is not None:
                        saved_values[coord] = cell.cached
                else:
                    sheet[coord] = cell
        cached.append(saved_values)
    for name, ranges in (merges or {}).items():
        for cells in ranges:
            book[name].merge_cells(cells)
    for name in protected:
        book[name].sheet_state = "veryHidden"
    out = io.BytesIO()
    book.save(out)
    result = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(out.getvalue())) as source, zipfile.ZipFile(result, "w", zipfile.ZIP_DEFLATED) as target:
        for item in source.infolist():
            data = source.read(item.filename)
            found = re.fullmatch(r"xl/worksheets/sheet([0-9]+)\.xml", item.filename)
            if found:
                data = _inject(data.decode(), cached[int(found[1]) - 1]).encode()
            if item.filename == "docProps/core.xml":
                data = _set_modified(data.decode(), saved).encode()
            target.writestr(item, data)
    return result.getvalue()


def rewrite(data, member, change):
    """The workbook bytes with the text of one archive member (a name, or a regex for sheet files) passed through
    `change`; for XML that openpyxl never writes, such as another prefix or quote style."""
    result = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(data)) as source, zipfile.ZipFile(result, "w", zipfile.ZIP_DEFLATED) as target:
        for item in source.infolist():
            content = source.read(item.filename)
            if re.fullmatch(member, item.filename):
                content = change(content.decode()).encode()
            target.writestr(item, content)
    return result.getvalue()


def month_rows(*lines, header=STANDARD_HEADER, title=True, first=FIRST_LINE_ROW):
    """The rows of a month sheet: title rows, the header on row 11 and the lines from row 12 on."""
    rows = dict(TITLE_ROWS) if title else {}
    rows[HEADER_ROW] = header
    rows.update({first + n: line for n, line in enumerate(lines)})
    return rows


def plan_xlsx(*lines, song_sao_lines=None, month="KHSX 12.26", saved=SAVED, tag=None, extra=None, merges=None):
    """A one-month plan, plus a Song Sao sheet when `song_sao_lines` is a list (an older month and an archive sheet
    always come along: they must never be read). `tag` puts a text in a cell no sheet reads, so the bytes differ."""
    sheets = {"KHSX 11.26": month_rows(standard(customer="OLDCO"), standard(customer="OLDCO", machine="T6")),
              month: month_rows(*lines)}
    if song_sao_lines is not None:
        sheets["khsx song sao"] = month_rows(*song_sao_lines, header=SONG_SAO_HEADER)
    sheets["khsx lưu"] = {1: ["Máy", "Khách hàng"], 2: ["T1", "ARCHIVECO"], 3: ["T6", "ARCHIVECO"]}
    sheets["Ghi chú"] = {1: [tag or "a"]}
    sheets.update(extra or {})
    return workbook(sheets, saved=saved, merges=merges)
