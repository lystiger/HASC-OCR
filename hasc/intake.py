"""Photo intake rules shared by the upload page, the Zalo bot and the Zalo gate: image checks and saving, then\nhow a gated Zalo photo is dated, paged and filed."""

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from decimal import ROUND_HALF_UP, Decimal
import io
import json
from pathlib import Path
import re

from PIL import Image

from hasc.images import TURNS, display_copy

MAX_FILE_SIZE = 20 * 1024 * 1024  # 20 MB per spec Functional / criterion 14
ALLOWED_MACHINES = ("T1", "T3", "T6")


def is_valid_image(file_bytes: bytes) -> tuple[bool, str]:
    """Check if the bytes represent a valid image (JPEG, PNG, HEIC, etc.)."""
    if not file_bytes:
        return False, ""

    try:
        with Image.open(io.BytesIO(file_bytes)) as img:
            fmt = img.format or "JPEG"
            return True, fmt
    except Exception:
        pass

    # Check for HEIC / HEIF ISOBMFF header
    if len(file_bytes) >= 12 and file_bytes[4:8] == b"ftyp":
        major_brand = file_bytes[8:12].lower()
        if major_brand in (b"heic", b"heix", b"mif1", b"msf1", b"hevc", b"hevx"):
            return True, "HEIC"
        box_len = int.from_bytes(file_bytes[0:4], "big")
        compatible = file_bytes[16 : min(box_len, 64)].lower()
        for b in (b"heic", b"heix", b"mif1", b"msf1"):
            if b in compatible:
                return True, "HEIC"

    return False, ""


def save_photo_file(
    photos_dir: Path, file_bytes: bytes, filename: str | None, sha256: str
) -> Path:
    photos_dir = Path(photos_dir).resolve()
    photos_dir.mkdir(parents=True, exist_ok=True)
    ext = ".jpg"
    if filename:
        p_ext = Path(filename).suffix.lower()
        if p_ext in (".jpg", ".jpeg", ".png", ".heic", ".heif", ".webp"):
            ext = p_ext
    saved_path = (photos_dir / f"{sha256}{ext}").resolve()
    saved_path.write_bytes(file_bytes)
    return saved_path


# ---------------------------------------------------------------------------------------------------------
# Zalo intake (zalo-intake spec R0, R3-R5, R8): what a gated Zalo photo becomes.
#
# Every Zalo sheet comes from exactly one inbox row. Pilot rows are settled as 'filed', staging rows as
# 'staging_checked'; staging is decided the same way but writes nothing except its own inbox row. Paper numbers,
# resends and back pairing of pilot rows are read from the sheets (the office may move one), staging's from the inbox.
# A photo the checks cannot place is still filed, as a new paper on the date and shift inferred from its send time,
# with a zalo_unsure event holding the reason (R8).
# ---------------------------------------------------------------------------------------------------------

VN = timezone(timedelta(hours=7))
SHIFT_LENGTH = timedelta(hours=12)
AGREE_AFTER_END = timedelta(hours=12)  # a sheet is often photographed after its shift ends (R3.4)
LATE_PHOTO = timedelta(hours=2)  # a blank header sent this soon after a shift change belongs to the shift before
LOOKBACK = timedelta(days=7)
BACK_WINDOW = timedelta(minutes=30)

UNSURE_NO_HEADER = "không đọc được tiêu đề"
UNSURE_BAD_DATE = "ngày trên giấy không hợp lệ"
UNSURE_BAD_SHIFT = "ca trên giấy không hợp lệ"
UNSURE_DISAGREE = "ngày/ca trên giấy khác giờ gửi"
UNSURE_NO_FRONT = "không tìm thấy mặt trước"
REJECT_NO_FILE = "không tìm thấy tệp ảnh"
REJECT_BAD_IMAGE = "không mở được ảnh"
NOT_FORM = "không phải biểu mẫu A"
OTHER_SHEET = "other_sheet"  # a báo cáo sản xuất ngày or báo cáo hạt: kept, not filed, not read (spec R13)
OTHER_SHEET_REASONS = {"daily": "báo cáo ngày", "pellet": "báo cáo hạt"}  # by the gate's layout
ZALO_FORM = "BMMT01-2022/HASC"

SETTLED = {0: "filed", 1: "staging_checked"}  # inbox status of a decided row, by the staging flag
FRONT_OUTCOMES = ("new", "resend")
UNSURE_EVENT = "zalo_unsure"
MOVED_EVENT = "sheet_moved"
CONFIRMED_EVENT = "date_confirmed"  # the office checked the date and shift and found them right
READ_LIMIT = 12  # characters of one header value kept in an event: the AI's words are data, not text to trust


UNSURE_UNMOVED = f"""u.action = '{UNSURE_EVENT}' AND NOT EXISTS (
        SELECT 1 FROM events m WHERE m.sheet_id = u.sheet_id AND m.action IN ('{MOVED_EVENT}', '{CONFIRMED_EVENT}') AND m.id > u.id)"""


def needs_check(sheet_id_sql: str) -> str:
    """SQL condition (R8): the sheet has a zalo_unsure event and no sheet_moved or date_confirmed event after it."""
    return f"EXISTS (SELECT 1 FROM events u WHERE u.sheet_id = {sheet_id_sql} AND {UNSURE_UNMOVED})"


NUMBER = re.compile(r"[0-9]+")
WEIGHT = re.compile(r"-?[0-9]+(?:[.,][0-9]+)?")

Fingerprint = tuple[str | None, float | None, float | None, float | None]


@dataclass(frozen=True)
class Key:
    production_date: date
    shift: int
    doubt: bool  # inferred from the send time, not written


@dataclass(frozen=True)
class Unsure:
    """A front the checks cannot place safely (R3): it is still filed, flagged with this reason."""
    reason: str


def is_zalo_sheet(sheet) -> bool:
    """A Zalo sheet has no machine of its own: each row carries it."""
    return sheet["form"] == ZALO_FORM and sheet["machine"] == ""


ZALO_MACHINE_LABEL = "Zalo · theo dòng"


def machine_label(machine: str) -> str:
    """What a screen shows for a sheet's machine column; a Zalo sheet's machines are per row."""
    return machine or ZALO_MACHINE_LABEL


def shift_start(d: date, shift: int) -> datetime:
    return datetime.combine(d, time(7 if shift == 1 else 19), VN)


def shift_of(t: datetime) -> tuple[date, int]:
    local = t.astimezone(VN)
    if local.hour < 7:
        return local.date() - timedelta(days=1), 2
    return local.date(), 1 if local.hour < 19 else 2


def _shift_before(d: date, shift: int) -> tuple[date, int]:
    return (d, 1) if shift == 2 else (d - timedelta(days=1), 2)


def _number(value: str | None) -> int | None:
    value = (value or "").strip()
    return int(value) if NUMBER.fullmatch(value) else None


def _written_date(day: str, month: str, send_date: date) -> date | None:
    """The year is never read: it is the one that puts the date within the 7 days up to the send date."""
    d, m = _number(day), _number(month)
    if d is None or m is None:
        return None
    for year in (send_date.year, send_date.year - 1):
        try:
            candidate = date(year, m, d)
        except ValueError:
            continue
        if send_date - LOOKBACK <= candidate <= send_date:
            return candidate
    return None


def header_key(fields: dict[str, str], send: datetime) -> Key | Unsure:
    """R3.3-R3.5: the (date, shift) a front is filed under, or why it is unsure."""
    blank = lambda name: not (fields.get(name) or "").strip()
    written_date = written_shift = None
    if not blank("day") and not blank("month"):
        written_date = _written_date(fields["day"], fields["month"], send.astimezone(VN).date())
        if written_date is None:
            return Unsure(UNSURE_BAD_DATE)
    if not blank("shift"):
        written_shift = _number(fields["shift"])
        if written_shift not in (1, 2):
            return Unsure(UNSURE_BAD_SHIFT)
    if written_date and written_shift:
        start = shift_start(written_date, written_shift)
        if start <= send < start + SHIFT_LENGTH + AGREE_AFTER_END:
            return Key(written_date, written_shift, doubt=False)
        return Unsure(UNSURE_DISAGREE)
    inferred = inferred_key(send)
    if written_date not in (None, inferred.production_date) or written_shift not in (None, inferred.shift):
        return Unsure(UNSURE_DISAGREE)
    return inferred


def inferred_key(send: datetime) -> Key:
    """R3.5: the shift containing the send time, or the one before it when sent within 2 h of its start."""
    current = shift_of(send)
    return Key(*(_shift_before(*current) if send < shift_start(*current) + LATE_PHOTO else current), doubt=True)


def _weight(value: str | None) -> float | None:
    value = (value or "").strip()
    if not WEIGHT.fullmatch(value):
        return None
    return float(Decimal(value.replace(",", ".")).quantize(Decimal("0.1"), ROUND_HALF_UP))


def fingerprint(fields: dict[str, str]) -> Fingerprint | None:
    """R4: (first_code, net1, net2, net3). None when all four are blank: such a front is always a new paper."""
    code = (fields.get("first_code") or "").strip().casefold()
    parts = (None if code in ("", "-", "?") else code, *(_weight(fields.get(f"net{i}")) for i in (1, 2, 3)))
    return None if all(part is None for part in parts) else parts


# --- Filing ----------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class _Decision:
    outcome: str  # new / resend / back / not_form / other_sheet / rejected
    production_date: date | None = None
    shift: int | None = None
    page_no: int | None = None
    sheet_id: int | None = None  # a resend's paper
    reason: str | None = None  # why not_form / other_sheet / rejected, or why a filed photo is unsure
    doubt: bool = False
    unsure: bool = False  # filed on the inferred date and shift, flagged for the office (R8)


def file_front(conn, inbox_id: int, key: Key, gate: dict | None, photos_dir: Path, now: datetime) -> str:
    """The gate's filing of a checked front (R4): 'new', 'resend', or 'noop' for a row already settled."""
    return _file(conn, inbox_id, gate, photos_dir, now, lambda row: _place_front(conn, row, key, gate))


def file_unsure_front(conn, inbox_id: int, reason: str, gate: dict | None, photos_dir: Path, now: datetime) -> str:
    """R8: a front the checks cannot place becomes a new paper on the inferred date and shift, with no resend check."""
    return _file(conn, inbox_id, gate, photos_dir, now,
                 lambda row: _new_paper(conn, row, inferred_key(send_time(row)), unsure=reason))


def file_back(conn, inbox_id: int, gate: dict | None, photos_dir: Path, now: datetime) -> str:
    """The gate's filing of a back (R5, R8): 'back' on its front's paper or on a new one, or 'noop'."""
    return _file(conn, inbox_id, gate, photos_dir, now, lambda row: _pair_back(conn, row))


def record_unfiled(conn, inbox_id: int, outcome: str, reason: str, gate: dict | None, now: datetime) -> str:
    """Settle a delivered row without a sheet: 'not_form', 'other_sheet' (a báo cáo ngày or hạt, kept as it is) or
    'rejected' for a photo file that is missing or broken. An other_sheet keeps the date and shift the gate read."""
    def decide(row):
        day, shift = _written_when(gate, send_time(row)) if outcome == OTHER_SHEET else (None, None)
        return _Decision(outcome, day, shift, reason=reason)
    return _file(conn, inbox_id, gate, None, now, decide, need_file=False)


def _written_when(gate, send: datetime):
    """The (date, shift) the gate read from the header, each None when blank or unusable (decision 015 groups by them).
    The date is kept as written, however old: in the gate's year if it gave a plausible one, else the latest year not after the send."""
    gate = gate or {}
    day, month, year = (_number(gate.get(name)) for name in ("day", "month", "year"))
    send_date = send.astimezone(VN).date()
    years = [year] if year is not None and 2000 <= year <= 2100 else [send_date.year, send_date.year - 1]
    shift = _number(gate.get("shift"))
    shift = shift if shift in (1, 2) else None
    for y in years:
        try:
            candidate = date(y, month, day)
        except (TypeError, ValueError):  # a blank, a non-number or a day the month does not have
            continue
        if len(years) == 1 or candidate <= send_date:
            return candidate, shift
    return None, shift


def send_time(row) -> datetime:
    t = datetime.fromisoformat(row["sent_at"] or row["received_at"])
    return t if t.tzinfo else t.replace(tzinfo=timezone.utc)


def inbox_file(row, photos_dir: Path | None) -> Path | None:
    """The saved photo of an inbox row, also when the data folder moved since it was saved."""
    if not row["path"]:
        return None
    path = Path(row["path"])
    if path.is_file():
        return path
    if photos_dir is not None and (moved := Path(photos_dir) / "zalo" / path.name).is_file():
        return moved
    return None


def _turn(gate):
    return TURNS.get(str((gate or {}).get("turn", "")).strip().lower(), 0)


def _file(conn, inbox_id, gate, photos_dir, now, decide, need_file=True):
    now = now or datetime.now(timezone.utc)
    row = conn.execute("SELECT * FROM zalo_inbox WHERE id = ?", (inbox_id,)).fetchone()
    if row is None or row["status"] != "delivered":
        return "noop"
    path = inbox_file(row, photos_dir) if need_file else None
    if need_file and path is None:
        raise FileNotFoundError(REJECT_NO_FILE)
    small_copy = None
    if path is not None and not row["staging"]:
        small_copy = _display_copy(path, row["sha256"], _turn(gate))
    conn.execute("BEGIN IMMEDIATE")
    try:
        row = conn.execute("SELECT * FROM zalo_inbox WHERE id = ?", (inbox_id,)).fetchone()
        if row["status"] != "delivered":
            conn.rollback()
            return "noop"
        decision = decide(row)
        _apply(conn, row, decision, gate, path, small_copy, now.astimezone(timezone.utc).isoformat())
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    return decision.outcome


def _display_copy(path, sha256, turn):
    try:
        shown = path.with_name(f"{sha256 or path.stem}_display.jpg")
        shown.write_bytes(display_copy(path.read_bytes(), turn))
        return str(shown)
    except Exception:  # the office pages fall back to the original, as for an upload
        return None


def _highest_paper(conn, staging, production_date, shift) -> int:
    """The highest paper number used by Zalo sheets of this date and shift; page p is on paper ceil(p / 2) (R4)."""
    args = (production_date.isoformat(), shift)
    if staging:
        sql = """SELECT MAX((page_no + 1) / 2) FROM zalo_inbox WHERE staging = 1 AND status = 'staging_checked'
                 AND outcome IN ('new', 'back') AND production_date = ? AND shift = ?"""
    else:
        sql = f"""SELECT MAX((page_no + 1) / 2) FROM sheets WHERE form = '{ZALO_FORM}' AND machine = ''
                  AND production_date = ? AND shift = ?"""
    return conn.execute(sql, args).fetchone()[0] or 0


def _new_paper(conn, row, key, unsure=None):
    paper = _highest_paper(conn, row["staging"], key.production_date, key.shift) + 1
    return _Decision("new", key.production_date, key.shift, 2 * paper - 1, reason=unsure, doubt=key.doubt,
                     unsure=unsure is not None)


def _place_front(conn, row, key, gate):
    fronts = conn.execute("""
        SELECT i.sheet_id, i.gate_reply, COALESCE(s.page_no, i.page_no) AS page_no
        FROM zalo_inbox i LEFT JOIN sheets s ON s.id = i.sheet_id
        WHERE i.staging = ? AND i.status = ? AND i.outcome = 'new'
          AND COALESCE(s.production_date, i.production_date) = ? AND COALESCE(s.shift, i.shift) = ? ORDER BY i.id
    """, (row["staging"], SETTLED[row["staging"]], key.production_date.isoformat(), key.shift)).fetchall()
    wanted = fingerprint(gate) if gate else None
    if wanted is not None:
        for front in fronts:
            same = front["gate_reply"] and fingerprint(json.loads(front["gate_reply"])) == wanted
            if same and (row["staging"] or front["sheet_id"] is not None):
                return _Decision("resend", key.production_date, key.shift, front["page_no"], front["sheet_id"],
                                 doubt=key.doubt)
    return _new_paper(conn, row, key)


def _not_a_front(row):
    """Whether a row can never be the front of a back (R5). A row that was filed or checked is a front or not by how
    it was filed; only a row not filed yet goes by the gate's layout."""
    if row["outcome"] in FRONT_OUTCOMES:
        return False
    if row["outcome"] == "back":
        return True
    layout = json.loads(row["gate_reply"]).get("layout") if row["gate_reply"] else None
    return (row["status"] in ("not_form", OTHER_SHEET) or row["outcome"] in ("not_form", OTHER_SHEET)
            or layout in ("back", "other", *OTHER_SHEET_REASONS))


def _location(conn, row):
    """(date, shift, page) of a settled row's paper now: its sheet, which the office may have moved, else the inbox."""
    sheet = conn.execute("SELECT production_date, shift, page_no FROM sheets WHERE id = ?",
                         (row["sheet_id"],)).fetchone() if row["sheet_id"] is not None else None
    placed = sheet or row
    return date.fromisoformat(placed["production_date"]), placed["shift"], placed["page_no"]


def _pair_back(conn, row):
    return _paired_back(conn, row) or _unsure_back(conn, row)


def _paired_back(conn, row):
    """R5: the latest same-sender row sent in [back - 30 min, back] that may be a front. The back pairs when it is a
    settled front whose paper has no back yet, else None."""
    sent = send_time(row)
    if not row["sender_id"]:
        return None
    day = timedelta(days=1)
    nearby = conn.execute("""
        SELECT * FROM zalo_inbox
        WHERE staging = ? AND sender_id = ? AND id != ?
          AND status IN ('delivered', 'filed', 'not_form', 'other_sheet', 'staging_checked')
          AND COALESCE(sent_at, received_at) BETWEEN ? AND ?
    """, (row["staging"], row["sender_id"], row["id"], (sent - day).isoformat(), (sent + day).isoformat())).fetchall()
    candidates = [r for r in nearby if sent - BACK_WINDOW <= send_time(r) <= sent and not _not_a_front(r)]
    if not candidates:
        return None
    front = max(candidates, key=lambda r: (send_time(r), r["id"]))
    if front["status"] != SETTLED[row["staging"]] or front["outcome"] not in FRONT_OUTCOMES:
        return None
    paper_date, paper_shift, front_page = _location(conn, front)
    page = 2 * ((front_page + 1) // 2)
    if _page_taken(conn, row["staging"], paper_date, paper_shift, page):
        return None
    return _Decision("back", paper_date, paper_shift, page)


def _unsure_back(conn, row):
    key = inferred_key(send_time(row))
    paper = _highest_paper(conn, row["staging"], key.production_date, key.shift) + 1
    return _Decision("back", key.production_date, key.shift, 2 * paper, reason=UNSURE_NO_FRONT, unsure=True)


def _page_taken(conn, staging, production_date, shift, page_no):
    args = (production_date.isoformat(), shift, page_no)
    if staging:
        return conn.execute("""
            SELECT 1 FROM zalo_inbox WHERE staging = 1 AND status = 'staging_checked' AND production_date = ?
              AND shift = ? AND page_no = ? AND outcome IN ('new', 'back')
        """, args).fetchone() is not None
    return conn.execute("SELECT 1 FROM sheets WHERE form = ? AND machine = '' AND production_date = ? AND shift = ? "
                        "AND page_no = ?", (ZALO_FORM, *args)).fetchone() is not None


def _apply(conn, row, decision, gate, path, small_copy, at):
    """Write the decision. Staging writes only its inbox row; pilot writes the sheet, photo, job and events too."""
    sheet_id = photo_id = None
    if not row["staging"] and decision.outcome in ("new", "resend", "back"):
        sheet_id = decision.sheet_id
        if decision.outcome != "resend":
            sheet_id = conn.execute("""
                INSERT INTO sheets (form, machine, production_date, shift, page_no, status, version, status_since, layout)
                VALUES (?, '', ?, ?, ?, 'received', 1, ?, ?)
            """, (ZALO_FORM, decision.production_date.isoformat(), decision.shift, decision.page_no, at,
                  "back" if decision.outcome == "back" else "form_a")).lastrowid
        photo_id = conn.execute("""
            INSERT INTO photos (sheet_id, path, small_copy_path, sha256, uploaded_by, uploaded_at, turn, turn_checked)
            VALUES (?, ?, ?, ?, NULL, ?, ?, ?)
        """, (sheet_id, str(path), small_copy, row["sha256"], at, _turn(gate), int(gate is not None))).lastrowid
        if decision.outcome != "resend":
            conn.execute("INSERT INTO read_jobs (photo_id, status, queued_at) VALUES (?, 'queued', ?)", (photo_id, at))
        conn.execute("INSERT INTO events (at, user_id, action, sheet_id, detail) VALUES (?, NULL, ?, ?, ?)",
                     (at, f"zalo_{'filed' if decision.outcome == 'new' else decision.outcome}", sheet_id,
                      _event_detail(row["id"], decision)))
        if decision.unsure:
            conn.execute("INSERT INTO events (at, user_id, action, sheet_id, detail) VALUES (?, NULL, ?, ?, ?)",
                         (at, UNSURE_EVENT, sheet_id, _unsure_detail(decision.reason, gate)))
        if decision.outcome == "new":
            d = decision.production_date
            flag = "doubt" if decision.doubt else None
            for field, value in (("day", d.day), ("month", d.month), ("year", d.year), ("shift", decision.shift)):
                conn.execute("""
                    INSERT INTO page_values (sheet_id, field, value, source_photo_id, flag) VALUES (?, ?, ?, ?, ?)
                """, (sheet_id, field, str(value), photo_id, flag))
    unfiled = ("not_form", OTHER_SHEET, "rejected")
    status = SETTLED[1] if row["staging"] else decision.outcome if decision.outcome in unfiled else SETTLED[0]
    conn.execute("""
        UPDATE zalo_inbox SET status = ?, outcome = ?, reason = ?, production_date = ?, shift = ?, page_no = ?,
            sheet_id = ?, photo_id = ?, gate_reply = COALESCE(?, gate_reply), gated_at = ?
        WHERE id = ?
    """, (status, decision.outcome, decision.reason,
          decision.production_date.isoformat() if decision.production_date else None, decision.shift,
          decision.page_no, sheet_id, photo_id, json.dumps(gate, ensure_ascii=False) if gate else None, at, row["id"]))
    if decision.outcome == "not_form":  # B8, in the commit of the settle (spec R5)
        from hasc.zalo import replies  # replies imports hasc.notify, which imports this module
        replies.queue_not_form(conn, row, datetime.fromisoformat(at))


def _event_detail(inbox_id, decision):
    what = {"back": "trang sau", "resend": "gửi lại"}.get(decision.outcome, "mặt trước")
    by = "tự ghép" if decision.outcome == "back" and not decision.unsure else "tự xếp"
    return f"Zalo ảnh {inbox_id}, trang {decision.page_no}: {what}, {by}"


def _unsure_detail(reason, gate):
    """The reason, and what the gate read of the header, e.g. "ngày/ca trên giấy khác giờ gửi; trên giấy: 29/10 ca 1"."""
    clean = lambda name: re.sub(r"\s+", " ", str((gate or {}).get(name) or "")).strip()[:READ_LIMIT]
    written = [part for part in ("/".join(p for p in (clean("day"), clean("month")) if p),
                                 f"ca {clean('shift')}" if clean("shift") else "") if part]
    return f"{reason}; trên giấy: {' '.join(written)}" if written else reason
