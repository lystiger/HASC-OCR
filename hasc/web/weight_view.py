"""How Hồ sơ shows a roll row's weight check (weight-check spec K16): short labels and 2-3 line popovers.

Results join to rows by row id, never by roll code. A row with no check shows `—`, and a sheet waiting in
`weight_recheck` shows `Đang tính…` on every row until the worker drains it.
"""
import json
import sqlite3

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
    """A length without a trailing .0: 3190, or 3190,5."""
    return f"{value:.2f}".rstrip("0").rstrip(".").replace(".", ",")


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
                source = _source(conn, check)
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
    return [PLAN_CAME_LATER] if (_inputs(check).get("plan") or {}).get("later") else []


def _plan_line(check):
    """v2.1.4 R2.1: `Kế hoạch 0,0244 kg/m × 3190 m = 77,8 kg`. A check written before v2.1.4 has no rate in its record
    (or no Dài), so it shows the target alone."""
    target = f"{kg(check['target_kg'])} kg"
    try:
        rate = float(_inputs(check).get("kg_per_m"))
    except (TypeError, ValueError):
        rate = None
    if rate is None or not check["length"]:
        return f"Kế hoạch {target}"
    return f"Kế hoạch {kg_per_metre(rate)} kg/m × {metres(check['length'])} m = {target}"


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


def _file_name(display_name):
    """`KHSX 12.11.xlsx` reads `KHSX 12.11`; any other name gets the KHSX word in front."""
    name = display_name.rsplit(".", 1)[0] if display_name.lower().endswith((".xlsx", ".xls")) else display_name
    return name if name.upper().startswith("KHSX") else f"KHSX {name}"
