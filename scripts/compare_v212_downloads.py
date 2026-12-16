"""Prints a hash of each report download for one fixed database, so two checkouts can be compared byte for byte.

Run it in a checkout of v2.1.2 (97b3c86) and on this branch, then compare:

    mkdir /tmp/old && git archive 97b3c86 | tar -x -C /tmp/old
    (cd /tmp/old && python /path/to/scripts/compare_v212_downloads.py) > old.json
    python scripts/compare_v212_downloads.py > new.json
    python scripts/compare_v212_downloads.py --check old.json new.json

The file is a zip: every member is hashed except docProps/core.xml, which holds the time it was saved. `new.json` also
holds `all_day` (the Tất cả choice of Ngày), which must equal the old `draft_day`.
"""
import gc
import hashlib
import json
import os
import sys
import tempfile
import zipfile
from datetime import date
from pathlib import Path

sys.path.insert(0, os.getcwd())

from fastapi.testclient import TestClient  # noqa: E402

from hasc.db import create_user  # noqa: E402
from hasc.web.app import create_app  # noqa: E402
from hasc.web.security import hash_password  # noqa: E402
from tests.book_kit import Days  # noqa: E402

import unittest  # noqa: E402


def digest(content: bytes) -> str:
    with zipfile.ZipFile(__import__("io").BytesIO(content)) as z:
        parts = {name: hashlib.sha256(z.read(name)).hexdigest() for name in sorted(z.namelist()) if name != "docProps/core.xml"}
    return hashlib.sha256(json.dumps(parts, sort_keys=True).encode()).hexdigest()


class Fixture(Days, unittest.TestCase):
    def runTest(self):
        pass

    def run_all(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.addCleanup(gc.collect)
        db_path, photos = Path(tmp.name) / "hasc.db", Path(tmp.name) / "photos"
        photos.mkdir()
        app = create_app(db_path=db_path, photos_dir=photos)
        self.open_database(db_path)
        create_user(self.conn, "emp", hash_password("pass"), role="employee", active=1)
        client = TestClient(app)
        client.post("/api/login", json={"username": "emp", "password": "pass"})
        self.reviewed_day(date(2026, 12, 14), net=40)
        sheet, photo = self.sheet(date(2026, 12, 14), status="needs_review", page_no=2)
        self.roll(sheet, photo, 500)
        self.reviewed_day(date(2026, 12, 16), net=12.5)
        waiting, waiting_photo = self.sheet(date(2026, 12, 17), status="needs_review")
        self.roll(waiting, waiting_photo, 7)
        out = {}
        for key, url in (("checked_day", "/api/days/2026-12-14/report?clean=1"), ("draft_day", "/api/days/2026-12-14/report"),
                         ("all_day", "/api/days/2026-12-14/report?scope=all"),
                         ("checked_week", "/api/book?period=week&date=2026-12-14"),
                         ("checked_month", "/api/book?period=month&month=2026-12")):
            res = client.get(url)
            if res.status_code == 200:
                out[key] = digest(res.content)
        return out


def main(argv):
    if argv[:1] == ["--check"]:
        old, new = (json.loads(Path(p).read_text()) for p in argv[1:3])
        problems = [k for k in ("checked_day", "draft_day", "checked_week", "checked_month") if old.get(k) != new.get(k)]
        problems += [] if new.get("all_day") == old.get("draft_day") else ["all_day != old draft_day"]
        print("IDENTICAL" if not problems else f"DIFFERENT: {problems}")
        return 1 if problems else 0
    test = Fixture()
    result = test.run_all()
    test.doCleanups()
    print(json.dumps(result, indent=1, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
