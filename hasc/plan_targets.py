"""The target weight of an imported plan line: Keep or correct (R8) and the current line for a product (R9).

Effective target of a line: its last edit's value (correct) or its printed KL/cuộn (keep); with no edit, the printed
value when the check said `ok`, else none. Part 2 reads it through `current_plan_line`; nothing in run A calls that.
"""
import re
from dataclasses import dataclass
from datetime import timezone

from hasc.plan_store import parse_stamp, stamp
from hasc.plans import _aliases, _canon, _read_known_names

KEEP_RULES = (6, 7, 8, 9)  # the printed operands were read cleanly
MAX_TARGET = 10_000
VALUE = re.compile(r"[0-9]+(?:[.,][0-9]+)?")

LINES_WITH_TARGET = """
    plan_lines l
    LEFT JOIN plan_line_edits e ON e.id = (SELECT MAX(id) FROM plan_line_edits WHERE line_id = l.id)
"""
TARGET = """CASE e.action WHEN 'correct' THEN e.value WHEN 'keep' THEN l.kl
                ELSE CASE l.check_status WHEN 'ok' THEN l.kl END END"""

STALE = "Dòng này vừa được sửa, hãy tải lại"
FROZEN = "Tệp này đã được gỡ nên chưa sửa được dòng. Hãy khôi phục tệp trước."
NOT_ASK = "Dòng này không cần xem lại."
NO_KEEP = "Số in của dòng này chưa đọc rõ, hãy nhập số đúng."
BAD_VALUE = "Số không hợp lệ: nhập số lớn hơn 0 và không quá 10000."


class EditRefused(Exception):
    """The edit was not made. `message` is shown to the office member; `stale` marks a conflict with newer state
    (another edit, or a withdrawal), which the page answers with 409."""

    def __init__(self, message, stale=False):
        super().__init__(message)
        self.message, self.stale = message, stale


@dataclass(frozen=True)
class CurrentLine:
    line_id: int
    file_id: int
    sheet: str
    row: int
    version: int
    target: float | None


@dataclass(frozen=True)
class Conflict:
    file_id: int
    line_ids: tuple


def parse_target(text):
    """A corrected KL/cuộn: comma or dot decimal, 0 < value <= 10000. None when it is not acceptable."""
    text = (text or "").strip()
    if not VALUE.fullmatch(text):
        return None
    value = float(text.replace(",", "."))
    return value if 0 < value <= MAX_TARGET else None


def _edit(conn, line_id, version, user_id, now, action, value):
    conn.execute("BEGIN IMMEDIATE")
    try:
        row = conn.execute(f"SELECT l.check_status, l.check_rule, f.status AS file_status, {TARGET} AS target "
                           f"FROM {LINES_WITH_TARGET} JOIN plan_files f ON f.id = l.file_id WHERE l.id = ?",
                           (line_id,)).fetchone()
        if row is None or row["check_status"] != "ask":
            raise EditRefused(NOT_ASK)
        if row["file_status"] == "withdrawn":
            raise EditRefused(FROZEN, stale=True)
        if action == "keep" and row["check_rule"] not in KEEP_RULES:
            raise EditRefused(NO_KEEP)
        if conn.execute("UPDATE plan_lines SET version = version + 1 WHERE id = ? AND version = ?",
                        (line_id, version)).rowcount != 1:
            raise EditRefused(STALE, stale=True)
        conn.execute("INSERT INTO plan_line_edits (line_id, action, value, old_target, user_id, at) "
                     "VALUES (?, ?, ?, ?, ?, ?)", (line_id, action, value, row["target"], user_id, stamp(now)))
        conn.commit()
    except BaseException:
        conn.rollback()
        raise


def keep_printed(conn, line_id, version, user_id, now):
    _edit(conn, line_id, version, user_id, now, "keep", None)


def correct(conn, line_id, version, user_id, now, text):
    value = parse_target(text)
    if value is None:
        raise EditRefused(BAD_VALUE)
    _edit(conn, line_id, version, user_id, now, "correct", value)


def customer_keys(aliases, customer):
    """Every stored customer_key (the name as written, folded) that the alias map says is this customer."""
    canonical = _canon(aliases, customer).casefold()
    return {canonical, *(written for written, standard in aliases.items() if standard.casefold() == canonical)}


def _key_rows(conn, customer, thickness, width, aliases, file_id=None):
    """Every line of the key in an imported file (only `file_id` when given), with its effective target."""
    keys = sorted(customer_keys(_aliases(_read_known_names()) if aliases is None else aliases, customer))
    return conn.execute(f"""
        SELECT l.id, l.file_id, l.sheet, l.row, l.version, l.metres, l.code, {TARGET} AS target,
               f.plan_time, f.received_at
        FROM {LINES_WITH_TARGET} JOIN plan_files f ON f.id = l.file_id
        WHERE f.status = 'imported' AND l.customer_key IN ({", ".join("?" * len(keys))})
            AND l.thickness = ? AND l.width = ? {"AND l.file_id = ?" if file_id is not None else ""}
        ORDER BY l.id
    """, (*keys, thickness, width, *(() if file_id is None else (file_id,)))).fetchall()


def lines_in_file(conn, file_id, customer, thickness, width, aliases=None):
    """The lines of the key in one exact plan file, as `candidate_lines` returns them; empty when that file is not
    `imported` (withdrawn) or holds no line for the key. A row already checked against a file keeps it (v2.1.3 R2.4)."""
    if not customer or not customer.strip() or thickness is None or width is None:
        return []
    return _key_rows(conn, customer, thickness, width, aliases, file_id)


def candidate_lines(conn, customer, thickness, width, at, aliases=None, later=True):
    """The lines R9 chooses from: every line of the key in the newest import before `at` that holds the key (equal
    plan times: the later received file). When no import before `at` holds the key, the OLDEST import from `at` on
    that holds it (v2.1.3 R2: a plan applies to rows that had none; equal plan times: the earlier received file);
    `later=False` leaves that fallback out (R9 never looks past `at`). A read-only selector, shared by `current_plan_line` and the weight check
    (spec K5). Each row has id, file_id, sheet, row, version, target (effective KL/cuộn or None), metres and code.
    An empty list when the key is not in any eligible import. Lines keep the customer as written, so the alias map
    used here, not the one at import, decides which spellings match."""
    if not customer or not customer.strip() or thickness is None or width is None:
        return []
    if at.tzinfo is None:
        at = at.replace(tzinfo=timezone.utc)
    rows = _key_rows(conn, customer, thickness, width, aliases)
    eligible = [row for row in rows if parse_stamp(row["plan_time"]) < at]
    stamps = lambda chosen: {row["file_id"]: (parse_stamp(row["plan_time"]), parse_stamp(row["received_at"]),
                                              row["file_id"]) for row in chosen}.items()
    if eligible:
        pick, chosen = max(stamps(eligible), key=lambda item: item[1])[0], eligible
    elif not later:
        return []
    else:
        chosen = [row for row in rows if parse_stamp(row["plan_time"]) >= at]
        if not chosen:
            return []
        pick = min(stamps(chosen), key=lambda item: item[1])[0]
    return [row for row in chosen if row["file_id"] == pick]


def current_plan_line(conn, customer, thickness, width, at, aliases=None):
    """R9: the line a product matches in the newest import before `at`, or a Conflict, or None."""
    lines = candidate_lines(conn, customer, thickness, width, at, aliases, later=False)
    if not lines:
        return None
    first = CurrentLine(*(lines[0][name] for name in ("id", "file_id", "sheet", "row", "version", "target")))
    targets = {row["target"] for row in lines}
    if len(lines) == 1 or (len(targets) == 1 and None not in targets):
        return first
    return Conflict(first.file_id, tuple(row["id"] for row in lines))
