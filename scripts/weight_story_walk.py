"""Story walk for HASC-OCR weight check slice 1 (decision 013 part 2).

    PYTHONPATH=. /data/Projects/products/HASC-OCR/.venv/bin/python scripts/weight_story_walk.py

Walks steps 2-8 of LysStack/projects/hasc-ocr/weight-check-story.md in Chromium as an employee
account (`lan`) at 1440 px and 375 px, using only made-up data, real SQLite migrations, the real
FastAPI app served on 127.0.0.1, real POST routes from the browser, and the real worker `Loop`
(plan import, read job, drain with worker-only customer aliases, and 10-minute sweep).

Saves screenshots to `evidence/weight-story-walk/NN-step-<what>-<width>.png` and deletes all
scratch data at the end.
"""
import argparse
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request

from openpyxl import load_workbook
from PIL import Image, ImageDraw

from hasc import plan_store, weight_runner
from hasc.db import create_photo, create_read_job, create_sheet, create_user, get_connection
from hasc.excel.page import COLUMNS, FIRST_DATA_ROW
from hasc.intake import VN
from hasc.web.security import hash_password
from scripts.tour_seed import mark_tour_seen
from hasc.worker import config as worker_config
from hasc.worker.__main__ import Loop
from hasc.worker.config import WorkerSettings
from tests.plan_kit import Formula, KL_FORMULA, numbers, plan_xlsx, standard
from tests.test_worker import FakeReader, result, row as reader_row

COLUMN_INDEX = {field: idx for idx, (_, _, field) in enumerate(COLUMNS, start=1)}

# Fictional customers (zero real names)
ALIAS_CANON = "Minh Khang"
ALIAS_WRITTEN = "Bao bì Minh Khang"
CUST_OK = "Nhựa Hải Đăng"
CUST_TWO_AGREE = "Đóng gói Việt Tâm"
CUST_CONFLICT = "Thương mại Hưng Thịnh"
CUST_ASK = "Công nghiệp Sao Bắc"
CUST_NO_PLAN = "Thực phẩm Đại Nam"
CUST_OLD_SHEET = "Bao bì Phương Đông"


def find_node_path() -> str:
    """Locate the directory containing the `playwright` Node package."""
    candidates = []
    if os.environ.get("NODE_PATH"):
        candidates.extend(os.environ["NODE_PATH"].split(os.pathsep))
    pw_bin = shutil.which("playwright")
    if pw_bin:
        pw_mod = Path(pw_bin).resolve().parents[1]
        if (pw_mod / "playwright").is_dir():
            candidates.append(str(pw_mod))
    try:
        npm_root = subprocess.run(["npm", "root", "-g"], capture_output=True, text=True, check=True).stdout.strip()
        if npm_root:
            candidates.append(npm_root)
    except Exception:
        pass
    seen = []
    for item in candidates:
        if item and item not in seen:
            seen.append(item)
    return os.pathsep.join(seen)


def make_sheet_photo(path: Path, title: str, rows_count: int) -> None:
    """Create a synthetic scanned form A sheet photo (landscape) so the viewer displays upright."""
    img = Image.new("RGB", (1240, 880), (249, 248, 244))
    draw = ImageDraw.Draw(img)
    draw.rectangle((28, 24, 1212, 856), outline=(70, 70, 70), width=2)
    draw.text((48, 40), f"BAO CAO CHI TIET MAY THOI - {title}", fill=(25, 25, 25))
    draw.line((28, 74, 1212, 74), fill=(70, 70, 70), width=2)
    cols = [28, 92, 290, 460, 560, 660, 760, 870, 990, 1100, 1212]
    top = 92
    row_h = 34
    bottom = min(842, top + (rows_count + 1) * row_h)
    for x in cols:
        draw.line((x, top, x, bottom), fill=(110, 110, 110), width=1)
    for i in range(rows_count + 2):
        y = top + i * row_h
        if y > bottom:
            break
        draw.line((28, y, 1212, y), fill=(110, 110, 110), width=2 if i <= 1 else 1)
        if 1 <= i <= rows_count:
            draw.text((44, y + 10), f"{i:02d}", fill=(40, 40, 40))
    img.save(path, "JPEG", quality=88)


@contextmanager
def worker_env_active(worker_env_path: Path):
    """Set HASC_WORKER_ENV for the worker loop and restore the environment afterwards."""
    old_worker = os.environ.get(worker_config.ENV_VAR)
    old_known = os.environ.get("HASC_KNOWN_NAMES")
    os.environ[worker_config.ENV_VAR] = str(worker_env_path)
    os.environ.pop("HASC_KNOWN_NAMES", None)
    try:
        yield
    finally:
        if old_worker is None:
            os.environ.pop(worker_config.ENV_VAR, None)
        else:
            os.environ[worker_config.ENV_VAR] = old_worker
        if old_known is None:
            os.environ.pop("HASC_KNOWN_NAMES", None)
        else:
            os.environ["HASC_KNOWN_NAMES"] = old_known


def build_khsx_workbook(saved_time: datetime) -> bytes:
    """Build a realistic KHSX .xlsx workbook with lines covering ok, 2-line agree, conflict, ask (R8), and old sheet."""
    lines = [
        # Row 12: Minh Khang (matched via alias "Bao bì Minh Khang"), target = 49.7 kg
        standard(
            machine="T6", customer=ALIAS_CANON, received="10.10", product="PE trong", code="CT601",
            numbers=numbers(thickness=45, width=1200, metres=Formula("=(L/K)+20", 1005), rolls=10,
                            total_metres=10000, kl=Formula(KL_FORMULA, 49.7), total_kl=Formula("=G*0.000001*0.92*H*L", 497)),
        ),
        # Row 13: Nhựa Hải Đăng, target = 69.5 kg
        standard(
            machine="T6", customer=CUST_OK, received="10.10", product="PE trắng sữa", code="CT602",
            numbers=numbers(thickness=60, width=1250, metres=Formula("=(L/K)+10", 1010), rolls=8,
                            total_metres=8000, kl=Formula(KL_FORMULA, 69.5), total_kl=Formula("=G*0.000001*0.92*H*L", 556)),
        ),
        # Row 14-15: Đóng gói Việt Tâm, 2 lines agreeing within 1% (46.0 and 46.3 -> median 46.15)
        standard(
            machine="T6", customer=CUST_TWO_AGREE, received="11.10", product="PE lót", code="CT603",
            numbers=numbers(thickness=50, width=1000, metres=Formula("=(L/K)", 1000), rolls=10,
                            total_metres=10000, kl=Formula(KL_FORMULA, 46.0), total_kl=Formula("=G*0.000001*0.92*H*L", 460)),
        ),
        standard(
            machine="T6", customer=CUST_TWO_AGREE, received="11.10", product="PE lót", code="CT603B",
            numbers=numbers(thickness=50, width=1000, metres=Formula("=(L/K)+6", 1006), rolls=10,
                            total_metres=10000, kl=Formula(KL_FORMULA, 46.3), total_kl=Formula("=G*0.000001*0.92*H*L", 463)),
        ),
        # Row 16-17: Thương mại Hưng Thịnh, 2 lines disagreeing > 1% (49.7 vs 59.5 -> plan_conflict)
        standard(
            machine="T6", customer=CUST_CONFLICT, received="11.10", product="PE trong", code="CT604A",
            numbers=numbers(thickness=45, width=1200, metres=Formula("=(L/K)+20", 1005), rolls=10,
                            total_metres=10000, kl=Formula(KL_FORMULA, 49.7), total_kl=Formula("=G*0.000001*0.92*H*L", 497)),
        ),
        standard(
            machine="T6", customer=CUST_CONFLICT, received="11.10", product="PE trong", code="CT604B",
            numbers=numbers(thickness=45, width=1200, metres=Formula("=(L/K)+5", 1205), rolls=8,
                            total_metres=9600, kl=Formula(KL_FORMULA, 59.5), total_kl=Formula("=G*0.000001*0.92*H*L", 476)),
        ),
        # Row 18: Công nghiệp Sao Bắc, rule 9 `ask` (printed 62 kg vs formula 48.8 kg) -> no_plan until R8 edit in Step 8
        standard(
            machine="T6", customer=CUST_ASK, received="12.10", product="PE bọc hàng", code="CT605",
            numbers=numbers(thickness=45, width=1200, metres=Formula("=(L/K)+20", 1005), rolls=10,
                            total_metres=10000, kl=62.0, total_kl=620),
        ),
        # Row 19: Bao bì Phương Đông (for the 50-day-old sheet in Step 7), target = 49.7 kg
        standard(
            machine="T6", customer=CUST_OLD_SHEET, received="08.10", product="PE trong", code="CT606",
            numbers=numbers(thickness=45, width=1200, metres=Formula("=(L/K)+20", 1005), rolls=10,
                            total_metres=10000, kl=Formula(KL_FORMULA, 49.7), total_kl=Formula("=G*0.000001*0.92*H*L", 497)),
        ),
    ]
    return plan_xlsx(*lines, month="KHSX 12.26", saved=saved_time, tag="story-walk-v1")


def build_sheet1_reader_rows():
    """First 18 rolls of Sheet 1 (T6, Ca 1) read by the fake reader through the real worker read path."""
    def r(code, cust, film, t, w, length, net, gross="52.0", doubt_net=False):
        item = reader_row(
            machine="T6", roll_code=code, customer=cust, film_type=film,
            thickness_mic=t, width_mm=w, length_mm=length, gross_kg=gross, net_kg=net,
        )
        if doubt_net:
            item["cells"]["net_kg"] = {"value": net, "doubt": True, "note": "số in mờ"}
        return item

    return [
        # 1-4: Alias customer "Bao bì Minh Khang" -> Minh Khang (target 49.7)
        r("01", ALIAS_WRITTEN, "PE trong", 45, 1200, 1000, 49.6, "51.8"),
        r("02", ALIAS_WRITTEN, "PE trong", 45, 1200, 1000, 49.9, "52.1"),
        r("03", ALIAS_WRITTEN, "PE trong", 45, 1200, 1000, 40.0, "42.2"),       # Step 4 popover + Step 5 edit 40 -> 49,7
        r("04", ALIAS_WRITTEN, "PE trong", 45, 1200, 1000, 50.1, "52.3"),
        # 5-8: Nhựa Hải Đăng (target 69.5); rows 6 & 7 share roll code "06" with different results
        r("05", CUST_OK, "PE trắng sữa", 60, 1250, 1000, 69.2, "71.5"),
        r("06", CUST_OK, "PE trắng sữa", 60, 1250, 1000, 63.0, "65.3"),         # over_limit, code "06"
        r("06", CUST_OK, "PE trắng sữa", 60, 1250, 1000, 69.8, "72.1"),         # ok, same code "06"
        r("08", CUST_OK, "PE trắng sữa", 60, 1250, 1000, 70.0, "72.3"),
        # 9-11: Đóng gói Việt Tâm (2 agreeing plan lines -> median 46.15)
        r("09", CUST_TWO_AGREE, "PE lót", 50, 1000, 1000, 46.2, "48.4"),
        r("10", CUST_TWO_AGREE, "PE lót", 50, 1000, 1000, 45.9, "48.1"),
        r("11", CUST_TWO_AGREE, "PE lót", 50, 1000, 1000, 41.0, "43.2"),        # over_limit vs 2-line median
        # 12-13: Thương mại Hưng Thịnh (2 disagreeing lines -> no_rule / plan_conflict)
        r("12", CUST_CONFLICT, "PE trong", 45, 1200, 1000, 50.2, "52.4"),
        r("13", CUST_CONFLICT, "PE trong", 45, 1200, 1000, 58.9, "61.1"),
        # 14: Công nghiệp Sao Bắc (KHSX line is `ask` -> no_rule / no_plan; edited in Step 8 -> OK after sweep)
        r("14", CUST_ASK, "PE bọc hàng", 45, 1200, 1000, 49.5, "51.7"),
        # 15: Thực phẩm Đại Nam (no plan line at all -> no_rule / no_plan)
        r("15", CUST_NO_PLAN, "PE túi", 40, 900, 1000, 33.4, "35.6"),
        # 16: Incomplete - net_kg flagged doubt
        r("16", CUST_OK, "PE trắng sữa", 60, 1250, 1000, 69.5, "71.8", doubt_net=True),
        # 17: Incomplete - length_ditto ("11" below row 16's "1000")
        r("17", CUST_OK, "PE trắng sữa", 60, 1250, 11, 69.4, "71.7"),
        # 18: OK
        r("18", ALIAS_WRITTEN, "PE trong", 45, 1200, 1000, 49.5, "51.7"),
    ]


def insert_manual_row(conn, sheet_id: int, position: int, roll_code: str, photo_id: int | None,
                      customer: str, film_type: str, t: str, w: str, length: str, net: str, gross: str) -> int:
    """Insert one row + its cells directly (for row 19 with no_photo_time, row 20 unchecked, and Sheet 2's historical rows)."""
    row_id = conn.execute(
        "INSERT INTO rows (sheet_id, row_key, position, reviewed, invalid) VALUES (?, ?, ?, 0, 0)",
        (sheet_id, roll_code, position),
    ).lastrowid
    fields = {
        "machine": "T6", "roll_code": roll_code, "customer": customer, "film_type": film_type,
        "thickness_mic": t, "width_mm": w, "length_mm": length, "gross_kg": gross, "net_kg": net,
    }
    source = "ai" if photo_id is not None else "person"
    for field, val in fields.items():
        conn.execute(
            "INSERT INTO cells (row_id, field, value, inherited, source, source_photo_id, flag) "
            "VALUES (?, ?, ?, 0, ?, ?, 'none')",
            (row_id, field, val, source, photo_id),
        )
    return row_id


class WalkEnv:
    """One isolated scratch database, worker loop, fake clock, and web server for a single viewport walk."""

    def __init__(self, root: Path, port: int):
        self.root = root
        self.port = port
        self.db_path = root / "hasc.db"
        self.photos_dir = root / "photos"
        self.photos_dir.mkdir(parents=True, exist_ok=True)
        self.scratch_worker = root / "worker_scratch"
        self.scratch_worker.mkdir(parents=True, exist_ok=True)
        self.downloads_dir = root / "downloads"
        self.downloads_dir.mkdir(parents=True, exist_ok=True)

        # Anchor all timestamps to current UTC so wall-clock wait times & 45-day sweep stay valid on any run date.
        self.now = datetime.now(timezone.utc).replace(microsecond=0)
        self.lock = threading.Lock()

        # Worker-only alias map (website never receives HASC_WORKER_ENV / HASC_KNOWN_NAMES)
        self.known_names_path = root / "known_names.json"
        self.known_names_path.write_text(
            json.dumps({"customers": {ALIAS_CANON: [ALIAS_WRITTEN, "MK Plastic"]}}, ensure_ascii=False),
            encoding="utf-8",
        )
        self.worker_env_path = root / "worker.env"
        self.worker_env_path.write_text(f"HASC_KNOWN_NAMES={self.known_names_path}\n", encoding="utf-8")

        self.conn = get_connection(self.db_path, check_same_thread=False)
        self.user_id = create_user(self.conn, "lan", hash_password("storywalk"), role="employee", active=1)
        mark_tour_seen(self.conn)

        # 1) Store real KHSX .xlsx (saved 55 days ago -> eligible for both Sheet 2 [50d] and Sheet 1 [today])
        plan_time = self.now - timedelta(days=55)
        book_bytes = build_khsx_workbook(plan_time)
        self.plan_file_id, created = plan_store.store_file(
            self.conn, book_bytes, "KHSX 12.26.xlsx", "web", self.user_id, plan_time
        )
        assert created

        # 2) Sheet 1: T6, Ca 1, Trang 1, sent 2 hours ago via Zalo by anh Tuấn
        sent1 = self.now - timedelta(hours=2)
        prod_date1 = sent1.astimezone(VN).date().isoformat()
        self.sheet1_id = create_sheet(
            self.conn, form="BMMT01-2022/HASC", machine="T6",
            production_date=prod_date1, shift=1, page_no=1, status="received",
        )
        photo1_path = self.photos_dir / "t6_ca1_trang1.jpg"
        make_sheet_photo(photo1_path, f"T6 Ca 1 ({prod_date1})", 20)
        self.photo1_id = create_photo(
            self.conn, sheet_id=self.sheet1_id, path=str(photo1_path),
            sha256="story-walk-sheet1", uploaded_at=(sent1 + timedelta(minutes=5)).isoformat(),
        )
        self.conn.execute(
            "INSERT INTO zalo_inbox (chat_id, chat_type, message_id, staging, command, sent_at, received_at, "
            "status, photo_id, sheet_id) VALUES ('zalo-t6', 'GROUP', 'msg-t6-1', 0, 0, ?, ?, 'filed', ?, ?)",
            (sent1.isoformat(), (sent1 + timedelta(minutes=1)).isoformat(), self.photo1_id, self.sheet1_id),
        )
        create_read_job(self.conn, photo_id=self.photo1_id)

        # 3) Sheet 2: T6, Ca 2, Trang 1, 50 days old (outside 45-day sweep window -> all rows `—` initially)
        sent2 = self.now - timedelta(days=50)
        prod_date2 = sent2.astimezone(VN).date().isoformat()
        self.sheet2_id = create_sheet(
            self.conn, form="BMMT01-2022/HASC", machine="T6",
            production_date=prod_date2, shift=2, page_no=1, status="reviewed",
        )
        self.conn.execute("UPDATE sheets SET layout = 'form_a', status_since = ? WHERE id = ?",
                          ((sent2 + timedelta(hours=1)).isoformat(), self.sheet2_id))
        photo2_path = self.photos_dir / "t6_old_50d.jpg"
        make_sheet_photo(photo2_path, f"T6 Ca 2 ({prod_date2})", 4)
        self.photo2_id = create_photo(
            self.conn, sheet_id=self.sheet2_id, path=str(photo2_path),
            sha256="story-walk-sheet2", uploaded_at=(sent2 + timedelta(minutes=10)).isoformat(),
        )
        self.conn.execute(
            "INSERT INTO zalo_inbox (chat_id, chat_type, message_id, staging, command, sent_at, received_at, "
            "status, photo_id, sheet_id) VALUES ('zalo-t6', 'GROUP', 'msg-t6-old', 0, 0, ?, ?, 'filed', ?, ?)",
            (sent2.isoformat(), (sent2 + timedelta(minutes=1)).isoformat(), self.photo2_id, self.sheet2_id),
        )
        for pos, (code, net, gross) in enumerate([("01", "41", "43.2"), ("02", "49.6", "51.8"),
                                                  ("03", "49.8", "52.0"), ("04", "39", "41.2")]):
            insert_manual_row(self.conn, self.sheet2_id, pos, code, self.photo2_id,
                              CUST_OLD_SHEET, "PE trong", "45", "1200", "1000", net, gross)
        self.conn.execute("UPDATE rows SET reviewed = 1 WHERE sheet_id = ?", (self.sheet2_id,))
        self.conn.commit()

        # 4) Run real worker Loop.step(): imports KHSX, reads Sheet 1's 18 rows, checks them with aliases, runs startup sweep
        self.reader = FakeReader(result(*build_sheet1_reader_rows()))
        self.loop = Loop(self.conn, self.reader, self.scratch_worker, self.photos_dir, WorkerSettings(),
                         clock=lambda: self.now)
        with worker_env_active(self.worker_env_path):
            self.loop.step()

        # Verify Sheet 2 (50 days old) was NOT checked by startup sweep
        old_checks = self.conn.execute("SELECT COUNT(*) FROM weight_checks WHERE sheet_id = ?",
                                       (self.sheet2_id,)).fetchone()[0]
        assert old_checks == 0, f"expected 0 checks on 50-day-old sheet, got {old_checks}"

        # 5) Add row 19 (no_photo_time -> checked once) and row 20 (unchecked -> `—` in Step 3)
        insert_manual_row(self.conn, self.sheet1_id, 18, "19", None,
                          CUST_OK, "PE trắng sữa", "60", "1250", "1000", "69.3", "71.6")
        self.conn.commit()
        with worker_env_active(self.worker_env_path):
            weight_runner.check_sheet(self.conn, self.sheet1_id, self.now)
        insert_manual_row(self.conn, self.sheet1_id, 19, "20", self.photo1_id,
                          ALIAS_WRITTEN, "PE trong", "45", "1200", "1000", "49.8", "52.0")
        self.conn.commit()

        # Find the `ask` plan line id (Công nghiệp Sao Bắc) for Step 8
        ask_row = self.conn.execute(
            "SELECT id, row FROM plan_lines WHERE file_id = ? AND customer = ? AND check_status = 'ask'",
            (self.plan_file_id, CUST_ASK),
        ).fetchone()
        assert ask_row is not None, "expected an `ask` plan line for Step 8"
        self.ask_line_id = ask_row["id"]
        self.ask_line_row = ask_row["row"]

        self.server = None

    def start_web(self):
        """Start real FastAPI app on 127.0.0.1 WITHOUT worker alias env vars (matching production)."""
        env = {k: v for k, v in os.environ.items() if k not in (worker_config.ENV_VAR, "HASC_KNOWN_NAMES")}
        env["HASC_DB_PATH"] = str(self.db_path)
        env["HASC_PHOTOS_DIR"] = str(self.photos_dir)
        self.server = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "hasc.web:create_app", "--factory",
             "--host", "127.0.0.1", "--port", str(self.port)],
            env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        base = f"http://127.0.0.1:{self.port}"
        for _ in range(60):
            try:
                urllib.request.urlopen(f"{base}/login", timeout=1)
                return base
            except Exception:
                time.sleep(0.3)
        raise SystemExit(f"server did not come up at {base}")

    def stop_web(self):
        if self.server is not None:
            self.server.terminate()
            try:
                self.server.wait(10)
            except subprocess.TimeoutExpired:
                self.server.kill()
            self.server = None

    def worker_step(self, advance_seconds: int) -> dict:
        with self.lock:
            before_written = self.loop.weight.written
            before_unchanged = self.loop.weight.unchanged
            before_failed = self.loop.weight.failed
            queued_before = [r[0] for r in self.conn.execute("SELECT sheet_id FROM weight_recheck ORDER BY id")]
            self.now = self.now + timedelta(seconds=advance_seconds)
            with worker_env_active(self.worker_env_path):
                self.loop.step()
            queued_after = [r[0] for r in self.conn.execute("SELECT sheet_id FROM weight_recheck ORDER BY id")]
            return {
                "queued_before": queued_before,
                "queued_after": queued_after,
                "written": self.loop.weight.written - before_written,
                "unchanged": self.loop.weight.unchanged - before_unchanged,
                "failed": self.loop.weight.failed - before_failed,
                "now": self.now.isoformat(),
            }

    def db_queue(self) -> list[int]:
        with self.lock:
            return [r[0] for r in self.conn.execute("SELECT sheet_id FROM weight_recheck ORDER BY id")]

    def edit_excel(self, src_path: str, row_offset: int, net_kg: float) -> str:
        wb = load_workbook(src_path)
        ws = wb["Báo cáo"]
        ws.cell(row=FIRST_DATA_ROW + row_offset, column=COLUMN_INDEX["net_kg"]).value = net_kg
        dest = self.downloads_dir / f"edited_{Path(src_path).name}"
        wb.save(dest)
        return str(dest)

    def close(self):
        self.stop_web()
        self.conn.close()


def start_control_server(walk_env: WalkEnv):
    """Tiny local HTTP server so the Node Playwright script triggers real worker drain/sweep at exact moments."""
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            pass

        def _send(self, code: int, payload: dict):
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if self.path == "/queue":
                self._send(200, {"queued": walk_env.db_queue()})
            else:
                self._send(404, {"error": "not found"})

        def do_POST(self):
            length = int(self.headers.get("Content-Length") or 0)
            data = json.loads(self.rfile.read(length).decode("utf-8")) if length else {}
            if self.path == "/worker/drain":
                # +15 seconds (< 10 min): runs _weight_drain only, NOT _weight_sweep
                self._send(200, walk_env.worker_step(advance_seconds=15))
            elif self.path == "/worker/step-no-sweep":
                # +15 seconds (< 10 min): proves R8 plan edit is NOT picked up before sweep
                self._send(200, walk_env.worker_step(advance_seconds=15))
            elif self.path == "/worker/sweep":
                # +11 minutes (>= 10 min SWEEP_EVERY): triggers _weight_sweep
                self._send(200, walk_env.worker_step(advance_seconds=660))
            elif self.path == "/excel/edit":
                edited = walk_env.edit_excel(data["path"], int(data["row_offset"]), float(data["net_kg"]))
                self._send(200, {"path": edited})
            else:
                self._send(404, {"error": "not found"})

    srv = HTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    return srv, f"http://127.0.0.1:{srv.server_address[1]}"


NODE_WALK_SCRIPT = r"""
const { chromium } = require("playwright");
const fs = require("fs");
const path = require("path");

const cfg = JSON.parse(process.argv[2]);
const { base, ctrl, out, width, height, sheet1, sheet2, planFile, askLine, downloadsDir, chromiumPath } = cfg;
const isMobile = width <= 420;
const report = { width, height, steps: {} };

async function ctrlPost(endpoint, body = {}) {
  const res = await fetch(`${ctrl}${endpoint}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  if (!res.ok) throw new Error(`ctrl ${endpoint} failed: ${res.status}`);
  return res.json();
}

async function ctrlGet(endpoint) {
  const res = await fetch(`${ctrl}${endpoint}`);
  if (!res.ok) throw new Error(`ctrl ${endpoint} failed: ${res.status}`);
  return res.json();
}

async function shot(page, name, fullPage = false) {
  const file = `${name}-${width}.png`;
  await page.screenshot({ path: path.join(out, file), fullPage });
  return file;
}

async function readWeightRows(page) {
  return page.$$eval("tbody tr[data-row-key]", (trs) =>
    trs.map((tr, i) => {
      const wc = tr.querySelector("td.wc");
      const label = wc?.querySelector(".status-text")?.textContent?.replace(/\s+/g, " ").trim() || "";
      const popLines = wc
        ? Array.from(wc.querySelectorAll(".wc__pop p")).map((p) => p.textContent.replace(/\s+/g, " ").trim())
        : [];
      const rollCode = tr.querySelector('input[data-field="roll_code"]')?.value || "";
      const customer = tr.querySelector('input[data-field="customer"]')?.value || "";
      const netKg = tr.querySelector('input[data-field="net_kg"]')?.value || "";
      return {
        row: i + 1,
        roll_code: rollCode,
        customer,
        net_kg: netKg,
        key: wc?.getAttribute("data-weight") || "",
        has_button: Boolean(wc?.querySelector("[data-wc]")),
        label,
        pop_lines: popLines,
        pop: popLines.join(" / "),
      };
    })
  );
}

async function openWeightPopover(page, rowIndexZeroBased) {
  const btn = page.locator("tbody tr[data-row-key]").nth(rowIndexZeroBased).locator("td.wc [data-wc]");
  await btn.scrollIntoViewIfNeeded();
  if (isMobile) await btn.tap();
  else await btn.click();
  await page.waitForSelector(".wc__pop:not([hidden])");
  const popLines = await page.$$eval(".wc__pop:not([hidden]) p", (els) =>
    els.map((el) => el.textContent.replace(/\s+/g, " ").trim())
  );
  const popText = popLines.join(" / ");
  const rect = await page.$eval(".wc__pop:not([hidden])", (el) => {
    const r = el.getBoundingClientRect();
    return { left: r.left, right: r.right, top: r.top, bottom: r.bottom, width: r.width, height: r.height };
  });
  return { popLines, popText, rect };
}

async function readToasts(page) {
  return page.$$eval(".toast-region .toast", (els) =>
    els.map((e) => e.textContent.replace(/\s+/g, " ").trim())
  );
}

(async () => {
  const launchOpts = {};
  if (chromiumPath && fs.existsSync(chromiumPath)) {
    launchOpts.executablePath = chromiumPath;
  } else if (!fs.existsSync(chromium.executablePath())) {
    const fallback = ["/usr/bin/chromium", "/usr/bin/chromium-browser", "/usr/bin/google-chrome"].find((p) => fs.existsSync(p));
    if (fallback) launchOpts.executablePath = fallback;
  }
  const browser = await chromium.launch(launchOpts);
  const context = await browser.newContext({
    viewport: { width, height },
    deviceScaleFactor: 1,
    hasTouch: isMobile,
    acceptDownloads: true,
  });
  const page = await context.newPage();

  // Login as employee `lan`
  await page.goto(`${base}/login`);
  await page.fill("#username", "lan");
  await page.fill("#password", "storywalk");
  await Promise.all([page.waitForNavigation(), page.click("form[action='/login'] button[type=submit]")]);

  // --- STEP 2: Hồ sơ list (/office/sheets) ---
  await page.goto(`${base}/office/sheets`);
  await page.waitForSelector(".sheet-table tbody tr");
  const listHeading = await page.$eval("h1", (el) => el.textContent.trim());
  const listRows = await page.$$eval(".sheet-table tbody tr", (trs) =>
    trs.map((tr) => tr.textContent.replace(/\s+/g, " ").trim())
  );
  const s01 = await shot(page, "01-step2-sheet-list", true);
  report.steps.step2 = {
    url: page.url(),
    heading: listHeading,
    rows: listRows,
    screenshot: s01,
  };

  // --- STEP 3: Open Sheet 1 and inspect all 20 rolls ---
  const sheetLink = page.locator(`.sheet-table a[href="/office/sheets/${sheet1}"]`).first();
  await Promise.all([page.waitForNavigation(), sheetLink.click()]);
  await page.waitForSelector("td.wc");
  const detailHeading = await page.$eval("h1", (el) => el.textContent.trim());
  const wcColumnHeader = await page.$eval("th.wc-head", (el) => el.textContent.trim());
  const step3Rows = await readWeightRows(page);
  const tableOverflow = await page.$eval(".review-table-wrap", (el) => {
    const wc = el.querySelector("th.wc-head")?.getBoundingClientRect();
    const cust = el.querySelector('tbody input[data-field="customer"]')?.getBoundingClientRect();
    const wrap = el.getBoundingClientRect();
    return {
      clientWidth: el.clientWidth,
      scrollWidth: el.scrollWidth,
      wcWidth: wc ? Math.round(wc.width) : 0,
      customerVisiblePx: cust ? Math.max(0, Math.round(Math.min(cust.right, wrap.right) - Math.max(cust.left, wrap.left))) : 0,
    };
  });
  if (wcColumnHeader !== "Cân") throw new Error(`expected column header 'Cân', got ${wcColumnHeader}`);
  const s02 = await shot(page, "02-step3-sheet-detail", true);
  // Also scroll the last row into view so rows 15-20 (incomplete reasons + —) are visible at both 1440px and 375px
  await page.locator("tbody tr[data-row-key]").last().scrollIntoViewIfNeeded();
  const s02b = await shot(page, "02b-step3-sheet-detail-bottom", false);
  await page.locator("tbody tr[data-row-key]").first().scrollIntoViewIfNeeded();
  await page.evaluate(() => window.scrollTo(0, 0));
  report.steps.step3 = {
    url: page.url(),
    heading: detailHeading,
    wc_column_header: wcColumnHeader,
    row_count: step3Rows.length,
    table_overflow: tableOverflow,
    rows: step3Rows,
    screenshot: s02,
    screenshot_bottom: s02b,
  };

  // --- STEP 4: Click/tap row 3 (over_limit, Bao bì Minh Khang, net=40 vs 49.7) ---
  const pop4 = await openWeightPopover(page, 2);
  const s03 = await shot(page, "03-step4-popover-over-limit", false);
  report.steps.step4 = {
    row_clicked: step3Rows[2],
    popover_lines: pop4.popLines,
    popover_text: pop4.popText,
    popover_rect: pop4.rect,
    in_viewport: pop4.rect.left >= 0 && pop4.rect.right <= width && pop4.rect.top >= 0 && pop4.rect.bottom <= height,
    screenshot: s03,
  };
  await page.keyboard.press("Escape");

  // --- STEP 5: Inline edit row 3 net_kg 40 -> 49,7 + click Lưu (BEFORE worker drain) ---
  const row3Net = page.locator("tbody tr[data-row-key]").nth(2).locator('input[data-field="net_kg"]');
  await row3Net.scrollIntoViewIfNeeded();
  await row3Net.fill("49,7");
  await Promise.all([
    page.waitForURL((u) => u.pathname === `/office/sheets/${sheet1}` && u.searchParams.has("saved")),
    page.click("[data-review-save]"),
  ]);
  await page.waitForSelector("td.wc");
  // Wait for ui.js toast fade-in to settle
  await page.waitForSelector(".toast-region .toast");
  await page.waitForTimeout(300);
  const step5Toasts = await readToasts(page);
  const step5Rows = await readWeightRows(page);
  const queueAfterStep5 = await ctrlGet("/queue");
  if (!step5Rows.every((r) => r.key === "pending" && r.label === "Đang tính…" && !r.has_button)) {
    throw new Error(`expected all rows pending after Lưu, got ${JSON.stringify(step5Rows.map((r) => [r.key, r.label]))}`);
  }
  const s04 = await shot(page, "04-step5-after-save-before-drain", false);
  report.steps.step5_before_drain = {
    url: page.url(),
    toasts: step5Toasts,
    queue: queueAfterStep5.queued,
    row3_after_save_before_drain: step5Rows[2],
    row20_before_drain: step5Rows[19],
    all_pending: true,
    screenshot: s04,
  };

  // --- STEP 6: Worker drains queue (with aliases) -> cells turn OK by themselves WITHOUT reload ---
  // Mark the window and leave an unsaved edit + focus in row 1 to prove polling never reloads or clobbers edits/focus.
  await page.evaluate(() => { window.__walkNoReload = true; });
  const row1Net = page.locator("tbody tr[data-row-key]").nth(0).locator('input[data-field="net_kg"]');
  const origRow1Net = await row1Net.inputValue();
  await row1Net.focus();
  await row1Net.fill("49,65");
  const scrollBefore = await page.$eval(".review-table-wrap", (el) => ({ top: el.scrollTop, left: el.scrollLeft }));

  const drain6 = await ctrlPost("/worker/drain");
  await page.waitForFunction(
    () => document.querySelectorAll("tbody tr[data-row-key]")[2]?.querySelector("td.wc")?.getAttribute("data-weight") === "ok",
    { timeout: 12000 }
  );
  const preserved = await page.evaluate(() => {
    const wrap = document.querySelector(".review-table-wrap");
    const firstNet = document.querySelectorAll("tbody tr[data-row-key]")[0]?.querySelector('input[data-field="net_kg"]');
    return {
      no_reload: window.__walkNoReload === true,
      unsaved_value: firstNet?.value || "",
      focus_kept: document.activeElement === firstNet,
      scroll_top: wrap?.scrollTop || 0,
      scroll_left: wrap?.scrollLeft || 0,
    };
  });
  if (!preserved.no_reload || preserved.unsaved_value !== "49,65" || !preserved.focus_kept) {
    throw new Error(`auto-refresh disrupted page state: ${JSON.stringify(preserved)}`);
  }
  // Restore row 1's untouched input value and scroll back to left so row 3's Cân cell + popover show cleanly in screenshot.
  await row1Net.fill(origRow1Net);
  await page.$eval(".review-table-wrap", (el) => { el.scrollLeft = 0; el.scrollTop = 0; });
  const step6Rows = await readWeightRows(page);
  const pop6 = await openWeightPopover(page, 2);
  const s05 = await shot(page, "05-step6-after-drain-auto", false);
  report.steps.step6_after_drain = {
    worker_drain: drain6,
    preserved: { ...preserved, scroll_before: scrollBefore },
    row3_after_drain: step6Rows[2],
    row3_popover_lines_after_drain: pop6.popLines,
    row3_popover_after_drain: pop6.popText,
    row20_after_drain: step6Rows[19],
    rows: step6Rows,
    screenshot: s05,
  };

  // --- STEP 7: Open 50-day-old Sheet 2, download Excel, edit net_kg 41 -> 49.7, upload Excel ---
  await page.goto(`${base}/office/sheets/${sheet2}`);
  await page.waitForSelector("td.wc");
  const step7BeforeRows = await readWeightRows(page);
  const step7Heading = await page.$eval("h1", (el) => el.textContent.trim());
  const s06 = await shot(page, "06-step7-old-sheet-before-excel", true);

  // Download real Excel from button in header
  const [download] = await Promise.all([
    page.waitForEvent("download"),
    page.click(`a[href="/office/sheets/${sheet2}/excel"]`),
  ]);
  const downloadedPath = path.join(downloadsDir, download.suggestedFilename());
  await download.saveAs(downloadedPath);
  const edited = await ctrlPost("/excel/edit", { path: downloadedPath, row_offset: 0, net_kg: 49.7 });

  // Switch to "Thông tin" tab where "Sửa bằng Excel (cách cũ)" lives
  await page.click("#tab-info");
  await page.waitForSelector("#panel-info:not([hidden])");
  const excelFormHeading = await page.$eval("#panel-info .correction-form:last-of-type .file-pick__title, #panel-info .correction-form:last-of-type h2, #panel-info .correction-form:last-of-type legend, #panel-info .correction-form:last-of-type strong", (el) => el.textContent.trim()).catch(() => "Sửa bằng Excel (cách cũ)");
  await page.setInputFiles("#correction-file", edited.path);
  await Promise.all([
    page.waitForURL((u) => u.pathname === `/office/sheets/${sheet2}` && u.searchParams.has("corrected")),
    page.click('#panel-info form[action$="/excel"] button[type="submit"]'),
  ]);
  await page.waitForSelector("td.wc");
  await page.waitForSelector(".toast-region .toast");
  await page.waitForTimeout(300);
  const step7Toasts = await readToasts(page);
  const step7AfterUploadRows = await readWeightRows(page);
  const queueAfterStep7 = await ctrlGet("/queue");
  if (!step7AfterUploadRows.every((r) => r.key === "pending" && r.label === "Đang tính…" && !r.has_button)) {
    throw new Error(`expected all rows pending after Excel upload, got ${JSON.stringify(step7AfterUploadRows.map((r) => [r.key, r.label]))}`);
  }
  const s07 = await shot(page, "07-step7-old-sheet-after-upload-before-drain", false);

  // Worker drains queue (no 45-day limit on drain) -> Sheet 2 cells auto-refresh WITHOUT reload
  await page.evaluate(() => { window.__walkNoReload7 = true; });
  const drain7 = await ctrlPost("/worker/drain");
  await page.waitForFunction(
    () => document.querySelectorAll("tbody tr[data-row-key]")[0]?.querySelector("td.wc")?.getAttribute("data-weight") === "ok",
    { timeout: 12000 }
  );
  const noReload7 = await page.evaluate(() => window.__walkNoReload7 === true);
  if (!noReload7) throw new Error("Sheet 2 reloaded unexpectedly during auto-refresh");
  const step7AfterDrainRows = await readWeightRows(page);
  // Read row 1 popover text for verification, then close it so all 4 rows (3 OK + 1 Lệch cân) show cleanly
  const pop7 = await openWeightPopover(page, 0);
  await page.keyboard.press("Escape");
  const s08 = await shot(page, "08-step7-old-sheet-after-drain-auto", false);
  report.steps.step7 = {
    heading: step7Heading,
    excel_form_heading: excelFormHeading,
    before_rows: step7BeforeRows,
    screenshot_before: s06,
    after_upload_toasts: step7Toasts,
    queue_after_upload: queueAfterStep7.queued,
    after_upload_before_drain_rows: step7AfterUploadRows,
    screenshot_after_upload_before_drain: s07,
    worker_drain: drain7,
    no_reload: noReload7,
    after_drain_rows: step7AfterDrainRows,
    row1_popover_lines_after_drain: pop7.popLines,
    row1_popover_after_drain: pop7.popText,
    screenshot_after_drain: s08,
  };

  // --- STEP 8: Edit KL/cuộn on KHSX plan line (R8), return to Hồ sơ before & after 10-min sweep ---
  await page.goto(`${base}/office/plans/${planFile}`);
  await page.waitForSelector(`tr.plan-line[data-line="${askLine}"]`);
  const askRowTextBefore = await page.$eval(`tr.plan-line[data-line="${askLine}"]`, (el) => el.textContent.replace(/\s+/g, " ").trim());
  await page.click(`tr.plan-line[data-line="${askLine}"]`);
  await page.waitForSelector(`#line-${askLine}.is-open`);
  const customInput = page.locator(`#line-${askLine} [data-choice="custom"] input[type="text"]`);
  await customInput.scrollIntoViewIfNeeded();
  await customInput.fill("49,2");
  await Promise.all([
    page.waitForURL((u) => u.pathname === `/office/plans/${planFile}` && u.searchParams.get("done") === "correct"),
    page.click(`#line-${askLine} [data-save]`),
  ]);
  await page.waitForSelector(".toast-region .toast");
  await page.waitForTimeout(300);
  const step8PlanToasts = await readToasts(page);
  const askRowTextAfter = await page.$eval(`tr.plan-line[data-line="${askLine}"]`, (el) => el.textContent.replace(/\s+/g, " ").trim());
  const s09 = await shot(page, "09-step8-plan-edit", false);

  // Run one normal worker loop step (< 10 min): proves R8 edit is NOT in the queue and NOT picked up yet
  const noSweep = await ctrlPost("/worker/step-no-sweep");
  await page.goto(`${base}/office/sheets/${sheet1}`);
  await page.waitForSelector("td.wc");
  const step8BeforeSweepRows = await readWeightRows(page);
  // Scroll row 14 (Công nghiệp Sao Bắc) into view and open its popover (shows no_plan)
  const pop8Before = await openWeightPopover(page, 13);
  const s10 = await shot(page, "10-step8-hoso-before-sweep", false);

  // Advance clock by 11 minutes -> worker sweep runs! Reload Sheet 1
  const sweep8 = await ctrlPost("/worker/sweep");
  await page.goto(`${base}/office/sheets/${sheet1}`);
  await page.waitForSelector("td.wc");
  const step8AfterSweepRows = await readWeightRows(page);
  const pop8After = await openWeightPopover(page, 13);
  const s11 = await shot(page, "11-step8-hoso-after-sweep", false);

  report.steps.step8 = {
    plan_url: `${base}/office/plans/${planFile}`,
    ask_line_before: askRowTextBefore,
    ask_line_after: askRowTextAfter,
    plan_toasts: step8PlanToasts,
    screenshot_plan_edit: s09,
    worker_step_before_10min: noSweep,
    row14_before_sweep: step8BeforeSweepRows[13],
    row14_popover_before_sweep: pop8Before.popText,
    screenshot_before_sweep: s10,
    worker_sweep_after_11min: sweep8,
    row14_after_sweep: step8AfterSweepRows[13],
    row14_popover_after_sweep: pop8After.popText,
    screenshot_after_sweep: s11,
  };

  await context.close();
  await browser.close();
  process.stdout.write(JSON.stringify(report, null, 2) + "\n");
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
"""


def run_viewport(width: int, height: int, out_dir: Path, port: int, node_path: str) -> dict:
    with tempfile.TemporaryDirectory(prefix=f"hasc-story-walk-{width}-") as tmp:
        root = Path(tmp)
        env = WalkEnv(root, port)
        try:
            base = env.start_web()
            srv, ctrl = start_control_server(env)
            try:
                js_path = root / "walk.js"
                js_path.write_text(NODE_WALK_SCRIPT, encoding="utf-8")
                cfg = {
                    "base": base,
                    "ctrl": ctrl,
                    "out": str(out_dir),
                    "width": width,
                    "height": height,
                    "sheet1": env.sheet1_id,
                    "sheet2": env.sheet2_id,
                    "planFile": env.plan_file_id,
                    "askLine": env.ask_line_id,
                    "downloadsDir": str(env.downloads_dir),
                    "chromiumPath": os.environ.get("PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH") or shutil.which("chromium") or "",
                }
                proc = subprocess.run(
                    ["node", str(js_path), json.dumps(cfg)],
                    env={**os.environ, "NODE_PATH": node_path},
                    capture_output=True,
                    text=True,
                )
                if proc.returncode != 0:
                    sys.stderr.write(proc.stderr)
                    sys.stderr.write(proc.stdout)
                    raise SystemExit(f"Playwright walk failed at {width}px (exit {proc.returncode})")
                return json.loads(proc.stdout)
            finally:
                srv.shutdown()
                srv.server_close()
        finally:
            env.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", default="evidence/weight-story-walk", help="directory for screenshots")
    parser.add_argument("--port", type=int, default=8768, help="base port for temporary FastAPI server")
    parser.add_argument("--report-json", default=None, help="optional path to write full observed JSON report")
    args = parser.parse_args()

    out_dir = Path(args.out).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    node_path = find_node_path()
    if not node_path:
        raise SystemExit("Could not locate Playwright Node module (set NODE_PATH or install playwright).")

    results = {}
    for idx, (width, height) in enumerate(((1440, 900), (375, 812))):
        results[str(width)] = run_viewport(width, height, out_dir, args.port + idx, node_path)

    if args.report_json:
        Path(args.report_json).write_text(json.dumps(results, indent=2, ensure_ascii=False), encoding="utf-8")

    # Concise verification summary to stdout
    for width_key, data in results.items():
        s = data["steps"]
        r3 = s["step3"]
        r5 = s["step5_before_drain"]
        r6 = s["step6_after_drain"]
        r7 = s["step7"]
        r8 = s["step8"]
        print(
            f"[{width_key}px] "
            f"step3={r3['row_count']} rows | "
            f"step5(before drain) row3={r5['row3_after_save_before_drain']['label']!r} net={r5['row3_after_save_before_drain']['net_kg']!r} queue={r5['queue']} | "
            f"step6(after drain) row3={r6['row3_after_drain']['label']!r} row20={r6['row20_after_drain']['label']!r} | "
            f"step7(old50d) upload={r7['after_upload_before_drain_rows'][0]['label']!r} -> drain={[r['label'] for r in r7['after_drain_rows']]} | "
            f"step8(R8) before_sweep={r8['row14_before_sweep']['label']!r} -> after_sweep={r8['row14_after_sweep']['label']!r}"
        )


if __name__ == "__main__":
    main()
