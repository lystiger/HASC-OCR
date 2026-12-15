"""Screenshot the styled file pickers (Kế hoạch, correction, operator) from a scratch database with made-up data.

    PYTHONPATH=. python scripts/upload_shots.py [--out evidence/khsx-import] [--port 8766]

Needs `playwright` for Node on NODE_PATH, like scripts/khsx_walkthrough.py. The scratch folder is deleted at the end.
"""
import argparse
import os
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from khsx_walkthrough import wait_for
from hasc.db import create_sheet, create_user, get_connection
from hasc.web.security import hash_password
from scripts.tour_seed import mark_tour_seen
from tests.plan_kit import plan_xlsx, standard


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", default="evidence/khsx-import")
    parser.add_argument("--port", type=int, default=8766)
    args = parser.parse_args()
    out = Path(args.out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as scratch:
        root = Path(scratch)
        conn = get_connection(root / "hasc.db")
        for name, role in (("lan", "employee"), ("tho", "operator")):
            create_user(conn, name, hash_password("walkthrough"), role=role, active=1)
        mark_tour_seen(conn)
        sheet = create_sheet(conn, form="BMMT01-2022/HASC", machine="T1", production_date="2026-12-10", shift=1,
                             page_no=1, status="in_review", version=1)
        conn.close()
        workbook = root / "KHSX 11.12.xlsx"
        workbook.write_bytes(plan_xlsx(standard(), saved=datetime(2026, 12, 11, 3, 30, tzinfo=timezone.utc), tag="shot"))
        env = {**os.environ, "HASC_DB_PATH": str(root / "hasc.db"), "HASC_PHOTOS_DIR": str(root / "photos")}
        server = subprocess.Popen([sys.executable, "-m", "uvicorn", "hasc.web:create_app", "--factory", "--host", "127.0.0.1",
                                   "--port", str(args.port), "--log-level", "warning"], env=env)
        try:
            wait_for(f"http://127.0.0.1:{args.port}/login")
            node_path = subprocess.run(["npm", "root", "-g"], capture_output=True, text=True, check=True).stdout.strip()
            subprocess.run(["node", str(Path(__file__).with_name("upload_shots.js")), f"http://127.0.0.1:{args.port}",
                            str(out), str(workbook), str(sheet)], env={**os.environ, "NODE_PATH": node_path}, check=True)
        finally:
            server.terminate()
            server.wait(timeout=10)
    print("\n".join(sorted(p.name for p in out.glob("upload-*.png"))))


if __name__ == "__main__":
    main()
