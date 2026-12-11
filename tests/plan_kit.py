"""Made-up KHSX plan PDFs for the import tests. No real plan, customer or product appears anywhere."""

FIRST_CODE = 128


def _escape(data):
    return data.replace(b"\\", b"\\\\").replace(b"(", b"\\(").replace(b")", b"\\)")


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
        body = b"BT /F1 9 Tf 20 800 Td %d TL\n" % leading + b"T*\n".join(b"(" + _escape(encode(t)) + b") Tj\n" for t in page) + b"ET"
        objects.append(b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 842 842] /Contents %d 0 R "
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
    """One standard KHSX line. The defaults: thickness 45, width 1200, 1005 m a roll, 49,7 kg (formula 49.68)."""
    return "   ".join(part for part in (machine, customer, received, product, core, *numbers, note) if part)


def song_sao(machine="T1", customer="ACME", received="14.10", product="Song Sao", code="CT201",
             numbers=("30", "0", "1000", "0", "5", "1", "1000", "2", "27,5", "55"), note=""):
    """One Song Sao line: Dày, Ống, Rộng, Xẻ nắp, one set dao, then Số cuộn/1, mét, Chạy số cuộn, KL/1 cuộn, Tổng KL."""
    return "   ".join(part for part in (machine, customer, received, product, code, *numbers, note) if part)


SONG_SAO_HEADER = "Máy  Khách hàng  Dày  Ống  Rộng  Xẻ nắp  Set dao  Số cuộn/1  Chạy số mét  Chạy số cuộn  KL/1 cuộn  Tổng KL"
STANDARD_HEADER = "Máy  Khách hàng  nhận đơn  Sản phẩm  CT Mã số  Lõi  Dày mic  Rộng mm  Cuộn/1  Chạy số mét  Số cuộn  Tổng mét  KL/cuộn  Tổng KL  Note"
