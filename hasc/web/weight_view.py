"""How Hồ sơ shows a roll row's weight check (weight-check spec K16): short labels and 2-3 line popovers.

Results join to rows by row id, never by roll code. A row with no check shows `—`, and a sheet waiting in
`weight_recheck` shows `Đang tính…` on every row until the worker drains it.
"""
import json
import math
import sqlite3
from decimal import Decimal

from hasc.weight_check import parse_positive
from hasc.weight_runner import current_checks

NO_CHECK = {"key": "none", "tone": "neutral", "icon": "empty", "label": "—", "lines": [], "source": None}
PENDING = {"key": "pending", "tone": "neutral", "icon": "quarter", "label": "Đang tính…", "lines": [], "source": None}
FIELD_NAMES = {"customer": "Khách hàng", "thickness_mic": "Dày", "width_mm": "Rộng", "length_mm": "Dài",
               "net_kg": "Sau trừ bì"}
INCOMPLETE_REASONS = {
    "length_ditto": "Dài",
    "no_photo_time": "ảnh rõ",
}
MACHINE_NOT_CHECKED = "Máy Chia: không kiểm cân"
PLAN_CAME_LATER = "KH nhận sau ngày làm"
NO_METRES = "KH thiếu số mét"
STATUS = {  # key: (tone, progress-circle icon, label)
    "ok": ("success", "check", "OK"),
    "over_limit": ("warning", "half", "Lệch cân"),
}


def kg(value):
    """Kilograms to one decimal with a comma: 77,8."""
    return f"{value:.1f}".replace(".", ",")


def kg_per_metre(value):
    return f"{value:.4f}".replace(".", ",")


def metres(value):
    """A length as calculated, without a trailing .0: 3190, 3190,5 or 3190,125 (never rounded, never an exponent)."""
    text = format(Decimal(str(value)), "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text.replace(".", ",")


def is_pending(conn: sqlite3.Connection, sheet_id: int) -> bool:
    """True while a recheck request for this sheet is waiting in `weight_recheck`."""
    return conn.execute("SELECT 1 FROM weight_recheck WHERE sheet_id = ?", (sheet_id,)).fetchone() is not None


def row_views(conn: sqlite3.Connection, sheet_id: int) -> dict:
    """{row id: what the row's status cell shows}; rows with no check are missing."""
    checks = current_checks(conn, sheet_id)
    return {row_id: _view(conn, check) for row_id, check in checks.items()}


def sheet_weights(conn: sqlite3.Connection, sheet_id: int, row_ids=None) -> tuple[bool, dict]:
    """(pending, {row id: view}) for every non-invalid row of a sheet. Pending overrides stored checks."""
    if row_ids is None:
        row_ids = [r[0] for r in conn.execute(
            "SELECT id FROM rows WHERE sheet_id = ? AND invalid = 0 ORDER BY position, id", (sheet_id,))]
    if is_pending(conn, sheet_id):
        return True, {row_id: dict(PENDING) for row_id in row_ids}
    views = row_views(conn, sheet_id)
    return False, {row_id: views.get(row_id, dict(NO_CHECK)) for row_id in row_ids}


def _view(conn, check):
    status, reason = check["status"], check["reason"]
    lines = []
    source = None
    if status in STATUS:
        tone, icon, label = STATUS[status]
        if check["target_kg"] is not None:
            lines.append(_plan_line(check))
            lines.append(f"Thực tế {kg(check['net_kg'])} kg")
            if status == "over_limit" and check["diff_kg"] is not None:
                word = "Dư" if check["diff_kg"] > 0 else "Thiếu"
                lines.append(f"{word} {kg(abs(check['diff_kg']))} kg")
        if check["plan_file_id"] is not None:
            source = _source(conn, check)
            lines.extend(_later_line(check))
    elif status == "no_rule" and reason == "machine_not_checked":
        tone, icon, label = "neutral", "empty", "—"
        lines.append(MACHINE_NOT_CHECKED)
    elif status == "no_rule":
        tone, icon = "neutral", "dashed"
        if reason == "plan_conflict":
            tone, icon, label = "info", "half", "KH chưa rõ"
            conflict = _conflict_line(conn, check)
            if conflict:
                lines.append(conflict)
            if check["plan_file_id"] is not None:
                source = _plan_name(conn, check["plan_file_id"])
                lines.extend(_later_line(check))
        elif reason == "plan_no_metres":
            label = NO_METRES
            if check["plan_file_id"] is not None:
                source = _no_metres_source(conn, check)
                lines.extend(_later_line(check))
        else:
            label = "Chưa có KH"
            if check["plan_file_id"] is not None:
                source = _source(conn, check)
    else:
        tone, icon, label = "warning", "dashed", "Thiếu số"
        what = INCOMPLETE_REASONS.get(reason) or FIELD_NAMES.get(reason, reason)
        if what:
            lines.append(f"Thiếu: {what}")
    return {"key": status, "tone": tone, "icon": icon, "label": label, "lines": lines, "source": source}


def _inputs(check):
    try:
        found = json.loads(check["inputs"])
    except (TypeError, ValueError):
        return {}
    return found if isinstance(found, dict) else {}


def _later_line(check):
    """R2.2: the plan this check used was received after the day the roll was made."""
    plan = _inputs(check).get("plan")
    return [PLAN_CAME_LATER] if isinstance(plan, dict) and plan.get("later") else []


def _plan_line(check):
    """v2.1.4 R2.1: `Kế hoạch 0,0244 kg/m × 3190 m = 77,8 kg`. A check written before v2.1.4 has no rate in its record
    (or no Dài), so it shows the target alone."""
    target = f"{kg(check['target_kg'])} kg"
    raw_rate, length = _inputs(check).get("kg_per_m"), check["length"]
    try:
        rate = None if isinstance(raw_rate, bool) else float(raw_rate)
    except (TypeError, ValueError, OverflowError):
        rate = None
    if (rate is None or not math.isfinite(rate) or rate <= 0 or not isinstance(length, (int, float))
            or isinstance(length, bool) or not math.isfinite(length) or length <= 0):
        return f"Kế hoạch {target}"
    return f"Kế hoạch {kg_per_metre(rate)} kg/m × {metres(_display_length(check))} m = {target}"


def _display_length(check):
    """The Dài as `weight_check` calculated with it: the exact decimal written in the record's cells when it agrees with
    the stored float64 `length`, else the stored `length` (which the caller has already validated)."""
    cells = _inputs(check).get("cells")
    raw = cells.get("length_mm") if isinstance(cells, dict) else None
    if not isinstance(raw, (list, tuple)) or not raw or not isinstance(raw[0], str):
        return check["length"]
    exact = parse_positive(raw[0])
    try:
        if exact is not None and exact.is_finite() and exact > 0 and math.isclose(
                float(exact), float(check["length"]), rel_tol=1e-12, abs_tol=0.0):
            return exact
    except (TypeError, ValueError, ArithmeticError):  # OverflowError is an ArithmeticError
        pass
    return check["length"]


def _conflict_line(conn, check):
    ids = json.loads(check["plan_line_ids"] or "[]")
    if not ids:
        return None
    placeholders = ", ".join("?" * len(ids))
    rows = conn.execute(
        f"SELECT id, sheet, row FROM plan_lines WHERE id IN ({placeholders}) ORDER BY row, id", ids
    ).fetchall()
    if not rows:
        return None
    nums = ", ".join(str(r["row"]) for r in rows)
    return f"{len(rows)} dòng KH khác nhau: dòng {nums}"


def _plan_name(conn, file_id):
    row = conn.execute("SELECT display_name FROM plan_files WHERE id = ?", (file_id,)).fetchone()
    return _file_name(row["display_name"]) if row else f"KHSX #{file_id}"


def _source(conn, check):
    """`KHSX <file> · dòng <n>` for one line, `KHSX <file> · <k> dòng` for several (K5); the worksheet name joins the
    one-line form when the file has more than one worksheet with that row number (K16)."""
    ids = json.loads(check["plan_line_ids"] or "[]")
    name = _plan_name(conn, check["plan_file_id"])
    if len(ids) > 1:
        return f"{name} · {len(ids)} dòng"
    line = conn.execute("SELECT sheet, row FROM plan_lines WHERE id = ?", (ids[0],)).fetchone() if ids else None
    if line is None:
        return name
    sheets = conn.execute("SELECT COUNT(DISTINCT sheet) FROM plan_lines WHERE file_id = ? AND row = ?",
                          (check["plan_file_id"], line["row"])).fetchone()[0]
    where = f"{line['sheet']} · " if sheets > 1 else ""
    return f"{name} · {where}dòng {line['row']}"


def _no_metres_source(conn, check):
    """`plan_no_metres` names every KHSX line the office must fix: `KHSX 12.26 · dòng 31, 47` (R1.4). One line reads as
    `_source` does."""
    ids = json.loads(check["plan_line_ids"] or "[]")
    if len(ids) <= 1:
        return _source(conn, check)
    name = _plan_name(conn, check["plan_file_id"])
    rows = conn.execute(
        f"SELECT id, sheet, row FROM plan_lines WHERE id IN ({', '.join('?' * len(ids))}) ORDER BY row, id", ids
    ).fetchall()
    if not rows:
        return name
    sheets = list(dict.fromkeys(r["sheet"] for r in rows))
    if len(sheets) > 1:  # the lines span worksheets: say which worksheet each row is on
        parts = [f"{s} dòng {', '.join(str(r['row']) for r in rows if r['sheet'] == s)}" for s in sheets]
        return f"{name} · {', '.join(parts)}"
    numbers = [r["row"] for r in rows]
    clash = conn.execute(
        f"SELECT 1 FROM plan_lines WHERE file_id = ? AND row IN ({', '.join('?' * len(numbers))}) "
        "GROUP BY row HAVING COUNT(DISTINCT sheet) > 1 LIMIT 1", (check["plan_file_id"], *numbers)).fetchone()
    where = f"{sheets[0]} · " if clash and sheets[0] else ""
    return f"{name} · {where}dòng {', '.join(str(n) for n in numbers)}"


def _file_name(display_name):
    """`KHSX 12.11.xlsx` reads `KHSX 12.11`; any other name gets the KHSX word in front."""
    name = display_name.rsplit(".", 1)[0] if display_name.lower().endswith((".xlsx", ".xls")) else display_name
    return name if name.upper().startswith("KHSX") else f"KHSX {name}"
