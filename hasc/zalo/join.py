"""Factory QR join-code onboarding and permanent approved Zalo senders (Decision 007).

Workers scan Zalo Bot Creator's official bot QR and send the active factory join code once in
private chat. Approved senders persist permanently in `zalo_senders` across restarts, updates and
join-code rotations until an admin revokes them on /ai.

This module is the only place besides hasc/zalo/summary.py that calls sendMessage, and only once
when a worker enters a valid join code. Wrong codes, unrelated text and photos are silent.
Incoming chat text is never stored or logged.
"""
import base64
import io
import re
import sqlite3
import time
from datetime import datetime, timezone

from PIL import Image, ImageOps

from hasc.db.queries import now_iso

JOIN_CODE_KEY = "zalo_join_code"
QR_IMAGE_KEY = "zalo_bot_qr_png"
MAX_QR_BYTES = 5 * 1024 * 1024
JOIN_CODE_RE = re.compile(r"^[A-Za-z0-9_-]{4,32}$")
JOIN_CONFIRM_TEXT = "Đã kích hoạt. Bạn có thể gửi ảnh phiếu sản xuất."
MAX_WRONG_PER_HOUR = 5
WRONG_WINDOW_SECONDS = 3600


def mask_id(value: str | None) -> str:
    if not value:
        return "?"
    # Short IDs would show in full, so they show nothing.
    return f"…{value[-5:]}" if len(value) >= 10 else "…"


def _event_time(ms) -> datetime | None:
    try:
        return datetime.fromtimestamp(int(ms) / 1000, timezone.utc)
    except (TypeError, ValueError, OverflowError, OSError):
        return None


class WrongCodeLimiter:
    """In-memory per-sender sliding-window limit for failed join-code checks."""

    def __init__(self, limit: int = MAX_WRONG_PER_HOUR, window_seconds: int = WRONG_WINDOW_SECONDS,
                 clock=time.monotonic):
        self.limit = limit
        self.window_seconds = window_seconds
        self.clock = clock
        self._attempts: dict[str, list[float]] = {}

    def _prune(self, sender_id: str, now: float) -> list[float]:
        cutoff = now - self.window_seconds
        recent = [t for t in self._attempts.get(sender_id, ()) if t > cutoff]
        if recent:
            self._attempts[sender_id] = recent
        else:
            self._attempts.pop(sender_id, None)
        return recent

    def is_limited(self, sender_id: str) -> bool:
        return len(self._prune(sender_id, self.clock())) >= self.limit

    def record_wrong(self, sender_id: str) -> None:
        now = self.clock()
        recent = self._prune(sender_id, now)
        recent.append(now)
        self._attempts[sender_id] = recent


def get_join_code(conn: sqlite3.Connection) -> str:
    row = conn.execute("SELECT value FROM app_settings WHERE key = ?", (JOIN_CODE_KEY,)).fetchone()
    return (row["value"] or "").strip() if row else ""


def validate_join_code(raw: str) -> str:
    code = (raw or "").strip()
    if not code:
        return ""
    if not JOIN_CODE_RE.match(code):
        raise ValueError("Mã tham gia dài 4–32 ký tự, chỉ gồm chữ không dấu, số, dấu - và _.")
    return code


def set_join_code(conn: sqlite3.Connection, raw: str, user_id: int, now_str: str) -> str:
    code = validate_join_code(raw)
    old = get_join_code(conn)
    with conn:
        conn.execute("""
            INSERT INTO app_settings (key, value, updated_by, updated_at) VALUES (?, ?, ?, ?)
            ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_by = excluded.updated_by,
                updated_at = excluded.updated_at
        """, (JOIN_CODE_KEY, code, user_id, now_str))
        if old != code:
            conn.execute("""
                INSERT INTO events (at, user_id, action, field, old_value, new_value)
                VALUES (?, ?, 'zalo_join_code', ?, ?, ?)
            """, (now_str, user_id, JOIN_CODE_KEY, "set" if old else "off", "set" if code else "off"))
    return code


def prepare_qr_png(raw: bytes) -> bytes:
    """Validate an uploaded bot QR image and return a clean PNG suitable for A4 poster printing.

    If the image is a Zalo mobile blue-frame Bot Account QR card, auto-crop to the square QR area
    with quiet-zone padding; otherwise preserve the uploaded QR image intact.
    """
    if not raw:
        raise ValueError("Vui lòng chọn tệp ảnh mã QR.")
    if len(raw) > MAX_QR_BYTES:
        raise ValueError("Ảnh mã QR quá lớn (tối đa 5 MB).")
    try:
        with Image.open(io.BytesIO(raw)) as src:
            img = ImageOps.exif_transpose(src).convert("RGB")
    except (OSError, ValueError, Image.DecompressionBombError) as err:
        raise ValueError("Tệp không phải ảnh hợp lệ (chỉ nhận PNG, JPG hoặc WEBP).") from err

    w, h = img.size
    if w < 32 or h < 32:
        raise ValueError("Ảnh mã QR quá nhỏ.")

    px = img.load()
    corners = [px[4, 4], px[w - 5, 4], px[4, h - 5], px[w - 5, h - 5]] if w > 40 and h > 40 else []
    if corners and all(b > 170 and r < 80 for r, g, b in corners):
        xs = [x for x in range(w) if sum(px[x, h // 2]) > 720]
        ys = [y for y in range(h) if sum(px[w // 2, y]) > 720]
        if xs and ys:
            card = img.crop((min(xs), min(ys), max(xs) + 1, max(ys) + 1))
            cw, ch = card.size
            band = card.crop((int(cw * 0.08), int(ch * 0.24), int(cw * 0.92), int(ch * 0.84)))
            gray = band.convert("L")
            bw, bh = gray.size
            gp = gray.load()
            dark_x = [x for x in range(bw) for y in range(0, bh, 2) if gp[x, y] < 80]
            dark_y = [y for y in range(bh) for x in range(0, bw, 2) if gp[x, y] < 80]
            if dark_x and dark_y:
                x0, x1 = min(dark_x), max(dark_x)
                y0, y1 = min(dark_y), max(dark_y)
                side = max(x1 - x0 + 1, y1 - y0 + 1)
                pad = max(16, int(side * 0.06))
                mx, my = (x0 + x1) // 2, (y0 + y1) // 2
                half = side // 2 + pad
                img = band.crop((max(0, mx - half), max(0, my - half), min(bw, mx + half), min(bh, my + half)))

    if max(img.size) > 720:
        img.thumbnail((720, 720), Image.Resampling.LANCZOS)
    out = io.BytesIO()
    img.save(out, format="PNG", optimize=True)
    return out.getvalue()


def has_qr_image(conn: sqlite3.Connection) -> bool:
    row = conn.execute("SELECT 1 FROM app_settings WHERE key = ? AND value != ''", (QR_IMAGE_KEY,)).fetchone()
    return row is not None


def get_qr_image_png(conn: sqlite3.Connection) -> bytes | None:
    row = conn.execute("SELECT value FROM app_settings WHERE key = ?", (QR_IMAGE_KEY,)).fetchone()
    if not row or not row["value"]:
        return None
    try:
        return base64.b64decode(row["value"], validate=True)
    except (ValueError, TypeError):
        return None


def save_qr_image(conn: sqlite3.Connection, raw: bytes, user_id: int, now_str: str) -> bytes:
    png = prepare_qr_png(raw)
    encoded = base64.b64encode(png).decode("ascii")
    had = has_qr_image(conn)
    with conn:
        conn.execute("""
            INSERT INTO app_settings (key, value, updated_by, updated_at) VALUES (?, ?, ?, ?)
            ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_by = excluded.updated_by,
                updated_at = excluded.updated_at
        """, (QR_IMAGE_KEY, encoded, user_id, now_str))
        conn.execute("""
            INSERT INTO events (at, user_id, action, field, old_value, new_value)
            VALUES (?, ?, 'zalo_qr_image', ?, ?, 'set')
        """, (now_str, user_id, QR_IMAGE_KEY, "set" if had else "none"))
    return png


def is_approved_sender(conn: sqlite3.Connection, sender_id: str) -> bool:
    if not sender_id:
        return False
    row = conn.execute(
        "SELECT 1 FROM zalo_senders WHERE sender_id = ? AND active = 1", (sender_id,)
    ).fetchone()
    return row is not None


def touch_sender_photo(conn: sqlite3.Connection, sender_id: str | None, display_name: str | None, at: str) -> None:
    if not sender_id:
        return
    name = (display_name or "").strip() or None
    with conn:
        conn.execute("""
            UPDATE zalo_senders
            SET last_photo_at = ?, display_name = COALESCE(?, display_name)
            WHERE sender_id = ? AND active = 1
        """, (at, name, sender_id))


def list_senders(conn: sqlite3.Connection) -> list[dict]:
    rows = conn.execute("""
        SELECT id, sender_id, display_name, active, joined_at, last_photo_at, revoked_at
        FROM zalo_senders
        ORDER BY active DESC, joined_at DESC, id DESC
    """).fetchall()
    return [{
        "id": r["id"],
        "masked_id": mask_id(r["sender_id"]),
        "display_name": r["display_name"] or "Không rõ tên",
        "active": bool(r["active"]),
        "joined_at": r["joined_at"],
        "last_photo_at": r["last_photo_at"],
        "revoked_at": r["revoked_at"],
    } for r in rows]


def revoke_sender(conn: sqlite3.Connection, row_id: int, user_id: int, now_str: str) -> bool:
    row = conn.execute("SELECT id, sender_id, active FROM zalo_senders WHERE id = ?", (row_id,)).fetchone()
    if not row:
        return False
    if row["active"]:
        with conn:
            conn.execute("""
                UPDATE zalo_senders SET active = 0, revoked_at = ?, revoked_by = ? WHERE id = ?
            """, (now_str, user_id, row_id))
            conn.execute("""
                INSERT INTO events (at, user_id, action, field, old_value, new_value)
                VALUES (?, ?, 'zalo_sender_revoke', ?, '1', '0')
            """, (now_str, user_id, f"zalo_sender:{mask_id(row['sender_id'])}"))
    return True


def restore_sender(conn: sqlite3.Connection, row_id: int, user_id: int, now_str: str) -> bool:
    row = conn.execute("SELECT id, sender_id, active FROM zalo_senders WHERE id = ?", (row_id,)).fetchone()
    if not row:
        return False
    if not row["active"]:
        with conn:
            conn.execute("""
                UPDATE zalo_senders SET active = 1, revoked_at = NULL, revoked_by = NULL WHERE id = ?
            """, (row_id,))
            conn.execute("""
                INSERT INTO events (at, user_id, action, field, old_value, new_value)
                VALUES (?, ?, 'zalo_sender_restore', ?, '0', '1')
            """, (now_str, user_id, f"zalo_sender:{mask_id(row['sender_id'])}"))
    return True


def try_join(conn: sqlite3.Connection, event: dict, sources: dict, call=None, token: str | None = None,
             limiter: WrongCodeLimiter | None = None) -> str:
    """Check one PRIVATE text event against the active join code.

    Returns 'joined' | 'staging' | 'already_approved' | 'stale' | 'off' | 'rate_limited' | 'wrong'.
    """
    message = event.get("message")
    message = message if isinstance(message, dict) else {}
    chat = message.get("chat") if isinstance(message.get("chat"), dict) else {}
    sender = message.get("from") if isinstance(message.get("from"), dict) else {}
    sender_id = str(sender.get("id") or "")
    # A private chat's id is the sender's own id, so a missing chat.id falls back to it.
    chat_id = str(chat.get("id") or sender_id)
    if not sender_id:
        return "wrong"
    if sources.get(("PRIVATE", sender_id)) == 1:
        return "staging"
    if sources.get(("PRIVATE", sender_id)) == 0 or is_approved_sender(conn, sender_id):
        return "already_approved"
    code = get_join_code(conn)
    if not code:
        return "off"
    if limiter is not None and limiter.is_limited(sender_id):
        return "rate_limited"
    text = str(message.get("text") or "").strip()
    if text.casefold() != code.casefold():
        if limiter is not None:
            limiter.record_wrong(sender_id)
        return "wrong"
    revoked = conn.execute(
        "SELECT revoked_at FROM zalo_senders WHERE sender_id = ? AND active = 0", (sender_id,)
    ).fetchone()
    if revoked and revoked["revoked_at"]:
        # A redelivered join message must not undo a revocation; only a later one may.
        sent = _event_time(message.get("date"))
        try:
            stale = sent is None or sent <= datetime.fromisoformat(revoked["revoked_at"])
        except ValueError:
            stale = True
        if stale:
            return "stale"
    display_name = str(sender.get("display_name") or "").strip() or None
    now_str = now_iso()
    with conn:
        activation = conn.execute("""
            INSERT INTO zalo_senders (sender_id, display_name, active, joined_at)
            VALUES (?, ?, 1, ?)
            ON CONFLICT(sender_id) DO UPDATE SET
                active = 1,
                display_name = COALESCE(excluded.display_name, zalo_senders.display_name),
                revoked_at = NULL,
                revoked_by = NULL
            WHERE zalo_senders.active = 0
        """, (sender_id, display_name, now_str))
        if not activation.rowcount:
            return "already_approved"
        conn.execute("""
            INSERT INTO events (at, user_id, action, field, detail)
            VALUES (?, NULL, 'zalo_sender_join', ?, ?)
        """, (now_str, f"zalo_sender:{mask_id(sender_id)}", display_name))
    if call is not None and token and chat_id:
        try:
            call(token, "sendMessage", {"chat_id": chat_id, "text": JOIN_CONFIRM_TEXT})
        except Exception as error:
            print(f"Join ack failed for {mask_id(sender_id)}: {type(error).__name__}", flush=True)
    return "joined"
