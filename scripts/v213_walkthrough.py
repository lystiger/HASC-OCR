"""Build made-up data and take the v2.1.3 screenshots (Hồ sơ list, AI call page, one download place).

    PYTHONPATH=. python scripts/v213_walkthrough.py [--out evidence/v2.1.3] [--port 8767]

It builds a Zalo sheet (T6 rows and Máy Chia rows), a sheet with two Lệch cân, two sheets with a recheck waiting (one with an old OK, one with an old 1 lệch) and one
with no check, then two AI calls (one failed, one OK), serves the website from a scratch database and drives the
Playwright Chromium (needs `playwright` and `axe-core` for Node on NODE_PATH). No real plan, customer or account is
used; the scratch folder is deleted at the end.
"""
import argparse
import os
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

from hasc.db import create_user
from hasc.web.security import hash_password
from scripts.tour_seed import mark_tour_seen
from tests.weight_kit import NOW, SENT, WeightDb

KHACH = "Bao bì An Phát"


class Builder(WeightDb):
    def runTest(self):
        pass

    def ai_call(self, **fields):
        values = {"at": "2026-12-07T01:00:00.000000+00:00", "kind": "read", "model": "primary", "attempt": 1,
                  "prompt_hash": "abc123def456", "outcome": "ok", "latency_ms": 6500, "prompt_tokens": 12345,
                  "completion_tokens": 678, "cost_usd": 0.00483525, **fields}
        call_id = self.conn.execute(f"INSERT INTO ai_calls ({', '.join(values)}) VALUES ({', '.join('?' * len(values))})",
                                    tuple(values.values())).lastrowid
        self.conn.commit()
        return call_id


def build(b):
    row = {"customer": KHACH, "film_type": "PE trong", "thickness_mic": "45", "width_mm": "1200"}
    b.plan({"customer": KHACH, "kl": 74.4, "thickness": 45, "width": 1200})
    zalo, _ = b.sheet({**row, "machine": "T6", "net_kg": "74.4"}, {**row, "machine": "T6", "net_kg": "74.0"},
                      {**row, "machine": "Máy Chia", "net_kg": "90"}, {**row, "machine": "Máy Chia", "net_kg": "91"},
                      machine="", shift=1, page_no=1)
    b.check(zalo)
    over, _ = b.sheet({**row, "net_kg": "60"}, {**row, "net_kg": "88"}, {**row, "net_kg": "74.4"},
                      machine="T1", shift=1, page_no=2)
    b.check(over)
    # a recheck is waiting on sheets that already have a result: Đang tính… must win over their old OK / 1 lệch
    waiting, _ = b.sheet({**row, "net_kg": "74.4"}, machine="T3", shift=2, page_no=1)
    stale, _ = b.sheet({**row, "net_kg": "50"}, machine="T2", shift=2, page_no=4)
    for sheet in (waiting, stale):
        b.check(sheet)
        b.conn.execute("INSERT INTO weight_recheck (sheet_id, requested_at) VALUES (?, ?)", (sheet, NOW.isoformat()))
        b.conn.commit()
    b.conn.execute("UPDATE sheets SET status = 'reviewed' WHERE id = ?", (waiting,))  # the day has a confirmed sheet and others waiting
    b.conn.commit()
    b.sheet({**row, "customer": None}, machine="T1", shift=2, page_no=2)
    b.sheet({**row, "machine": "T6", "net_kg": "74.4"}, {**row, "machine": "Máy Chia", "net_kg": "50"},
            {**row, "machine": "T1"}, {**row, "machine": "T3"}, machine="", shift=2, page_no=3)
    photo = b.conn.execute("SELECT id FROM photos ORDER BY id LIMIT 1").fetchone()[0]
    ok = b.ai_call(photo_id=photo)
    failed = b.ai_call(photo_id=photo, outcome="transport_error", error="HTTP 503: Service Unavailable", cost_usd=None,
                       latency_ms=2100, prompt_tokens=None, completion_tokens=None, attempt=2)  # as the reader stores it
    return zalo, ok, failed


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
    parser.add_argument("--out", default="evidence/v2.1.3")
    parser.add_argument("--port", type=int, default=8767)
    args = parser.parse_args()
    out = Path(args.out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    builder = Builder()
    builder.setUp()
    status = 1
    try:
        root = builder.root
        (root / "photos").mkdir()
        zalo, ok, failed = build(builder)
        pw = hash_password("walkthrough")
        create_user(builder.conn, "lan", pw, role="employee")
        create_user(builder.conn, "minh", pw, role="admin")
        mark_tour_seen(builder.conn)
        env = {**os.environ, "HASC_DB_PATH": str(builder.db_path), "HASC_PHOTOS_DIR": str(root / "photos")}
        server = subprocess.Popen([sys.executable, "-m", "uvicorn", "hasc.web:create_app", "--factory", "--host",
                                   "127.0.0.1", "--port", str(args.port)], env=env, stdout=subprocess.DEVNULL,
                                  stderr=subprocess.DEVNULL)
        try:
            base = f"http://127.0.0.1:{args.port}"
            wait_for(f"{base}/login")
            node_path = subprocess.run(["npm", "root", "-g"], capture_output=True, text=True, check=True).stdout.strip()
            status = subprocess.run(["node", str(Path(__file__).with_name("v213_shots.js")), base, str(out), str(zalo),
                                     str(ok), str(failed)], env={**os.environ, "NODE_PATH": node_path}).returncode
        finally:
            server.terminate()
            server.wait(10)
    finally:
        builder.conn.close()
        builder.doCleanups()
    sys.exit(status)


if __name__ == "__main__":
    main()
