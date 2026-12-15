"""Build made-up weight check data and take the Hồ sơ screenshots (decision 013 part 2, slice 1, acceptance 11).

    PYTHONPATH=. python scripts/weight_walkthrough.py [--out evidence/weight-check] [--port 8766]

It builds a sheet whose rolls cover every status (chưa kiểm, ok, over_limit, no_rule with both reasons, incomplete with a
field and with no photo time, two rolls sharing a roll code), serves the website from a scratch database and drives the
Playwright Chromium (needs `playwright` for Node on NODE_PATH). No real plan, customer or account is used; the scratch
folder is deleted at the end.
"""
import argparse
import os
import subprocess
import sys
import time
import urllib.request
from datetime import timedelta
from pathlib import Path

from PIL import Image, ImageDraw

from hasc.db import create_user
from hasc.web.security import hash_password
from scripts.tour_seed import mark_tour_seen
from tests.weight_kit import SENT, WeightDb

KHACH = "Bao bì An Phát"
LAP = "Nhựa Đông Á"


class Builder(WeightDb):
    def runTest(self):  # a TestCase needs one; the script uses only its builders
        pass


def photo(path):
    image = Image.new("RGB", (900, 600), "white")
    draw = ImageDraw.Draw(image)
    for y in range(60, 560, 32):
        draw.line((40, y, 860, y), fill=(60, 60, 60), width=2)
    for x in range(40, 880, 90):
        draw.line((x, 60, x, 540), fill=(60, 60, 60), width=2)
    image.save(path, "JPEG")


def build(builder, root):
    builder.plan({"customer": KHACH, "kl": 74.4}, {"customer": LAP, "kl": 49.7}, {"customer": LAP, "kl": 49.9},
                 {"customer": "Vạn Thành", "kl": 60}, {"customer": "Vạn Thành", "kl": 66},
                 {"customer": "Sao Mai", "kl": 80, "check": "ask"}, name="KHSX 12.11.xlsx")
    sheet, rows = builder.sheet(
        {"roll_code": "1", "customer": KHACH, "film_type": "PE trong", "net_kg": "74.0"},
        {"roll_code": "2", "customer": KHACH, "net_kg": "68.0"},  # over the limit
        {"roll_code": "2", "customer": LAP, "net_kg": "49.8"},  # the same code, another result: two lines agree
        {"roll_code": "3", "customer": "Vạn Thành", "net_kg": "61"},  # the lines disagree
        {"roll_code": "4", "customer": "Sao Mai", "net_kg": "70"},  # the only line has no effective value
        {"roll_code": "5", "customer": "Hoàng Gia", "net_kg": "70"},  # no line at all
        {"roll_code": "6", "customer": LAP, "net_kg": ("12,4", "doubt")},  # incomplete: net weight
        {"roll_code": "7", "customer": LAP, "no_photo": True},  # incomplete: no photo time
        {"roll_code": "8", "customer": LAP, "length_mm": "11"},  # ditto artefact under a different Dài
        sent=SENT, shift=2, page_no=1)
    builder.check(sheet)
    photo_id = builder.conn.execute("SELECT id FROM photos WHERE sheet_id = ?", (sheet,)).fetchone()[0]
    builder.row(sheet, 9, photo_id, {"roll_code": "9", "customer": LAP})  # no check yet
    shot = root / "photos" / "sheet.jpg"
    photo(shot)
    builder.conn.execute("UPDATE photos SET path = ? WHERE id = ?", (str(shot), photo_id))
    builder.conn.commit()
    return sheet


def wait_for(url):
    for _ in range(60):
        try:
            urllib.request.urlopen(url, timeout=1)
            return
        except Exception:
            time.sleep(0.5)
    raise SystemExit(f"server did not come up at {url}")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", default="evidence/weight-check")
    parser.add_argument("--port", type=int, default=8766)
    args = parser.parse_args()
    out = Path(args.out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    builder = Builder()
    builder.setUp()
    try:
        root = builder.root
        (root / "photos").mkdir()
        sheet = build(builder, root)
        create_user(builder.conn, "lan", hash_password("walkthrough"), role="employee")
        mark_tour_seen(builder.conn)
        env = {**os.environ, "HASC_DB_PATH": str(builder.db_path), "HASC_PHOTOS_DIR": str(root / "photos")}
        server = subprocess.Popen([sys.executable, "-m", "uvicorn", "hasc.web:create_app", "--factory", "--host",
                                   "127.0.0.1", "--port", str(args.port)], env=env, stdout=subprocess.DEVNULL,
                                  stderr=subprocess.DEVNULL)
        try:
            base = f"http://127.0.0.1:{args.port}"
            wait_for(f"{base}/login")
            node_path = subprocess.run(["npm", "root", "-g"], capture_output=True, text=True, check=True).stdout.strip()
            subprocess.run(["node", str(Path(__file__).with_name("weight_shots.js")), base, str(out), str(sheet)],
                           env={**os.environ, "NODE_PATH": node_path}, check=True)
        finally:
            server.terminate()
            server.wait(10)
    finally:
        builder.conn.close()
        builder.doCleanups()


if __name__ == "__main__":
    main()
