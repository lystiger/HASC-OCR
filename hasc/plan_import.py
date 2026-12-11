"""KHSX import: read a plan PDF into lines and check each line against the spreadsheet's own formula family.

Decision 013 part 1, spec r3 R6 and R7. Everything here is pure: bytes or page text in, lines and verdicts out.
It must not import hasc.web, hasc.reader, hasc.db or hasc.worker (tests/test_import_boundaries.py).

Run `python -m hasc.plan_import --report FILE.pdf ...` to parse and check files and print counts and page numbers
only (no customer names, products or codes).
"""
import argparse
import io
import re
import sys
import time
import unicodedata
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from hasc.plans import CORE_WORDS, FILE_DATE, MACHINE, RECEIVED, SONG_SAO_CODE, UPDATED, VN

NUMBERS = ("thickness", "width", "per_core", "metres", "rolls", "total_metres", "kl", "total_kl")
LAYOUTS = ("standard", "song_sao", "bag", "unparsed")

# R6: a line with nine or ten numbers is read as several thickness values when the extra numbers before the width
# all lie in this range and within this share of each other.
THICKNESS_LIKE = (5, 300)
THICKNESS_SPREAD = 1.2
# R6: Song Sao lines end with Số cuộn/1, Chạy số mét, Chạy số cuộn, KL/1 cuộn, Tổng KL, taken from the end. Before the
# Set Dao values come Dày, Ống, Rộng, Xẻ nắp, and Ống (often Dày too) can be blank.
SONG_SAO_TRAILING = 5
# A Song Sao row is trusted only when Tổng KL is KL/1 cuộn x Chạy số cuộn within this share (real rows: 250,4 and 250,5).
SONG_SAO_TOTAL_MARGIN = 0.01
# A standard line's numbers start under the page header's `Dày`, give or take this many characters of pypdf layout
# text. The header cell is "Dày mic", seven characters wide. Measured on generated pages (tests/test_plan_import.py,
# class DayColumn) a number starts at `Dày` (left-aligned) up to 8 characters right of it (one digit right-aligned; two
# digits start 7 right, centred 3 or 4). The next column, Rộng, starts 15 characters on, so a blank Dày cell never
# lets Rộng's number stand in for it, and a note, far to the right, never falls inside.
COLUMN_TOLERANCE = 8
EPSILON = 1e-9  # inclusive bounds survive float error

NUMBER_TOKEN = re.compile(r"[0-9]+(?:[.,][0-9]+)*")
WHOLE = re.compile(r"[0-9]+")
THOUSANDS = re.compile(r"[1-9][0-9]{0,2}(?:\.[0-9]{3})+(?:,[0-9]+)?")
DECIMAL = re.compile(r"[0-9]+,[0-9]+")
# A whole number token before `kg`: a minus sign, letter, digit, dot or comma right before it makes it another token
# ("X13,5 kg" is a code, not a weight).
KG_IN_NOTE = re.compile(r"(?<![\w.,\-\u2212\u2013])([0-9]+(?:[.,][0-9]+)?)\s*kg", re.IGNORECASE)
WORD = re.compile(r"\S+")
CODE_TOKEN = re.compile(r"(?=\S*[^\W\d_])(?=\S*[0-9])\S+")
BAG_SIZE = re.compile(r"(?:[0-9][0-9.,]*)?cm\.?")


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


@dataclass(frozen=True)
class Line:
    page: int
    position: int  # 1-based among the lines stored from that page
    layout: str
    machine: str
    raw: str
    customer: str | None = None
    customer_key: str | None = None
    order_date: str | None = None
    product: str | None = None
    code: str | None = None
    core: str | None = None
    note: str | None = None
    texts: dict = field(default_factory=dict)  # number name -> as written; absent when the line gave nothing clear
    values: dict = field(default_factory=dict)  # number name -> parsed float or None
    shape: str = "complete"  # complete | multi_thickness | incomplete

    def text(self, name):
        return self.texts.get(name)

    def value(self, name):
        return self.values.get(name)


@dataclass(frozen=True)
class Parsed:
    pages: int
    lines: tuple
    skipped: int
    header_time: datetime | None


@dataclass(frozen=True)
class Check:
    status: str  # ok | ask | none
    rule: int
    reason: str | None = None


def parse_number(text):
    """R6: a comma is the decimal mark, a dot followed by exactly three digits is a thousands mark; else None."""
    if WHOLE.fullmatch(text):
        return float(text)
    if THOUSANDS.fullmatch(text) or DECIMAL.fullmatch(text):
        return float(text.replace(".", "").replace(",", "."))
    return None


def _is_number(token):
    return NUMBER_TOKEN.fullmatch(token) is not None


def _belongs_to_note(tokens, index):
    """A number right before `kg` is the note's ("13,5 kg"), not a column."""
    return index + 1 < len(tokens) and tokens[index + 1].casefold().startswith("kg")


def _thickness_like(texts):
    values = [parse_number(text) for text in texts]
    if any(v is None or not THICKNESS_LIKE[0] <= v <= THICKNESS_LIKE[1] for v in values):
        return False
    return max(values) <= min(values) * THICKNESS_SPREAD


def customer_key(customer):
    """The customer as written, spaces collapsed and case folded. The alias map is applied at lookup, never stored."""
    return " ".join(customer.split()).casefold() if customer and customer.strip() else None


def _numbers(texts):
    return ({name: text for name, text in texts.items()},
            {name: parse_number(text) for name, text in texts.items()})


def _standard_columns(run):
    """The eight columns of a number run and the line's shape; nothing is guessed from another count."""
    if len(run) == 8:
        return "complete", dict(zip(NUMBERS, run))
    extra = len(run) - 8
    if extra in (1, 2) and _thickness_like(run[:extra + 1]):
        return "multi_thickness", dict(zip(NUMBERS, [run[0], *run[extra + 1:]]))
    return "incomplete", {}


def _words(tokens):
    """Product and code between the order date and the core word: the code is the last word mixing letters and digits."""
    code = tokens[-1] if tokens and CODE_TOKEN.fullmatch(tokens[-1]) else None
    product = " ".join(tokens[:-1] if code else tokens)
    return product or None, code


def _front(tokens, stop):
    """Customer, its key, the order date and the words up to `stop` (the core word or the product code)."""
    received = next((i for i in range(1, stop) if RECEIVED.fullmatch(tokens[i])), None)
    if received is None:
        return None, None, None, tokens[1:stop]
    customer = " ".join(tokens[1:received]) or None
    return customer, customer_key(customer), tokens[received], tokens[received + 1:stop]


def _core_index(tokens):
    """The core word of a standard line: the first one after the order date, preferring one right after the product
    code; when core words stand next to each other, the last of that run. Words in the customer name, the product or
    the note never stand in for it."""
    candidates = [i for i, word in enumerate(tokens[1:], 1) if word.casefold() in CORE_WORDS]
    dated = [i for i in candidates if any(RECEIVED.fullmatch(word) for word in tokens[1:i])]
    pool = dated or candidates
    core = next((i for i in pool if i > 1 and CODE_TOKEN.fullmatch(tokens[i - 1])), pool[0] if pool else None)
    while core is not None and core + 1 < len(tokens) and tokens[core + 1].casefold() in CORE_WORDS:
        core += 1
    return core


def _run_end(tokens, start):
    end = start
    while end < len(tokens) and _is_number(tokens[end]) and not _belongs_to_note(tokens, end):
        end += 1
    return end


def _core_follows_with_numbers(tokens, start):
    """True when a core word with a number right after it stands anywhere from `start` on."""
    return any(tokens[i].casefold() in CORE_WORDS and _is_number(tokens[i + 1]) and not _belongs_to_note(tokens, i + 1)
               for i in range(start, len(tokens) - 1))


def _core_and_run(tokens, starts, anchor):
    """(core index, end of the number run) for a standard line, or None when it has no core word.

    With the page's Dày offset, the run is the numbers that start under that column right after a core word; a core
    word or numbers anywhere else (product, note) never form it, so a line with blank cells has an empty run. Without
    it (a continuation page) the run is the one right after the core word, and a line is read only when no other core
    word with numbers after it stands later on the line (a note that repeats a plan line)."""
    left = len(tokens)
    if anchor is not None:
        under = next((i for i in range(2, len(tokens))
                      if tokens[i - 1].casefold() in CORE_WORDS and _is_number(tokens[i])
                      and not _belongs_to_note(tokens, i) and abs(starts[i] - anchor) <= COLUMN_TOLERANCE), None)
        if under is not None:
            return under - 1, _run_end(tokens, under)
        left = sum(1 for start in starts if start < anchor)  # no run: the core word is one left of the Dày column
    core = _core_index(tokens[:left])
    if core is None:
        core = _core_index(tokens)
    if core is None:
        return None
    end = _run_end(tokens, core + 1) if anchor is None else core + 1
    if end > core + 1 and _core_follows_with_numbers(tokens, end):
        end = core + 1
    return core, end


def _standard_line(raw, tokens, starts, page, position, anchor):
    found = _core_and_run(tokens, starts, anchor)
    if found is None:
        return None
    core, end = found
    shape, texts = _standard_columns(tokens[core + 1:end])
    customer, key, order_date, words = _front(tokens, core)
    product, code = _words(words)
    texts, values = _numbers(texts)
    return Line(page, position, "standard", tokens[0], raw, customer, key, order_date, product, code,
                tokens[core], " ".join(tokens[end:]) or None, texts, values, shape)


def _song_sao_total_agrees(tail):
    """Chạy số cuộn x KL/1 cuộn is Tổng KL, within SONG_SAO_TOTAL_MARGIN."""
    rolls, kl, total = (parse_number(text) for text in tail[2:])
    if rolls is None or kl is None or total is None or rolls * kl <= 0:
        return False
    return abs(total - rolls * kl) <= SONG_SAO_TOTAL_MARGIN * rolls * kl + EPSILON


def _song_sao_columns(run, sets):
    """Number name -> text for a Song Sao number run, read from the end. Every clear field is kept. Before the Set Dao
    values: Dày, Ống, Rộng, Xẻ nắp (Ống blank: Dày, Rộng, Xẻ nắp; Dày blank too: Rộng, Xẻ nắp). Any other count leaves
    Dày and Rộng out. A value after Tổng KL (Corona) shifts the last five by one, so when they fail the cross-check
    one trailing number is dropped and the check is made once more; if that fails too nothing is read.
    Returns (columns, complete)."""
    run = next((read for read in (run, run[:-1])
                if len(read) >= SONG_SAO_TRAILING and _song_sao_total_agrees(read[-SONG_SAO_TRAILING:])), None)
    if run is None:
        return {}, False
    columns = dict(zip(("per_core", "metres", "rolls", "kl", "total_kl"), run[-SONG_SAO_TRAILING:]))
    leading = run[:max(0, len(run) - SONG_SAO_TRAILING - sets)]
    if len(leading) == 4:
        columns.update(thickness=leading[0], width=leading[2])
    elif len(leading) == 3:
        columns.update(thickness=leading[0], width=leading[1])
    elif len(leading) == 2:
        columns.update(width=leading[0])
    return columns, len(leading) in (3, 4)


def _song_sao_line(raw, tokens, page, position, sets):
    at = next((i for i, word in enumerate(tokens[1:], 1) if word.startswith(SONG_SAO_CODE)), None)
    if at is None:
        return None
    start = len(tokens)
    while start > at + 1 and _is_number(tokens[start - 1]):
        start -= 1
    customer, key, order_date, words = _front(tokens, at)
    columns, complete = _song_sao_columns(tokens[start:], sets)
    texts, values = _numbers(columns)
    return Line(page, position, "song_sao", tokens[0], raw, customer, key, order_date, " ".join(words) or None,
                tokens[at], texts=texts, values=values, shape="complete" if complete else "incomplete")


def _is_bag(tokens):
    return any(word.casefold() == "túi" or BAG_SIZE.fullmatch(word.casefold()) for word in tokens[1:])


def _song_sao_header(lines):
    """The page's header, the lines before its first machine line, holds Xẻ, Set and Dao: how many `Set` columns."""
    header = []
    for text in lines:
        tokens = text.split()
        if tokens and MACHINE.fullmatch(tokens[0]):
            break
        header.extend(word.casefold() for word in tokens)
    if {"xẻ", "set", "dao"} <= set(header):
        return max(1, header.count("set"))
    return None


def _day_column(lines):
    """The character offset of `Dày` on the header line that also holds `Rộng` (the first such line before the page's
    first machine line); None when no header line does (a continuation page). A title or note line with a word that
    starts `dày` never sets it."""
    for text in lines:
        if MACHINE.fullmatch(text.split()[0]):
            break
        words = [(word.group().casefold(), word.start()) for word in WORD.finditer(text)]
        if any(word.startswith("rộng") for word, _ in words):
            return next((start for word, start in words if word.startswith("dày")), None)
    return None


def parse_pages(pages):
    lines, skipped, header_time = [], 0, None
    for number, text in enumerate(pages, 1):
        rows = [row for row in text.splitlines() if row.strip()]
        sets = _song_sao_header(rows)
        anchor = _day_column(rows) if sets is None else None
        if number == 1:
            header_time = _header_time(text)
        position = 0
        for row in rows:
            words = list(WORD.finditer(row))
            tokens = [word.group() for word in words]
            if not MACHINE.fullmatch(tokens[0]):
                skipped += 1
                continue
            position += 1
            if sets is None:
                line = _standard_line(row.strip(), tokens, [word.start() for word in words], number, position, anchor)
            else:
                line = _song_sao_line(row.strip(), tokens, number, position, sets)
            if line is None:
                layout = "bag" if _is_bag(tokens) else "unparsed"
                line = Line(number, position, layout, tokens[0], row.strip())
            lines.append(line)
    return Parsed(len(pages), tuple(lines), skipped, header_time)


def _nfc_keeping_columns(text):
    """NFC with every word left at the column it started in. A letter and its accent are two characters in layout text,
    and the padding counts both, so plain NFC would pull every later word of a row left by its accents."""
    rows = []
    for row in text.splitlines():
        out = ""
        for word in WORD.finditer(row):
            out += " " * (word.start() - len(out)) + unicodedata.normalize("NFC", word.group())
        rows.append(out)
    return "\n".join(rows)


def extract_pages(data):
    """Page texts in pypdf's layout mode, NFC, words at their layout columns. Raises on a file pypdf cannot read."""
    import pypdf

    reader = pypdf.PdfReader(io.BytesIO(data))
    return [_nfc_keeping_columns(page.extract_text(extraction_mode="layout")) for page in reader.pages]


def parse_pdf(data):
    return parse_pages(extract_pages(data))


def _header_time(first_page):
    for found in UPDATED.finditer(first_page):
        day, month, year, hour, minute = map(int, found.groups())
        try:
            return datetime(year, month, day, hour, minute, tzinfo=VN)
        except ValueError:
            continue
    return None


def plan_time(parsed, display_name, received_at):
    """R9: the first dd/mm/yyyy hh:mm on page 1 (header); else the file name's dd.mm[.yyyy] (file_name), counted from
    the end of that day as plans.py does; else the time the file was received. Returns (aware datetime, source)."""
    if parsed.header_time:
        return parsed.header_time, "header"
    found = FILE_DATE.search(display_name or "")
    if found:
        day, month = int(found[1]), int(found[2])
        year = int(found[3]) if found[3] else received_at.astimezone(VN).year
        try:
            return datetime(year, month, day, 23, 59, tzinfo=VN), "file_name"
        except ValueError:
            pass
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
    if line.layout in ("bag", "unparsed"):
        return Check("none", 1)
    if line.shape == "multi_thickness":
        return Check("ask", 3, "dày ghi nhiều số")
    t, w, m, kl = (line.value(name) for name in ("thickness", "width", "metres", "kl"))
    if line.shape == "incomplete" or any(v is None or v <= 0 for v in (t, w, m, kl)):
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
    return Check("ask", 9, f"in {line.text('kl')} kg, công thức ra {one_decimal(formula_value(line, limits))} kg")


def total_kl_off(line, limits=LIMITS):
    """Information only: Tổng KL differs from KL/cuộn x rolls by more than the margin."""
    kl, rolls, total = line.value("kl"), line.value("rolls"), line.value("total_kl")
    if kl is None or rolls is None or total is None or rolls <= 0:
        return False
    expected = kl * rolls
    return abs(total - expected) > limits.total_kl_margin * expected + EPSILON


# -- python -m hasc.plan_import --report -------------------------------------------------------------------------


def _pages_text(counts):
    return ", ".join(f"{page}:{count}" if count > 1 else str(page) for page, count in sorted(counts.items()))


def report(path, out):
    """Counts and page numbers for one file. No customer, product or code is printed."""
    started = time.perf_counter()
    data = Path(path).read_bytes()
    parsed = parse_pdf(data)
    checks = [(line, check_line(line)) for line in parsed.lines]
    seconds = time.perf_counter() - started
    name = Path(path).name
    when, source = plan_time(parsed, name, datetime.now(timezone.utc))
    layouts = {name: sum(1 for line in parsed.lines if line.layout == name) for name in LAYOUTS}
    rules = {rule: sum(1 for _, check in checks if check.rule == rule) for rule in range(1, 10)}
    print(f"{name}: {parsed.pages} pages, {len(parsed.lines)} machine lines, "
          f"{parsed.skipped} skipped lines, {seconds:.1f} s", file=out)
    print(f"  plan time {when.astimezone(VN):%Y-%m-%d %H:%M} ({source})", file=out)
    print("  layouts " + ", ".join(f"{name} {count}" for name, count in layouts.items()), file=out)
    print("  rules " + ", ".join(f"{rule}: {count}" for rule, count in rules.items())
          + f"; Tổng KL lệch {sum(total_kl_off(line) for line in parsed.lines)}", file=out)
    for rule in (2, 3):
        counts = {}
        for line, check in checks:
            if check.rule == rule:
                counts[line.page] = counts.get(line.page, 0) + 1
        print(f"  rule {rule} pages (page:lines) " + (_pages_text(counts) or "none"), file=out)


def main(argv=None, out=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--report", nargs="+", metavar="PDF", required=True,
                        help="parse and check these files and print counts and page numbers only")
    args = parser.parse_args(argv)
    out = out or sys.stdout
    failed = False
    for path in args.report:
        try:
            report(path, out)
        except Exception as error:  # one unreadable file must not hide the others
            failed = True
            print(f"{Path(path).name}: cannot read ({type(error).__name__})", file=out)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
