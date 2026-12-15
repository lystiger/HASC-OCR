"""Adds one confirmed sheet from February 2023 to a demo database, so the office screen's Năm list has to reach back to it.
Run after scripts/ui_seed.py:  python scripts/book_old_sheet.py <folder given to ui_seed.py>"""
import sys
from pathlib import Path

sys.path.insert(0, ".")
from hasc.db import create_photo, create_row, create_sheet, get_connection, upsert_cell

conn = get_connection(Path(sys.argv[1]) / "hasc.db")
an = conn.execute("SELECT id FROM users WHERE username = 'an'").fetchone()[0]
sheet = create_sheet(conn, form="BMMT01-2022/HASC", machine="T1", production_date="2023-02-10", shift=1, page_no=1, status="reviewed")
photo = create_photo(conn, sheet_id=sheet, path="old.jpg", sha256="old-2023", uploaded_by=an)
row = create_row(conn, sheet, "1", 1)
for field, value in {"customer": "Alpha", "film_type": "GT", "thickness_mic": 40, "width_mm": 500, "length_mm": 1500, "net_kg": 12.5}.items():
    upsert_cell(conn, row, field, str(value), source_photo_id=photo)
