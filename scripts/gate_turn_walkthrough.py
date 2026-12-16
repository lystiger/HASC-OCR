"""Made-up flagged sheet for v2.1.5 gate-turn R2 and the screenshots of its Đã đúng alert.

    PYTHONPATH=. python scripts/gate_turn_walkthrough.py [--out evidence/v2.1.5] [--port 8768]

Serves the website from a scratch database (needs `playwright` for Node on NODE_PATH). No real photo or account.
"""
import argparse
import os
import subprocess
import sys
from pathlib import Path

from hasc.db import create_user
from hasc.web.security import hash_password
from scripts.tour_seed import mark_tour_seen
from scripts.weight_walkthrough import wait_for
from tests.test_zalo_gate import GateTest, front, vn


class Scratch(GateTest):
    def runTest(self):
        pass


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", default="evidence/v2.1.5")
    parser.add_argument("--port", type=int, default=8768)
    args = parser.parse_args()
    out = Path(args.out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    scratch = Scratch()
    scratch.setUp()
    try:
        row = scratch.deliver(vn(2026, 10, 19, 15))
        scratch.batch(front(day=17, month=11, shift=1))
        sheet = scratch.inbox(row)["sheet_id"]
        create_user(scratch.conn, "lan", hash_password("walkthrough"), role="employee")
        mark_tour_seen(scratch.conn)
        env = {**os.environ, "HASC_DB_PATH": str(scratch.db_path), "HASC_PHOTOS_DIR": str(scratch.photos)}
        server = subprocess.Popen([sys.executable, "-m", "uvicorn", "hasc.web:create_app", "--factory", "--host",
                                   "127.0.0.1", "--port", str(args.port)], env=env, stdout=subprocess.DEVNULL,
                                  stderr=subprocess.DEVNULL)
        try:
            base = f"http://127.0.0.1:{args.port}"
            wait_for(f"{base}/login")
            node_path = subprocess.run(["npm", "root", "-g"], capture_output=True, text=True, check=True).stdout.strip()
            subprocess.run(["node", str(Path(__file__).with_name("gate_turn_shots.js")), base, str(out), str(sheet)],
                           env={**os.environ, "NODE_PATH": node_path}, check=True)
        finally:
            server.terminate()
            server.wait(10)
    finally:
        scratch.doCleanups()


if __name__ == "__main__":
    main()
