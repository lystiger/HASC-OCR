"""Made-up KHSX plan PDFs for the import tests. No real plan, customer or product appears anywhere."""

FIRST_CODE = 128


def _escape(data):
    return data.replace(b"\\", b"\\\\").replace(b"(", b"\\(").replace(b")", b"\\)")


class Row(str):
    """A table row that reads as one string of cells joined by three spaces, and also knows where each cell sits.

    `pdf_pages` draws the cells of a Row at their column's x (a column can also be a number of points), each in its own
    text object as a spreadsheet export does, so a header and the rows under it line up as in the real export. A plain
    string is drawn as one piece of text at the left margin.
    """

    def __new__(cls, cells):
        row = super().__new__(cls, "   ".join(text for _, text in cells if text))
        row.cells = tuple((column, text) for column, text in cells if text)
        return row


# Column left edges in points (Helvetica 9: about 4.5 points a character). Wide enough that no cell of a made-up plan
# runs into the next one.
COLUMN_X = {"machine": 20, "customer": 45, "received": 170, "product": 215, "core": 365, "thickness": 405,
            "width": 455, "per_core": 505, "metres": 545, "rolls": 600, "total_metres": 650, "kl": 705,
            "total_kl": 755, "note": 815}
NUMBER_COLUMNS = ("thickness", "width", "per_core", "metres", "rolls", "total_metres", "kl", "total_kl")


def pdf_pages(pages, leading=11):
    """A PDF with one text line per row, one page per list in `pages`, in Helvetica.

    Letters WinAnsi lacks (ẻ, ấ, ự ...) get a spare code that a /ToUnicode map turns back into the letter, so pypdf
    reads the same characters the test wrote.
    """
    spare = {}
    for text in (text for page in pages for text in page):
        for char in text:
            try:
                char.encode("cp1252")
            except UnicodeEncodeError:
                spare.setdefault(char, FIRST_CODE + len(spare))
    assert FIRST_CODE + len(spare) <= 256, "too many distinct non-WinAnsi letters for one font"

    def encode(text):
        return b"".join(bytes([spare[c]]) if c in spare else c.encode("cp1252") for c in text)

    codes = {code: char for char, code in spare.items()}
    for code in range(32, 256):
        if code not in codes:
            try:
                codes[code] = bytes([code]).decode("cp1252")
            except UnicodeDecodeError:
                pass
    chars = "".join(f"<{code:02X}> <{ord(char):04X}>\n" for code, char in sorted(codes.items()))
    cmap = (b"/CIDInit /ProcSet findresource begin 12 dict begin begincmap /CMapType 2 def\n"
            b"1 begincodespacerange <00> <FF> endcodespacerange\n%d beginbfchar\n" % len(codes)
            + chars.encode() + b"endbfchar\nendcmap end end")
    font = (b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding /ToUnicode 4 0 R >>")
    first_page = 5
    objects = [b"<< /Type /Catalog /Pages 2 0 R >>", None, font,
               b"<< /Length %d >>\nstream\n" % len(cmap) + cmap + b"\nendstream"]
    kids = []
    for index, page in enumerate(pages):
        page_id = first_page + 2 * index
        kids.append(f"{page_id} 0 R")
        body = b""
        for number, text in enumerate(page):
            placed = [(COLUMN_X.get(column, column), cell) for column, cell in text.cells] if isinstance(text, Row) else [(20, text)]
            for x, cell in placed:
                body += b"BT /F1 9 Tf 1 0 0 1 %d %d Tm (" % (x, 800 - leading * number) + _escape(encode(cell)) + b") Tj ET\n"
        objects.append(b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 1400 842] /Contents %d 0 R "
                       b"/Resources << /Font << /F1 3 0 R >> >> >>" % (page_id + 1))
        objects.append(b"<< /Length %d >>\nstream\n" % len(body) + body + b"\nendstream")
    objects[1] = f"<< /Type /Pages /Kids [{' '.join(kids)}] /Count {len(pages)} >>".encode()
    out, offsets = b"%PDF-1.4\n", []
    for number, obj in enumerate(objects, 1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % number + obj + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    out += b"".join(b"%010d 00000 n \n" % offset for offset in offsets)
    return out + b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objects) + 1, xref)


def standard(machine="T1", customer="ACME", received="14.10", product="PE trong CT101", core="thêm",
             numbers=("45", "1200", "1", "1005", "10", "10000", "49,7", "497"), note=""):
    """One standard KHSX line. The defaults: thickness 45, width 1200, 1005 m a roll, 49,7 kg (formula 49.68).

    Eight numbers go one to a column under their header. Any other count (a short, a long or a multi-thickness row)
    is written as one piece of text from the Dày column on, the way the parser must read it: a run of numbers.
    """
    if len(numbers) == 8:
        figures = list(zip(NUMBER_COLUMNS, numbers))
    else:
        figures = [("thickness", "   ".join(numbers))]
    return Row([("machine", machine), ("customer", customer), ("received", received), ("product", product),
                ("core", core), *figures, ("note", note)])


def song_sao(machine="T1", customer="ACME", received="14.10", product="Song Sao", code="CT201",
             numbers=("30", "0", "1000", "0", "5", "1", "1000", "2", "27,5", "55"), note=""):
    """One Song Sao line: Dày, Ống, Rộng, Xẻ nắp, one set dao, then Số cuộn/1, mét, Chạy số cuộn, KL/1 cuộn, Tổng KL."""
    return "   ".join(part for part in (machine, customer, received, product, code, *numbers, note) if part)


SONG_SAO_HEADER = "Máy  Khách hàng  Dày  Ống  Rộng  Xẻ nắp  Set dao  Số cuộn/1  Chạy số mét  Chạy số cuộn  KL/1 cuộn  Tổng KL"
STANDARD_HEADER = Row([("machine", "Máy"), ("customer", "Khách hàng"), ("received", "nhận đơn"), ("product", "Sản phẩm CT Mã số"),
                       ("core", "Lõi"), ("thickness", "Dày mic"), ("width", "Rộng mm"), ("per_core", "Cuộn/1"),
                       ("metres", "Chạy số mét"), ("rolls", "Số cuộn"), ("total_metres", "Tổng mét"),
                       ("kl", "KL/cuộn"), ("total_kl", "Tổng KL"), ("note", "Note")])
