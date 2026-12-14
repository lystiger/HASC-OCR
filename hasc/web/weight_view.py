"""How Hồ sơ shows a roll row's weight check (weight-check spec K16): status text, and the numbers behind it.

Results join to rows by row id, never by roll code. A row with no check shows `chưa kiểm`, so an unchecked roll never
looks clean (C7).
"""
import json
import sqlite3

from hasc.weight_runner import current_checks

NO_CHECK = {"key": "none", "tone": "neutral", "icon": "empty", "label": "chưa kiểm", "lines": [], "checked_at": None}
FIELD_NAMES = {"customer": "khách hàng", "thickness_mic": "Dày", "width_mm": "Rộng", "length_mm": "Dài",
               "net_kg": "Sau trừ bì"}
REASONS = {
    "plan_conflict": "kế hoạch lệch nhau",
    "no_plan": "chưa có kế hoạch",
    "no_photo_time": "không rõ ảnh",
    "length_ditto": "Dài có thể là dấu chép xuống",
}
STATUS = {  # key: (tone, progress-circle icon, label)
    "ok": ("success", "check", "OK"),
    "over_limit": ("warning", "half", "vượt ngưỡng · chưa đọc lại"),
}


def kg(value):
    return f"{value:.2f}".rstrip("0").rstrip(".").replace(".", ",")


def signed(value, digits):
    return f"{value:+.{digits}f}".replace(".", ",").replace("-", "−")


def row_views(conn: sqlite3.Connection, sheet_id: int) -> dict:
    """{row id: what the row's status cell shows}; rows with no check are missing."""
    checks = current_checks(conn, sheet_id)
    return {row_id: _view(conn, check) for row_id, check in checks.items()}


def _view(conn, check):
    status, reason = check["status"], check["reason"]
    if status in STATUS:
        tone, icon, label = STATUS[status]
    elif status == "no_rule":
        tone, icon, label = "neutral", "dashed", f"không kiểm được: {REASONS.get(reason, reason)}"
    else:
        tone, icon = "warning", "dashed"
        label = f"chưa kiểm được: {REASONS[reason]}" if reason in REASONS else (
            f"chưa kiểm được: thiếu {FIELD_NAMES.get(reason, reason)}")
    lines = []
    if check["target_kg"] is not None:
        lines.append(f"Mục tiêu {kg(check['target_kg'])} kg · thực tế {kg(check['net_kg'])} kg "
                     f"({signed(check['diff_kg'], 2)} kg, {signed(check['diff_pct'], 1)}%)")
        lines.append(f"Ngưỡng: {kg(check['tolerance_pct'])}% hoặc {kg(check['tolerance_floor_kg'])} kg, "
                     "lấy số lớn hơn")
    if check["plan_file_id"] is not None:
        lines.append(_source(conn, check))
    return {"key": status, "tone": tone, "icon": icon, "label": label, "lines": lines,
            "checked_at": check["checked_at"]}


def _source(conn, check):
    """`KHSX <file> · dòng <n>` for one line, `KHSX <file> · <k> dòng` for several (K5); the worksheet name joins the
    one-line form when the file has more than one worksheet with that row number (K16)."""
    ids = json.loads(check["plan_line_ids"] or "[]")
    name = conn.execute("SELECT display_name FROM plan_files WHERE id = ?", (check["plan_file_id"],)).fetchone()
    name = _file_name(name["display_name"]) if name else f"KHSX #{check['plan_file_id']}"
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
