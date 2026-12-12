"""KHSX import: read a plan workbook (.xlsx) into lines and check each line against the spreadsheet's own formula family.

Decision 013 part 1, spec r4. Everything here is pure: bytes in, lines and verdicts out. It must not import hasc.web,
hasc.reader, hasc.db or hasc.worker (tests/test_import_boundaries.py).

The newest `KHSX MM.YY` sheet and `khsx song sao` are read twice with openpyxl, once for the formulas and once for the
values Excel saved beside them. No formula is evaluated here.

Run `python -m hasc.plan_import --report FILE.xlsx ...` to read and check files and print counts and row numbers only
(no customer names, products or codes).
"""
import argparse
import io
import re
import sys
import time
import unicodedata
import xml.etree.ElementTree as ElementTree
import zipfile
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from pathlib import Path

import openpyxl
from openpyxl.formula.tokenizer import Token, Tokenizer, TokenizerError
from openpyxl.utils.cell import range_boundaries

from hasc.plans import VN

NUMBERS = ("thickness", "width", "per_core", "metres", "rolls", "total_metres", "kl", "total_kl")
LAYOUTS = ("standard", "song_sao")
RULES = (2, 4, 5, 6, 7, 8, 9)
EPSILON = 1e-9  # inclusive bounds survive float error

MACHINE = re.compile(r"[TM][0-9]+")
MONTH_SHEET = re.compile(r"khsx\s*(0?[1-9]|1[0-2])\.([0-9]{2})")
SONG_SAO_SHEET = "khsx song sao"
HEADER_ROWS = 30  # the header is the first row within these that holds the machine and the thickness headers

NUMBER_TOKEN = re.compile(r"[0-9]+(?:[.,][0-9]+)*")
WHOLE = re.compile(r"[0-9]+")
THOUSANDS = re.compile(r"[1-9][0-9]{0,2}(?:\.[0-9]{3})+(?:,[0-9]+)?")
DECIMAL = re.compile(r"[0-9]+,[0-9]+")
# A whole number token before `kg`: a minus sign, letter, digit, dot or comma right before it makes it another token
# ("X13,5 kg" is a code, not a weight).
KG_IN_NOTE = re.compile(r"(?<![\w.,\-−–])([0-9]+(?:[.,][0-9]+)?)\s*kg", re.IGNORECASE)
MAIN_NAMESPACES = ("http://schemas.openxmlformats.org/spreadsheetml/2006/main", "http://purl.oclc.org/ooxml/spreadsheetml/main")
MERGE_CELLS = tuple(f"{{{namespace}}}mergeCell" for namespace in MAIN_NAMESPACES)
MODIFIED = "{http://purl.org/dc/terms/}modified"
BORROWED = ("thickness", "width", "metres")  # the operands a KL formula may take from another row
MAX_COLUMNS = 16384  # the last column of a worksheet, XFD


@dataclass(frozen=True)
class Limits:
    """R7 in one place: the formula family, the bounds of each rule, and the total KL margin."""
    densities: tuple = (0.92, 0.925, 0.93)
    thickness_offsets: tuple = (1, 0)  # t' = t - 1 or t
    ok_ratio: tuple = (0.97, 1.03)
    double_ratio: tuple = (0.95, 1.05)
    metres_gap: tuple = (-1.0, 25.0)  # metres per roll minus total metres / rolls
    thickness_range: tuple = (5, 300)
    width_range: tuple = (50, 3000)
    kg_tolerance: float = 0.1
    total_kl_margin: float = 0.03
    reference_density: float = 0.92  # the "công thức ra" value of rule 9 uses t - 1 and this density


LIMITS = Limits()

# The numbers a check needs. A formula behind one of them with no value saved beside it is rule 2.
OPERANDS = ("thickness", "width", "metres", "kl", "rolls", "total_metres")
NOT_CALCULATED = "tệp chưa được Excel tính lại"


class PlanImportError(Exception):
    """The workbook cannot be read as a plan; the message is for the office member (Vietnamese)."""


@dataclass(frozen=True)
class Column:
    """One column found by its header text: the field it fills, the header starts with (or equals, when `exact`) any of
    `texts` (whitespace collapsed, case folded), and `label` names it when a required column is missing."""
    name: str
    texts: tuple
    label: str
    exact: bool = False
    required: bool = False

    def matches(self, header):
        return header in self.texts if self.exact else header.startswith(self.texts)


def _number_columns(*specs):
    return tuple(Column(name, texts, label, exact, True) for name, texts, label, exact in specs)


TEXT_COLUMNS = (Column("customer", ("khách hàng",), "Khách hàng"), Column("order_date", ("ngày nhận",), "Ngày nhận đơn"),
                Column("product", ("loại",), "Loại sản phẩm"), Column("code", ("ct",), "CT Mã số"),
                Column("core", ("lõi",), "Lõi"), Column("note", ("note", "nội dung"), "Note", exact=True))
STANDARD_COLUMNS = (
    Column("machine", ("máy",), "Máy", exact=True, required=True),
    *_number_columns(("thickness", ("dày",), "Dày", False), ("width", ("rộng",), "Rộng", False),
                     ("per_core", ("số cuộn/1",), "Số cuộn/1 lượt", False),
                     ("metres", ("chạy số mét",), "Chạy số mét", False), ("rolls", ("số cuộn",), "Số cuộn", True),
                     ("total_metres", ("tổng mét",), "Tổng mét", False), ("kl", ("kl/",), "KL/cuộn", False),
                     ("total_kl", ("tổng kl",), "Tổng KL", False)),
    *TEXT_COLUMNS)
SONG_SAO_COLUMNS = (
    Column("machine", ("stt",), "STT", exact=True, required=True),
    *_number_columns(("thickness", ("dày",), "Dày", False), ("per_core", ("số cuộn/1",), "Số cuộn/1 lượt", False),
                     ("metres", ("chạy số mét",), "Chạy số mét", False),
                     ("rolls", ("chạy số cuộn",), "Chạy số cuộn", False), ("kl", ("kl/",), "KL/1 cuộn", False),
                     ("total_kl", ("tổng kl",), "Tổng KL", False)),
    *TEXT_COLUMNS)
# Song Sao has no header over its width: it is the column right of the one headed "Ống Rộng".
SONG_SAO_WIDTH_AFTER = "ống rộng"
LAYOUT_COLUMNS = {"standard": STANDARD_COLUMNS, "song_sao": SONG_SAO_COLUMNS}


@dataclass(frozen=True)
class Line:
    sheet: str
    row: int  # the worksheet row
    layout: str
    machine: str
    customer: str | None = None
    customer_key: str | None = None
    order_date: str | None = None
    product: str | None = None
    code: str | None = None
    core: str | None = None
    note: str | None = None
    texts: dict = field(default_factory=dict)  # number name -> as written; absent when the cell was empty
    values: dict = field(default_factory=dict)  # number name -> parsed float or None
    kl_formula: str | None = None  # the KL/cuộn cell's formula text; None when it was typed
    uncalculated: tuple = ()  # numbers whose cell holds a formula with no value saved beside it

    def text(self, name):
        return self.texts.get(name)

    def value(self, name):
        return self.values.get(name)


@dataclass(frozen=True)
class SheetRead:
    name: str
    layout: str
    skipped: int  # filled rows below the header with no machine in the first column


@dataclass(frozen=True)
class Parsed:
    sheets: tuple
    lines: tuple
    saved: datetime | None  # core.xml dcterms:modified, UTC

    @property
    def skipped(self):
        return sum(sheet.skipped for sheet in self.sheets)


@dataclass(frozen=True)
class Check:
    status: str  # ok | ask
    rule: int
    reason: str | None = None


def parse_number(text):
    """A comma is the decimal mark, a dot followed by exactly three digits is a thousands mark; else None."""
    if WHOLE.fullmatch(text):
        return float(text)
    if THOUSANDS.fullmatch(text) or DECIMAL.fullmatch(text):
        return float(text.replace(".", "").replace(",", "."))
    return None


def customer_key(customer):
    """The customer as written, spaces collapsed and case folded. The alias map is applied at lookup, never stored."""
    return " ".join(customer.split()).casefold() if customer and customer.strip() else None


def kg_text(value):
    """13.5 as 13,5; 1200.0 as 1200; two decimals at most."""
    return None if value is None else f"{value:.2f}".rstrip("0").rstrip(".").replace(".", ",")


# -- reading the workbook ----------------------------------------------------------------------------------------


def _fold(cell):
    return " ".join(unicodedata.normalize("NFC", str(cell)).split()).casefold() if cell is not None else ""


def _at(row, index):
    return row[index] if index is not None and index < len(row) else None


def _cell_text(cell):
    """A text cell as the office reads it: dates as dd/mm/yyyy, numbers without a trailing .0; blank is None."""
    if cell is None or isinstance(cell, bool):
        return None
    if isinstance(cell, (datetime, date)):
        return f"{cell:%d/%m/%Y}"
    if isinstance(cell, float) and cell.is_integer():
        cell = int(cell)
    return " ".join(str(cell).split()) or None


def _shown(value):
    """A saved number as Excel's General format shows it, with the comma decimal mark."""
    return f"{value:.15g}".replace(".", ",")


def _number(cached):
    """(text, value) of a cell's saved value: a numeric cell is a real, a text cell takes the number rules."""
    if isinstance(cached, bool) or cached is None:
        return None, None
    if isinstance(cached, (int, float)):
        value = float(cached)
        return (_shown(value), value) if value == value and abs(value) != float("inf") else (None, None)
    if isinstance(cached, str):
        text = cached.strip()
        return (text, parse_number(text)) if text else (None, None)
    return None, None


def _formula(cell):
    """The formula text of a cell read without values, or None for a typed value."""
    text = getattr(cell, "text", cell)
    return text if isinstance(text, str) and text.startswith("=") else None


def _is_filled(cell):
    return cell is not None and (not isinstance(cell, str) or bool(cell.strip()))


def _find_header(rows, first_header):
    """The 1-based row and the folded cells of the first row within HEADER_ROWS with the machine header and one
    starting `dày`; None when there is none."""
    for number, row in enumerate(rows[:HEADER_ROWS], 1):
        cells = [_fold(cell) for cell in row]
        if first_header in cells and any(cell.startswith("dày") for cell in cells):
            return number, cells
    return None


def _columns(sheet, layout, header):
    """Field name -> column index, by header text. A missing required column fails the import naming it."""
    found = {}
    for column in LAYOUT_COLUMNS[layout]:
        index = next((i for i, text in enumerate(header) if column.matches(text)), None)
        if index is None and column.required:
            raise PlanImportError(f"Thiếu cột «{column.label}» ở trang {sheet}")
        if index is not None:
            found[column.name] = index
    if layout == "song_sao":
        anchor = next((i for i, text in enumerate(header) if text.startswith(SONG_SAO_WIDTH_AFTER)), None)
        if anchor is None:
            raise PlanImportError(f"Thiếu cột «Ống Rộng» ở trang {sheet}")
        found["width"] = anchor + 1
    return found


def _merged(sheet):
    """The merged ranges of a read-only sheet as (min column, min row, max column, max row); openpyxl does not expose
    them there, so they come from the sheet's own XML, streamed so that no more than one element is held at a time."""
    merges = []
    with sheet._get_source() as source:
        for _, element in ElementTree.iterparse(source):
            if element.tag in MERGE_CELLS and element.get("ref"):
                merges.append(range_boundaries(element.get("ref")))
            element.clear()
    return merges


def _fill_merged(rows, merges):
    """The rows as lists where every cell inside a merged range holds the range's top-left cell."""
    rows = [list(row) for row in rows]
    width = max(map(len, rows), default=0)
    for min_col, min_row, max_col, max_row in merges:
        value = rows[min_row - 1][min_col - 1] if min_row <= len(rows) and min_col <= len(rows[min_row - 1]) else None
        if value is None:
            continue
        for row in rows[min_row - 1:max_row]:
            row.extend([None] * (width - len(row)))
            for column in range(min_col - 1, min(max_col, width)):
                row[column] = value
    return rows


def _cell(rows, row, column):
    """The cell at the 1-based row and 0-based column, None outside the sheet."""
    return _at(rows[row - 1], column) if 1 <= row <= len(rows) else None


def _columns_of(operand):
    """The 0-based columns that a reference token covers, empty for a defined name. A range with no column bounds
    (a whole row, `10:10`) covers every column."""
    cell = operand.rpartition("!")[2]
    try:
        min_col, _, max_col, _ = range_boundaries(cell)
    except ValueError:
        return range(0)
    return range(min_col - 1, max_col) if min_col else range(MAX_COLUMNS)


def _is_plain(operand):
    """A single cell of the same sheet: no sheet qualifier and no range."""
    if "!" in operand or ":" in operand:
        return False
    try:
        return None not in range_boundaries(operand)
    except ValueError:
        return False


def _borrowed(formula, number, columns):
    """name -> row for each of BORROWED that the KL formula takes from one other row of the same sheet, and from no
    other row and not from its own. Only a plain reference lends an operand. A reference with a sheet qualifier or a range
    that reaches the column of one blocks it, so that operand keeps the own-row reading."""
    try:
        items = Tokenizer(formula).items
    except TokenizerError:
        return {}
    if any(item.type == Token.FUNC and ("!" in item.value or ":" in item.value) for item in items):
        return {}  # `G12:INDEX(` is one token to the tokenizer and hides the cell it starts from
    operands = [item.value for item in items if item.type == Token.OPERAND and item.subtype == Token.RANGE]
    blocked = {name for operand in operands if not _is_plain(operand)
               for name in BORROWED if columns.get(name) in _columns_of(operand)}
    rows = {}
    for operand in operands:
        if _is_plain(operand):
            column, row, _, _ = range_boundaries(operand)
            for name in BORROWED:
                if columns.get(name) == column - 1 and name not in blocked:
                    rows.setdefault(name, set()).add(row)
    return {name: found.pop() for name, found in rows.items() if len(found) == 1 and number not in found}


def _read_line(sheet, layout, number, machine, columns, formula_rows, value_rows):
    kl_formula = _formula(_cell(formula_rows, number, columns.get("kl")))
    source = {name: (number, columns.get(name)) for name in NUMBERS}
    if kl_formula:
        source.update((name, (row, columns[name])) for name, row in _borrowed(kl_formula, number, columns).items())
    texts, parsed, missing = {}, {}, []
    for name, (row, column) in source.items():
        cached = _cell(value_rows, row, column)
        text, value = _number(cached)
        if text is not None:
            texts[name] = text
        parsed[name] = value
        if value is None and cached is None and _formula(_cell(formula_rows, row, column)):
            missing.append(name)

    def own(name):
        return _cell_text(_cell(value_rows, number, columns.get(name)))

    return Line(sheet, number, layout, machine, own("customer"), customer_key(own("customer")), own("order_date"),
                own("product"), own("code"), own("core"), own("note"), texts, parsed, kl_formula, tuple(missing))


def _read_sheet(name, layout, formula_sheet, value_sheet):
    """(lines, skipped) of one sheet. Both reads go row by row; openpyxl pads a gap, so row n is the nth row. A cell
    inside a merged range reads as the range's top-left cell, but a row is a line by the machine in its own first
    column, as written."""
    for sheet in (formula_sheet, value_sheet):
        sheet.reset_dimensions()  # a read-only sheet stops at its declared size, which a file may state wrongly
    merges = _merged(value_sheet)
    written = list(value_sheet.iter_rows(values_only=True))
    formula_rows = _fill_merged(formula_sheet.iter_rows(values_only=True), merges)
    value_rows = _fill_merged(written, merges)
    first = "stt" if layout == "song_sao" else "máy"
    found = _find_header(written, first)
    if found is None:
        raise PlanImportError(f"Không tìm thấy dòng tiêu đề ({'Máy' if layout == 'standard' else 'STT'}, Dày) ở trang {name}")
    header_row, header = found
    columns = _columns(name, layout, header)
    lines, skipped = [], 0
    for number in range(header_row + 1, len(written) + 1):
        machine = _cell_text(_at(written[number - 1], columns["machine"]))
        if machine is not None and MACHINE.fullmatch(machine):
            lines.append(_read_line(name, layout, number, machine, columns, formula_rows, value_rows))
        elif any(_is_filled(cell) for cell in written[number - 1]):
            skipped += 1
    return lines, skipped


def _month_sheet(names):
    """The `KHSX MM.YY` sheet with the highest (year, month), or None."""
    months = []
    for name in names:
        found = MONTH_SHEET.fullmatch(" ".join(name.split()).casefold())
        if found:
            months.append(((2000 + int(found[2]), int(found[1])), name))
    return max(months, key=lambda month: month[0], default=(None, None))[1]


def saved_time(data):
    """docProps/core.xml dcterms:modified, whatever prefix binds its namespace, as an aware UTC time; None when absent
    or unreadable."""
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            root = ElementTree.fromstring(archive.read("docProps/core.xml"))
        found = root.find(MODIFIED)
        if found is None or found.text is None:
            return None
        moment = datetime.fromisoformat(found.text.strip())
    except (KeyError, ValueError, ElementTree.ParseError, zipfile.BadZipFile):
        return None
    return moment.replace(tzinfo=timezone.utc) if moment.tzinfo is None else moment.astimezone(timezone.utc)


def _open(data, data_only):
    """openpyxl read-only. It refuses a file whose core.xml dates it cannot parse, and the plan time then falls back to
    the time received, so such a file is opened again without core.xml."""
    try:
        return openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=data_only)
    except ValueError:
        out = io.BytesIO()
        with zipfile.ZipFile(io.BytesIO(data)) as source, zipfile.ZipFile(out, "w", zipfile.ZIP_STORED) as target:
            for item in source.infolist():
                if item.filename != "docProps/core.xml":
                    target.writestr(item, source.read(item.filename))
        return openpyxl.load_workbook(io.BytesIO(out.getvalue()), read_only=True, data_only=data_only)


def parse_workbook(data):
    """R4 reader: the newest month sheet and the Song Sao sheet. Raises PlanImportError when no month sheet or a
    required column is missing, and whatever openpyxl raises on a file it cannot open."""
    values = _open(data, data_only=True)
    formulas = _open(data, data_only=False)
    try:
        month = _month_sheet(values.sheetnames)
        if month is None:
            raise PlanImportError("Không tìm thấy trang KHSX tháng")
        song_sao = next((name for name in values.sheetnames if " ".join(name.split()).casefold() == SONG_SAO_SHEET), None)
        sheets, lines = [], []
        for name, layout in ((month, "standard"), (song_sao, "song_sao")):
            if name is not None:
                read, skipped = _read_sheet(name, layout, formulas[name], values[name])
                sheets.append(SheetRead(name, layout, skipped))
                lines.extend(read)
        return Parsed(tuple(sheets), tuple(lines), saved_time(data))
    finally:
        values.close()
        formulas.close()


def plan_time(parsed, received_at):
    """R9: the time the workbook was saved (core.xml); else the time it was received. Returns (aware datetime, source)."""
    if parsed.saved:
        return parsed.saved, "saved"
    return received_at, "received"

def family(thickness, width, metres, limits=LIMITS):
    """Every kg per roll the spreadsheet's formulas can give for these operands."""
    return [(thickness - offset) * width * density * metres * 1e-6
            for offset in limits.thickness_offsets for density in limits.densities]


def formula_value(line, limits=LIMITS):
    """The (t - 1, 0.92) value shown beside a line that asks for review, or None when an operand is missing."""
    t, w, m = (line.value(name) for name in ("thickness", "width", "metres"))
    if t is None or w is None or m is None or min(t, w, m) <= 0:
        return None
    return (t - 1) * w * limits.reference_density * m * 1e-6


def _within(ratio, bounds):
    return bounds[0] - EPSILON <= ratio <= bounds[1] + EPSILON


def _fits(printed, candidates, bounds):
    return any(c > 0 and _within(printed / c, bounds) for c in candidates)


def _metres_agree(line, limits):
    """Chạy số mét minus Tổng mét / Số cuộn; standard lines with rolls and total metres only."""
    rolls, total, metres = line.value("rolls"), line.value("total_metres"), line.value("metres")
    if line.layout != "standard" or not rolls or not total or rolls <= 0 or total <= 0:
        return True
    return _within(metres - total / rolls, limits.metres_gap)


def _note_kg(line, limits):
    """The number written before `kg` in the note when it equals the printed value. A note is free text, so a dot or a
    comma both read as the decimal mark here."""
    for found in KG_IN_NOTE.finditer(line.note or ""):
        if abs(float(found[1].replace(",", ".")) - line.value("kl")) <= limits.kg_tolerance + EPSILON:
            return found[1]
    return None


def one_decimal(value):
    return f"{value:.1f}".replace(".", ",")


def check_line(line, limits=LIMITS):
    """R7: the first rule that matches wins."""
    t, w, m, kl = (line.value(name) for name in ("thickness", "width", "metres", "kl"))
    if any(name in line.uncalculated for name in OPERANDS):
        return Check("ask", 2, NOT_CALCULATED)
    if any(v is None or v <= 0 for v in (t, w, m, kl)):
        return Check("ask", 2, "không đọc đủ cột")
    if not limits.thickness_range[0] <= t <= limits.thickness_range[1] \
            or not limits.width_range[0] <= w <= limits.width_range[1]:
        return Check("ask", 4, "dày/khổ ngoài khoảng thường")
    candidates = family(t, w, m, limits)
    fits = _fits(kl, candidates, limits.ok_ratio)
    metres_agree = _metres_agree(line, limits)
    if fits and metres_agree:
        return Check("ok", 5)
    if _fits(kl, [2 * c for c in candidates], limits.double_ratio):
        return Check("ask", 6, "gấp đôi công thức, màng ống hoặc 2 lớp?")
    if (kg := _note_kg(line, limits)) is not None:
        return Check("ask", 7, f"theo ghi chú: {kg} kg/cuộn")
    if fits:
        return Check("ask", 8, "số mét/cuộn không khớp tổng mét")
    return Check("ask", 9, f"in {kg_text(kl)} kg, công thức ra {one_decimal(formula_value(line, limits))} kg")


def total_kl_off(line, limits=LIMITS):
    """Information only: Tổng KL differs from KL/cuộn x rolls by more than the margin."""
    kl, rolls, total = line.value("kl"), line.value("rolls"), line.value("total_kl")
    if kl is None or rolls is None or total is None or rolls <= 0:
        return False
    expected = kl * rolls
    return abs(total - expected) > limits.total_kl_margin * expected + EPSILON


# -- python -m hasc.plan_import --report -------------------------------------------------------------------------


def _rows_text(rows):
    return ", ".join(map(str, rows)) or "none"


def report(path, out):
    """Counts and row numbers for one file. No customer, product, code or folder path is printed."""
    started = time.perf_counter()
    parsed = parse_workbook(Path(path).read_bytes())
    checks = [(line, check_line(line)) for line in parsed.lines]
    seconds = time.perf_counter() - started
    when, source = plan_time(parsed, datetime.now(timezone.utc))
    print(f"{Path(path).name}: {len(parsed.sheets)} sheets read, {len(parsed.lines)} machine lines, "
          f"{parsed.skipped} skipped rows, {seconds:.1f} s", file=out)
    print(f"  plan time {when.astimezone(VN):%Y-%m-%d %H:%M} ({source})", file=out)
    for sheet in parsed.sheets:
        own = [(line, check) for line, check in checks if line.sheet == sheet.name]
        counts = {rule: sum(1 for _, check in own if check.rule == rule) for rule in RULES}
        print(f"  sheet {sheet.name} ({sheet.layout}): {len(own)} lines, {sheet.skipped} skipped rows", file=out)
        print("    rules " + ", ".join(f"{rule}: {count}" for rule, count in counts.items())
              + f"; Tổng KL lệch {sum(total_kl_off(line) for line, _ in own)}", file=out)
        print(f"    rule 2 rows {_rows_text(line.row for line, check in own if check.rule == 2)}", file=out)


def main(argv=None, out=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--report", nargs="+", metavar="XLSX", required=True,
                        help="read and check these workbooks and print counts and row numbers only")
    args = parser.parse_args(argv)
    out = out or sys.stdout
    failed = False
    for path in args.report:
        try:
            report(path, out)
        except PlanImportError as error:
            failed = True
            print(f"{Path(path).name}: {error}", file=out)
        except Exception as error:  # one unreadable file must not hide the others
            failed = True
            print(f"{Path(path).name}: cannot read ({type(error).__name__})", file=out)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
