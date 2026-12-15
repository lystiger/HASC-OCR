"""Made-up data for a UI audit: users, sheets in every status, rows with flags, photos, plans.
Run from the repo root: python <this file> <empty folder>. Users: minh (admin), lan (employee), an (operator),
boss (boss), moi (employee, has not seen the tour); password `walkthrough`."""
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

from PIL import Image, ImageDraw

sys.path.insert(0, ".")
from hasc.db import create_event, create_photo, create_row, create_sheet, create_user, get_connection, upsert_cell
from hasc.web.security import hash_password
from scripts import khsx_walkthrough as kw
from scripts.tour_seed import NEW_OFFICE_USER, mark_tour_seen

root = Path(sys.argv[1]); root.mkdir(parents=True, exist_ok=True)
photos = root / "photos"; photos.mkdir(exist_ok=True)
kw.build(root)  # plans + users lan (employee), minh (admin)
conn = get_connection(root / "hasc.db")
pw = hash_password("walkthrough")
an = create_user(conn, "an", pw, "operator", active=1)
create_user(conn, "boss", pw, "boss", active=1)
create_user(conn, NEW_OFFICE_USER, pw, "employee", active=1)  # has not seen the tour: for the tour screenshots
FORM = "BMMT01-2022/HASC"
today = datetime.now(timezone.utc).date()
n = 0
def photo(sheet_id):
    global n; n += 1
    img = Image.new("RGB", (1200, 1600), (238, 236, 228)); d = ImageDraw.Draw(img)
    for y in range(200, 1500, 60): d.line((80, y, 1120, y), fill=(150, 150, 150), width=2)
    d.text((100, 100), f"BAO CAO CHI TIET MAY THOI - mau {n}", fill=(20, 20, 20))
    name = f"demo{n}.jpg"; img.save(photos / name, quality=80)
    return create_photo(conn, sheet_id=sheet_id, path=str(photos / name), sha256=f"sha{n}", uploaded_by=an)
CUST = ["Bao bì An Phát", "Màng Bình Minh", "Vạn Thành", "Sao Mai Plastic", "Hoàng Gia"]
specs = [("T1", 1, "reviewed"), ("T6", 1, "needs_review"), ("T3", 2, "in_review"), ("T1", 2, "reading"),
         ("T6", 2, "received"), ("T3", 1, "failed"), ("T2", 3, "needs_review"), ("M2", 3, "reviewed")]
for i, (machine, shift, status) in enumerate(specs):
    day = (today - timedelta(days=i // 3)).isoformat()
    sid = create_sheet(conn, form=FORM, machine=machine, production_date=day, shift=shift, status=status)
    conn.execute("UPDATE sheets SET layout='form_a' WHERE id=?", (sid,)); conn.commit()
    pid = photo(sid)
    if status in ("received", "reading", "failed"):
        continue
    for pos in range(1, 7):
        rid = create_row(conn, sid, str(pos), pos, reviewed=int(status == "reviewed"))
        cells = {"machine": machine, "customer": CUST[(i + pos) % 5], "film_type": ["GT", "HCK", "IN", "PE"][pos % 4],
                 "thickness_mic": 40 + pos, "width_mm": 500 + 50 * pos, "length_mm": 1500, "gross_kg": 60 + pos,
                 "net_kg": 58.4 + pos}
        for f, v in cells.items():
            flag = "doubt" if (status != "reviewed" and pos == 2 and f == "net_kg") else \
                   "unreadable" if (pos == 4 and f == "thickness_mic" and status == "needs_review") else "none"
            upsert_cell(conn, rid, f, str(v) if flag != "unreadable" else None, source_photo_id=pid, flag=flag,
                        note="Số khó đọc" if flag != "none" else None)
admin = conn.execute("SELECT id FROM users WHERE username = 'minh'").fetchone()[0]
lan = conn.execute("SELECT id FROM users WHERE username = 'lan'").fetchone()[0]
boss = conn.execute("SELECT id FROM users WHERE username = 'boss'").fetchone()[0]
stamp = lambda minutes: (datetime.now(timezone.utc) - timedelta(minutes=minutes)).isoformat()
create_event(conn, admin, "account_add", field=f"user:{an}", new_value="operator", at=stamp(300))
create_event(conn, admin, "account_add", field=f"user:{lan}", new_value="employee", at=stamp(290))
create_event(conn, admin, "account_role", field=f"user:{lan}", old_value="employee", new_value="admin", at=stamp(200))
create_event(conn, admin, "account_logout", field=f"user:{an}", at=stamp(120))
create_event(conn, boss, "account_reset_request", field=f"user:{boss}", at=stamp(10))
mark_tour_seen(conn)  # every account but NEW_OFFICE_USER has seen the tour, so its overlay stays off other checks
conn.close(); print("seeded", root)
