"""Build made-up KHSX data and take the Kế hoạch screenshots (decision 013 run A2, criterion 14).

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
from scripts.tour_seed import mark_tour_seen
from tests.plan_kit import KL_FORMULA, Formula, plan_xlsx, song_sao, standard

UTC = timezone.utc
CUSTOMERS = ("Công ty Nhựa Đông Á", "Bao bì An Phát", "Màng Bình Minh", "Vạn Thành", "Sao Mai Plastic", "Hoàng Gia")


def numbers(thickness, width, metres, rolls=10, kl=None, total_kl=None, total_metres=None, typed=False):
    """The eight numbers of a line as the workbook holds them: metres and KL/cuộn are formulas with their saved values,
    unless `typed` (or a given `kl`) means somebody typed the weight."""
    formula = (thickness - 1) * width * 0.92 * metres * 1e-6
    typed = typed or kl is not None
    kl = round(formula, 1) if kl is None else kl
    total_metres = rolls * (metres - 10) if total_metres is None else total_metres
    return (thickness, width, 1, Formula("=(L/K)+10", metres), rolls, total_metres,
            kl if typed else Formula(KL_FORMULA, kl), kl * rolls if total_kl is None else total_kl)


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
        standard(machine="T1", customer=CUSTOMERS[1], numbers=numbers(45, 1200, 1005)[:6] + (Formula(KL_FORMULA), 497)),
        standard(machine="T3", customer=CUSTOMERS[2], numbers=(*numbers(45, 1200, 1005)[:1], None, *numbers(45, 1200, 1005)[2:])),
        standard(machine="T6", customer=CUSTOMERS[3], numbers=numbers(45, 1000, 1005, total_kl=9999)),
        standard(machine="T1", customer=CUSTOMERS[4], numbers=numbers(40, 900, 950, total_kl=3000)),
        ["Tổng cộng"], ["Ghi chú: hết tháng"],
    ]
    return lines


def long_formula_plan():
    """One off-weight line whose KL formula is too long for a phone: the page has to wrap it inside its box."""
    terms = "+".join(f"0*A{n}" for n in range(1, 41))
    return plan_xlsx(standard(customer=CUSTOMERS[0], numbers=numbers(45, 1200, 1005)[:6] + (
        Formula(f"=SUM(G-1)*H*0.92*J*0.000001+SUM({terms})", 60.0), 600.0)), saved=datetime(2026, 12, 11, 3, 30, tzinfo=UTC), tag="long")


def build(root):
    conn = get_connection(root / "hasc.db")
    users = {name: create_user(conn, name, hash_password("walkthrough"), role=role, active=1)
             for name, role in (("lan", "employee"), ("minh", "admin"))}
    mark_tour_seen(conn)
    now = datetime(2026, 12, 11, 4, 0, tzinfo=UTC)
    saved = datetime(2026, 12, 11, 3, 30, tzinfo=UTC)
    song = [song_sao(machine="T6", customer=CUSTOMERS[1]), song_sao(machine="T6", customer=None),
            song_sao(machine="T6", customer=CUSTOMERS[2], numbers=(30, 1000, 1, 1000, 2, 40.0, 80.0))]
    first, _ = plan_store.store_file(conn, plan_xlsx(*big_plan(), song_sao_lines=song, saved=saved, tag="big"),
                                     "KHSX  20.07.xlsx", "web", users["lan"], now)
    second, _ = plan_store.store_file(conn, plan_xlsx(standard(), standard(numbers=numbers(45, 1200, 1005, kl=60.0)),
                                                      saved=saved - timedelta(days=45), tag="old"),
                                      "KHSX 27.10.xlsx", "folder", None, now - timedelta(days=45))
    plan_store.store_file(conn, b"PK\x03\x04 not a workbook", "loi.xlsx", "web", users["lan"], now + timedelta(minutes=5))
    plan_store.store_file(conn, long_formula_plan(), "KHSX 14.12 công thức dài.xlsx", "web", users["lan"], now + timedelta(minutes=7))
    plan_store.store_file(conn, plan_xlsx(standard(customer="Chờ nhập"), tag="wait"), "KHSX 13.12.xlsx", "folder",
                          None, now + timedelta(minutes=9))
    for _ in range(4):  # the oldest four: the big plan, the old plan, the broken file and the long formula; the fifth stays received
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
