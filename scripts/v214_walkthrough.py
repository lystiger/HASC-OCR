"""Build made-up weight data for v2.1.4 and take the Hồ sơ popover screenshots (kg per metre x Dài).

    PYTHONPATH=. python scripts/v214_walkthrough.py [--out evidence/v2.1.4] [--port 8767]

The sheet reproduces the PC sheet 15 rows of the spec with a made-up customer: HD GT 52x520 (line 4020 m, 98.08 kg)
rolls of 3190 m, QM 60x555 (two lines that agree) rolls of 2970 m, one light roll, one key whose plan line has no metres
and one whose lines disagree. Serves the website from a scratch database and drives the Playwright Chromium (needs
`playwright` and `axe-core` for Node on NODE_PATH). No real plan, customer or account is used.
"""
import argparse
import os
import subprocess
import sys
from pathlib import Path

from hasc.db import create_user
from hasc.web.security import hash_password
from scripts.tour_seed import mark_tour_seen
from scripts.weight_walkthrough import Builder, photo, wait_for
from tests.weight_kit import SENT

KHACH = "Bao bì An Phát"


def build(builder, root):
    hd, qm = {"thickness": 52, "width": 520}, {"thickness": 60, "width": 555}
    builder.plan({"customer": KHACH, "kl": 98.08, "metres": 4020, "code": "HD-GT", **hd},
                 {"customer": KHACH, "kl": 83.45, "metres": 2770, "code": "CT1-03BH", **qm},
                 {"customer": KHACH, "kl": 89.47, "metres": 2970, "code": "CT1-03BH", **qm},
                 {"customer": "Vạn Thành", "kl": 98.08, "metres": None, "code": "HD-GT", **hd},
                 {"customer": "Sao Mai", "kl": 30.0, "metres": 1000, **hd}, {"customer": "Sao Mai", "kl": 32.0, "metres": 1000, **hd},
                 name="KHSX 12.26.xlsx")
    base = {"film_type": "HD GT", "thickness_mic": "52", "width_mm": "520", "length_mm": "3190"}
    qm_row = {"film_type": "QM", "thickness_mic": "60", "width_mm": "555", "length_mm": "2970"}
    sheet, _ = builder.sheet(
        {**base, "roll_code": "1", "customer": KHACH, "net_kg": "77.2"},
        {**base, "roll_code": "2", "customer": KHACH, "net_kg": "78.6"},
        {**qm_row, "roll_code": "3", "customer": KHACH, "net_kg": "88.6"},
        {**qm_row, "roll_code": "4", "customer": KHACH, "net_kg": "89.8"},
        {**base, "roll_code": "5", "customer": KHACH, "net_kg": "70.0"},
        {**base, "roll_code": "6", "customer": "Vạn Thành", "net_kg": "78.6"},
        {**base, "roll_code": "7", "customer": "Sao Mai", "net_kg": "78.6"},
        sent=SENT, shift=2, page_no=15)
    builder.check(sheet)
    photo_id = builder.conn.execute("SELECT id FROM photos WHERE sheet_id = ?", (sheet,)).fetchone()[0]
    shot = root / "photos" / "sheet.jpg"
    photo(shot)
    builder.conn.execute("UPDATE photos SET path = ? WHERE id = ?", (str(shot), photo_id))
    builder.conn.commit()
    return sheet


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", default="evidence/v2.1.4")
    parser.add_argument("--port", type=int, default=8767)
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
            subprocess.run(["node", str(Path(__file__).with_name("v214_shots.js")), base, str(out), str(sheet)],
                           env={**os.environ, "NODE_PATH": node_path}, check=True)
        finally:
            server.terminate()
            server.wait(10)
    finally:
        builder.conn.close()
        builder.doCleanups()


if __name__ == "__main__":
    main()
