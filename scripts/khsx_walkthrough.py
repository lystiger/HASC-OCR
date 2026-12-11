"""Build made-up KHSX data and take the Kế hoạch screenshots (decision 013 run A, criterion 14).

    PYTHONPATH=. python scripts/khsx_walkthrough.py [--out evidence/khsx-import] [--port 8765]

It imports plans through the real store and worker step, applies a Keep and a correction, withdraws one import, serves the
website from a scratch database and drives the Playwright Chromium (needs `playwright` for Node on NODE_PATH).
No real plan, customer or account is used; the scratch folder is deleted at the end.
"""
import argparse
import os
import subprocess
import sys
import tempfile
import time
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

from hasc import plan_store, plan_targets
from hasc.db import create_user, get_connection
from hasc.web.security import hash_password
from tests.plan_kit import STANDARD_HEADER, pdf_pages, standard

UTC = timezone.utc
CUSTOMERS = ("Công ty Nhựa Đông Á", "Bao bì An Phát", "Màng Bình Minh", "Vạn Thành", "Sao Mai Plastic", "Hoàng Gia")


def numbers(thickness, width, metres, rolls=10, kl=None, total_kl=None, total_metres=None):
    formula = (thickness - 1) * width * 0.92 * metres * 1e-6
    kl = round(formula, 1) if kl is None else kl
    total_metres = rolls * (metres - 10) if total_metres is None else total_metres
    text = lambda v: f"{v:g}".replace(".", ",")
    return (text(thickness), text(width), "1", text(metres), text(rolls), text(total_metres), text(kl),
            text(kl * rolls if total_kl is None else total_kl))


def big_plan():
    lines = []
    for n in range(24):
        thickness, width, metres = (30, 40, 45, 50, 60)[n % 5], (900, 1000, 1200, 1500)[n % 4], 800 + 25 * n
        lines.append(standard(machine=("T1", "T6", "T3")[n % 3], customer=CUSTOMERS[n % 6], numbers=numbers(thickness, width, metres)))
    lines += [
        standard(machine="T1", customer=CUSTOMERS[0], numbers=numbers(45, 1200, 1005, kl=60.0)),
        standard(machine="T6", customer=CUSTOMERS[1], numbers=numbers(40, 1000, 900, kl=45.2)),
        standard(machine="T1", customer=CUSTOMERS[2], numbers=numbers(50, 1500, 1100, kl=140.0)),
        standard(machine="T6", customer=CUSTOMERS[3], numbers=numbers(45, 1200, 1005, kl=97.6)),
        standard(machine="T3", customer=CUSTOMERS[4], numbers=numbers(20, 600, 1000, kl=13.5), note="13,5 kg/cuộn"),
        standard(machine="T1", customer=CUSTOMERS[5], numbers=numbers(45, 1200, 1005, total_metres=9000)),
        standard(machine="T6", customer=CUSTOMERS[0], numbers=numbers(400, 1200, 1005)),
        standard(machine="T1", customer=CUSTOMERS[1], numbers=("13", "14", "15", "1200", "1", "1005", "10", "10000", "49,7", "497")),
        standard(machine="T3", customer=CUSTOMERS[2], numbers=("45", "1200", "1", "1005", "10", "10000", "497")),
        standard(machine="T6", customer=CUSTOMERS[3], numbers=numbers(45, 1000, 1005, total_kl=9999)),
        standard(machine="T1", customer=CUSTOMERS[4], numbers=numbers(40, 900, 950, total_kl=3000)),
        "T2   Túi lớn. Số 2 90,0 cm 45 mic x 60,0 cm x 85,0 cm x 15 cm", "T3   Túi nhỏ 20 cm x 30 cm", "T9",
    ]
    return [["Ngay cap nhat: 11/12/2026 10:30", STANDARD_HEADER, *lines[:20]], lines[20:]]


def build(root):
    conn = get_connection(root / "hasc.db")
    users = {name: create_user(conn, name, hash_password("walkthrough"), role=role, active=1)
             for name, role in (("lan", "employee"), ("minh", "admin"))}
    now = datetime(2026, 12, 11, 4, 0, tzinfo=UTC)
    first, _ = plan_store.store_file(conn, pdf_pages(big_plan()), "KHSX 12.11.pdf", "web", users["lan"], now)
    second, _ = plan_store.store_file(conn, pdf_pages([["Ngay cap nhat: 27/10/2026 08:00", STANDARD_HEADER,
                                                         standard(), standard(numbers=numbers(45, 1200, 1005, kl=60.0))]]),
                                      "KHSX 27.10.pdf", "folder", None, now - timedelta(days=45))
    plan_store.store_file(conn, b"%PDF-1.4\nnot a plan", "loi.pdf", "web", users["lan"], now + timedelta(minutes=5))
    plan_store.store_file(conn, pdf_pages([[STANDARD_HEADER, standard(customer="Chờ nhập")]]), "KHSX 13.12.pdf", "folder",
                          None, now + timedelta(minutes=9))
    for _ in range(3):  # the oldest three: the big plan, the old plan and the broken file; the fourth stays received
        plan_store.import_next(conn)
    asks = conn.execute("SELECT * FROM plan_lines WHERE file_id = ? AND check_status = 'ask' ORDER BY id", (first,)).fetchall()
    plan_targets.keep_printed(conn, asks[0]["id"], asks[0]["version"], users["lan"], now + timedelta(hours=1))
    plan_targets.correct(conn, asks[1]["id"], asks[1]["version"], users["minh"], now + timedelta(hours=2), "45,8")
    plan_store.withdraw(conn, second, users["minh"], now + timedelta(hours=3))
    conn.close()


def wait_for(url, seconds=30):
    for _ in range(seconds * 10):
        try:
            urllib.request.urlopen(url, timeout=1)
            return
        except Exception:
            time.sleep(0.1)
    raise SystemExit(f"{url} did not answer")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", default="evidence/khsx-import")
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()
    out = Path(args.out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as scratch:
        root = Path(scratch)
        build(root)
        env = {**os.environ, "HASC_DB_PATH": str(root / "hasc.db"), "HASC_PHOTOS_DIR": str(root / "photos")}
        server = subprocess.Popen([sys.executable, "-m", "uvicorn", "hasc.web:create_app", "--factory", "--host", "127.0.0.1",
                                   "--port", str(args.port), "--log-level", "warning"], env=env)
        try:
            wait_for(f"http://127.0.0.1:{args.port}/login")
            node_path = subprocess.run(["npm", "root", "-g"], capture_output=True, text=True, check=True).stdout.strip()
            subprocess.run(["node", str(Path(__file__).with_name("khsx_shots.js")), f"http://127.0.0.1:{args.port}", str(out)],
                           env={**os.environ, "NODE_PATH": node_path}, check=True)
        finally:
            server.terminate()
            server.wait(timeout=10)
    print("\n".join(sorted(p.name for p in out.glob("*.png"))))


if __name__ == "__main__":
    main()
