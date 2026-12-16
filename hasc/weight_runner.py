"""Runs weight checks and stores them (decision 013 part 2, spec r5 K1, K3, K11, K13-K15).

A check never runs inside a caller's transaction. A caller commits its own work first (a read finalizing its rows,
`apply_values`, the worker's sweep) and then calls `check_sheet` on an idle connection. `check_sheet` opens one
`BEGIN IMMEDIATE`, reads with plain SELECTs, writes with direct SQL and commits once, so no edit or import can
interleave and no stale result is published. Each row's check runs in a savepoint: a row that fails is logged,
counted and left without a new check, and the other rows of the sheet still commit. A lock timeout or any other error
rolls the whole check back and is counted as aborted; the caller's save is never undone and the next sweep retries.

A save does not check: it queues its sheet in `weight_recheck` inside its own transaction and the worker's `drain`
checks it, with the alias map only the worker has (K14 b).
"""
import json
import logging
import sqlite3
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone

from hasc import plan_targets, weight_check
from hasc.db.queries import get_sheet_data
from hasc.excel.page import _prepare_rows
from hasc.plan_store import parse_stamp
from hasc.plans import _aliases, _canon, _read_known_names

log = logging.getLogger(__name__)
WINDOW = timedelta(days=45)  # K3: rows with an older photo time are never checked automatically
SWEEP_EVERY = timedelta(minutes=10)
CHECKED_LAYOUTS = ("form_a", "back")  # and NULL, older form A sheets (K15); daily and pellet sheets are never checked

# The columns a result is compared on, to tell whether a recheck found something new.
RESULT_COLUMNS = ("status", "reason", "target_kg", "source", "plan_file_id", "plan_line_ids", "plan_product_codes",
                  "diff_kg", "diff_pct", "shadow_target", "shadow_source", "shadow_status", "shadow_reason")


@dataclass
class Counts:
    written: int = 0
    unchanged: int = 0
    skipped: int = 0
    failed: int = 0
    aborted: int = 0  # whole checks that rolled back or never started; a failed row alone is not one

    def add(self, other):
        self.written += other.written
        self.unchanged += other.unchanged
        self.skipped += other.skipped
        self.failed += other.failed
        self.aborted += other.aborted
        return self


def load_aliases():
    """The customer alias map of the known-names file. Without one the plan lookup matches written names only."""
    try:
        return _aliases(_read_known_names())
    except Exception as error:
        log.warning("customer aliases not loaded: %s", type(error).__name__)
        return {}


def check_sheet(conn, sheet_id, now, aliases=None, not_before=None):
    """Check every row of one sheet (K14 a, b). `not_before` leaves out rows whose photo time is older (the sweep's
    45 days). Returns Counts; a failure is logged and counted, never raised."""
    counts = Counts()
    if conn.in_transaction:
        log.error("weight check refused: the connection is inside a transaction (sheet %s)", sheet_id)
        return Counts(failed=1, aborted=1)
    try:
        conn.execute("BEGIN IMMEDIATE")
    except sqlite3.OperationalError as error:  # K11: a lock timeout rolls back the check only
        log.warning("weight check of sheet %s not run: %s", sheet_id, error)
        return Counts(failed=1, aborted=1)
    try:
        counts = _check_rows(conn, sheet_id, now, load_aliases() if aliases is None else aliases, not_before)
        conn.commit()
    except Exception as error:
        conn.rollback()
        log.warning("weight check of sheet %s rolled back: %s", sheet_id, type(error).__name__)
        counts = Counts(failed=1, aborted=1)
    except BaseException:
        conn.rollback()
        raise
    return counts


def drain(conn, now, aliases=None):
    """K14 b: check every queued sheet, whatever its age. A queue row goes once its check committed, even if one row
    in it failed (that row is logged and counted, and the sweep retries recent sheets), and only if no newer save
    re-queued the sheet meanwhile. A check that rolled back or never started leaves its row for the next pass."""
    queued = conn.execute("SELECT id, sheet_id FROM weight_recheck ORDER BY id").fetchall()
    counts = Counts()
    if not queued:
        return counts
    aliases = load_aliases() if aliases is None else aliases
    for request_id, sheet_id in queued:
        found = check_sheet(conn, sheet_id, now, aliases)
        counts.add(found)
        if found.aborted:
            continue
        try:
            with conn:
                conn.execute("DELETE FROM weight_recheck WHERE id = ?", (request_id,))
        except sqlite3.OperationalError as error:  # the check stays committed; the next pass finds nothing new to write
            log.warning("weight recheck of sheet %s not dequeued: %s", sheet_id, error)
            counts.failed += 1
    return counts


REQUEUE_KEY = "weight_requeue_no_plan_v2_1_3"
RATE_REQUEUE_KEY = "weight_requeue_kg_per_m_v2_1_4"


def _requeue_once(conn, now, key, find, what):
    """Queue the sheets `find(conn)` returns, once per database: the marker `key` and the queue rows commit together, so
    a second call finds the marker and queues nothing. Returns the number of sheets queued, or None when it already
    ran."""
    conn.execute("BEGIN IMMEDIATE")
    try:
        if conn.execute("SELECT 1 FROM app_settings WHERE key = ?", (key,)).fetchone():
            conn.rollback()
            return None
        stamp = now.astimezone(timezone.utc).isoformat()
        sheets = sorted(find(conn))
        conn.executemany("INSERT INTO weight_recheck (sheet_id, requested_at) VALUES (?, ?) "
                         "ON CONFLICT(sheet_id) DO NOTHING", [(sheet_id, stamp) for sheet_id in sheets])
        conn.execute("INSERT INTO app_settings (key, value, updated_at) VALUES (?, ?, ?)",
                     (key, str(len(sheets)), stamp))
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    log.info("weight recheck (%s): %s sheets queued once", what, len(sheets))
    return len(sheets)


def requeue_no_plan(conn, now):
    """v2.1.3 first start, once per database, queue (a) every checkable sheet with a non-invalid row whose current check
    is `no_plan`, whatever its age (R2.3: the plans that now apply to rows made before them are found), and (b) every
    checkable sheet with a non-invalid Máy Chia row whose newest check is not already `machine_not_checked` (R1.2: an
    upgrade must not leave an older `over_limit` / `ok` / `plan_conflict` on a roll that is never weighed). Returns the
    number of sheets queued, or None when it already ran."""
    def find(conn):
        wanted = _sheets_with_newest_check(conn, "c.status = 'no_rule' AND c.reason = 'no_plan'")
        return wanted | _unchecked_machine_sheets(conn)
    return _requeue_once(conn, now, REQUEUE_KEY, find, "no plan, Máy Chia")


def requeue_kg_per_m(conn, now):
    """v2.1.4 first start, once per database, queue every checkable sheet with a non-invalid row whose newest check is
    `ok`, `over_limit` or `no_rule` / `plan_conflict` / `no_plan`, whatever its age (R3.1, R3.2: the target is now kg per
    metre x Dài, so each of those results may change, and a customer alias added since may now find a plan line for a
    `no_plan` row). A row whose newest check is anything else (`incomplete`, `machine_not_checked`, `plan_no_metres`) is
    left alone, and so is an invalid row. Returns the number of sheets queued, or None when it already ran."""
    def find(conn):
        return _sheets_with_newest_check(
            conn, "(c.status IN ('ok', 'over_limit') OR "
                  "(c.status = 'no_rule' AND c.reason IN ('plan_conflict', 'no_plan')))")
    return _requeue_once(conn, now, RATE_REQUEUE_KEY, find, "kg per metre")


def _sheets_with_newest_check(conn, condition):
    """Ids of checkable sheets with a non-invalid row whose newest check satisfies `condition` (on alias `c`)."""
    return {row[0] for row in conn.execute(f"""
        SELECT c.sheet_id FROM weight_checks c
        JOIN rows r ON r.id = c.row_id AND r.invalid = 0 JOIN sheets s ON s.id = c.sheet_id
        WHERE {_CHECKED_SHEET} AND {condition}
            AND c.id = (SELECT MAX(id) FROM weight_checks WHERE row_id = c.row_id)
    """)}


def _unchecked_machine_sheets(conn):
    """Ids of checkable sheets with a non-invalid row on Máy Chia (its own machine cell, else the sheet's, or the machine
    its newest check used) that the newest check does not already call `machine_not_checked`."""
    found = set()
    for row in conn.execute(f"""
        SELECT r.sheet_id, m.value AS cell, s.machine AS sheet_machine, c.machine AS checked_machine,
               c.status, c.reason
        FROM rows r JOIN sheets s ON s.id = r.sheet_id
        LEFT JOIN cells m ON m.row_id = r.id AND m.field = 'machine'
        LEFT JOIN weight_checks c ON c.id = (SELECT MAX(id) FROM weight_checks WHERE row_id = r.id)
        WHERE r.invalid = 0 AND {_CHECKED_SHEET}
    """):
        if row["sheet_id"] in found or (row["status"], row["reason"]) == ("no_rule", weight_check.MACHINE_NOT_CHECKED):
            continue
        written = (row["cell"] or "").strip()
        machines = (written,) if written else (row["sheet_machine"], row["checked_machine"])
        if any(weight_check.is_unchecked_machine(machine) for machine in machines):
            found.add(row["sheet_id"])
    return found


def sweep(conn, now, aliases=None):
    """K14 d: every non-invalid row of a checkable sheet with a photo time in the last 45 days. Writes a check only
    when the fingerprint or the result changed."""
    since = now - WINDOW
    sheet_ids = [row[0] for row in conn.execute(f"""
        SELECT DISTINCT r.sheet_id FROM rows r JOIN sheets s ON s.id = r.sheet_id
        WHERE r.invalid = 0 AND {_CHECKED_SHEET}
            AND EXISTS (SELECT 1 FROM photos p WHERE p.sheet_id = s.id AND p.uploaded_at >= ?)
        ORDER BY r.sheet_id
    """, (since.astimezone(timezone.utc).isoformat(),))]
    aliases = load_aliases() if aliases is None else aliases
    counts = Counts()
    for sheet_id in sheet_ids:
        counts.add(check_sheet(conn, sheet_id, now, aliases, not_before=since))
    return counts


def current_checks(conn, sheet_id):
    """The newest check of each row of a sheet, by row id (K16)."""
    return {row["row_id"]: row for row in conn.execute("""
        SELECT c.* FROM weight_checks c
        WHERE c.sheet_id = ? AND c.id = (SELECT MAX(id) FROM weight_checks WHERE row_id = c.row_id)
    """, (sheet_id,))}


_CHECKED_SHEET = f"(s.layout IS NULL OR s.layout IN ({', '.join(repr(l) for l in CHECKED_LAYOUTS)}))"


def _check_rows(conn, sheet_id, now, aliases, not_before):
    counts = Counts()
    sheet = conn.execute(f"SELECT * FROM sheets s WHERE s.id = ? AND {_CHECKED_SHEET}", (sheet_id,)).fetchone()
    if sheet is None:
        return counts
    raw = get_sheet_data(conn, sheet_id)
    shown = _prepare_rows(raw)
    try:
        formulas, formula_error = conn.execute("SELECT * FROM weight_formulas").fetchall(), None
    except Exception as error:  # shadow only (K7): the live results are still written
        formulas, formula_error = [], type(error).__name__
    for index, row in enumerate(raw):
        conn.execute("SAVEPOINT row_check")
        try:
            outcome = _check_row(conn, sheet, raw[index], shown, index, now, aliases, formulas, formula_error, not_before)
            conn.execute("RELEASE row_check")
            setattr(counts, outcome, getattr(counts, outcome) + 1)
        except Exception as error:
            conn.execute("ROLLBACK TO row_check")
            conn.execute("RELEASE row_check")
            log.warning("weight check of row %s failed: %s", row["id"], type(error).__name__)
            counts.failed += 1
    return counts


def _check_row(conn, sheet, raw_row, shown, index, now, aliases, formulas, formula_error, not_before):
    cells = shown[index]["cells"]
    display = {field: {"value": (cells.get(field) or {}).get("value"), "flag": (cells.get(field) or {}).get("flag")}
               for field in (*weight_check.INPUT_FIELDS, "film_type", "machine")}
    photo_id, photo_time, problem = _photo(conn, raw_row)
    if not_before is not None and photo_time is not None and photo_time < not_before:
        return "skipped"
    prev_length = shown[index - 1]["cells"].get("length_mm", {}).get("value") if index else None
    common = dict(cells=display, film_type=display["film_type"]["value"],
                  machine=display["machine"]["value"] or sheet["machine"], prev_length=prev_length,
                  photo={"id": photo_id, "time": photo_time and photo_time.isoformat(), "problem": problem},
                  customer_canon=None, plan=None, formula=None)
    record = weight_check.build_record(**common)
    shadow_error = None
    if weight_check.input_problem(record) is None and not weight_check.is_unchecked_machine(record["machine"]):
        customer, thickness, width = weight_check.plan_key(display)
        common["customer_canon"] = _canon(aliases, customer)
        lines = _locked_lines(conn, raw_row["id"], customer, thickness, width, photo_id, photo_time, aliases,
                              common["customer_canon"])
        if not lines:
            lines = plan_targets.candidate_lines(conn, customer, thickness, width, photo_time, aliases)
        common["plan"] = {"file_id": lines[0]["file_id"] if lines else None, "lines": [
            {"id": l["id"], "version": l["version"], "sheet": l["sheet"], "row": l["row"], "kl": l["target"],
             "metres": l["metres"], "code": l["code"]} for l in lines]}
        if lines and parse_stamp(lines[0]["plan_time"]) >= photo_time:  # R2.2: the plan came after the day it covers
            common["plan"]["later"] = True
        shadow_error = formula_error
        if not shadow_error:
            try:
                common["formula"] = weight_check.pick_formula(formulas, common["film_type"], common["customer_canon"],
                                                              common["machine"], now)
            except Exception as error:  # K7: a shadow failure never costs the live result
                shadow_error = type(error).__name__
        record = weight_check.build_record(**common)
    result = weight_check.compute(record)
    if shadow_error:
        result = replace(result, shadow_status="error", shadow_reason=shadow_error, shadow_target=None,
                         shadow_source=None)
    return _store(conn, sheet["id"], raw_row["id"], record, result, now)


def _locked_lines(conn, row_id, customer, thickness, width, photo_id, photo_time, aliases, customer_canon):
    """v2.1.3 R2.4: a row whose newest check used a plan line keeps that plan file while its customer, thickness, width
    and photo are unchanged, whatever imports came since. Returns the lines of the key in that exact file, or [] when
    the row has no such check, an input changed, or the file was withdrawn or no longer holds the key (the caller then
    selects afresh). The lock also holds through `no_rule` / `plan_no_metres` and `plan_conflict`: they store the file but
    no `plan:` source, and dropping the lock there would move the row to a newer file (v2.1.4 F01). `no_plan`,
    `incomplete` and `machine_not_checked` never lock."""
    current = conn.execute("SELECT * FROM weight_checks WHERE row_id = ? ORDER BY id DESC LIMIT 1", (row_id,)).fetchone()
    if current is None or current["plan_file_id"] is None:
        return []
    if not ((current["source"] or "").startswith("plan:")
            or (current["status"] == "no_rule" and current["reason"] in ("plan_no_metres", "plan_conflict"))):
        return []
    try:
        inputs = json.loads(current["inputs"])
    except (ValueError, TypeError):
        return []
    if not isinstance(inputs, dict):
        return []
    was = inputs.get("customer_canon")
    if was is None:  # an older record without the canonical name: compare the customer as written, folded
        same_customer = weight_check.fold(current["customer"]) == weight_check.fold(customer)
    else:  # the same case-insensitive match plan_targets.customer_keys makes
        same_customer = isinstance(was, str) and was.casefold() == customer_canon.casefold()
    if photo_time is None:
        same_time = current["photo_time"] is None
    else:  # equal instants, however the offset was written
        try:
            same_time = parse_stamp(current["photo_time"]) == photo_time
        except (ValueError, TypeError):
            return []
    same = (same_customer and current["thickness"] == float(thickness) and current["width"] == float(width)
            and current["photo_id"] == photo_id and same_time)
    return plan_targets.lines_in_file(conn, current["plan_file_id"], customer, thickness, width, aliases) if same else []


def _photo(conn, raw_row):
    """K15: (photo id, photo time, problem). The time is the Zalo send time of the photo that filed the row's net
    weight, else the photos.uploaded_at; never the sheet's latest photo."""
    cells = raw_row["cells"]
    net = cells.get("net_kg") or {}
    found = {net["source_photo_id"]} if net.get("source_photo_id") is not None else {
        c["source_photo_id"] for c in cells.values() if c["source"] == "ai" and c["source_photo_id"] is not None}
    if len(found) != 1:
        return None, None, weight_check.NO_PHOTO_TIME
    photo_id = found.pop()
    row = conn.execute("""
        SELECT p.uploaded_at, (SELECT COALESCE(z.sent_at, z.received_at) FROM zalo_inbox z
                               WHERE z.photo_id = p.id ORDER BY z.id LIMIT 1) AS sent
        FROM photos p WHERE p.id = ?
    """, (photo_id,)).fetchone()
    try:
        when = datetime.fromisoformat((row["sent"] or row["uploaded_at"]) if row else "")
    except ValueError:
        return photo_id, None, weight_check.NO_PHOTO_TIME
    return photo_id, (when if when.tzinfo else when.replace(tzinfo=timezone.utc)).astimezone(timezone.utc), None


def _store(conn, sheet_id, row_id, record, result, now):
    """Write the check unless the row's newest check has the same fingerprint and result (K2, K13)."""
    values = {
        "status": result.status, "reason": result.reason, "target_kg": _num(result.target), "source": result.source,
        "plan_file_id": result.plan_file_id, "plan_line_ids": json.dumps(list(result.line_ids)) if result.line_ids else None,
        "plan_product_codes": ", ".join(result.codes) or None, "diff_kg": _num(result.diff_kg),
        "diff_pct": _num(result.diff_pct), "shadow_target": _num(result.shadow_target),
        "shadow_source": result.shadow_source, "shadow_status": result.shadow_status,
        "shadow_reason": result.shadow_reason,
    }
    fingerprint = weight_check.fingerprint(record)
    current = conn.execute("SELECT * FROM weight_checks WHERE row_id = ? ORDER BY id DESC LIMIT 1", (row_id,)).fetchone()
    if (current is not None and current["fingerprint"] == fingerprint
            and ("error" not in (current["shadow_status"], values["shadow_status"])
                 or all(current[c] == values[c] for c in RESULT_COLUMNS))):
        return "unchanged"
    cells, tolerance = record["cells"], record["tolerance"]
    number = lambda field: _num(weight_check.parse_positive(cells[field][0]))
    conn.execute("""
        INSERT INTO weight_checks (row_id, sheet_id, checked_at, check_version, fingerprint, inputs, photo_id, photo_time,
            customer, product_word, machine, thickness, width, length, net_kg, status, reason, target_kg, source,
            plan_file_id, plan_line_ids, plan_product_codes, tolerance_pct, tolerance_floor_kg, tolerance_source,
            diff_kg, diff_pct, shadow_target, shadow_source, shadow_status, shadow_reason)
        VALUES (:row_id, :sheet_id, :checked_at, :check_version, :fingerprint, :inputs, :photo_id, :photo_time,
            :customer, :product_word, :machine, :thickness, :width, :length, :net_kg, :status, :reason, :target_kg,
            :source, :plan_file_id, :plan_line_ids, :plan_product_codes, :tolerance_pct, :tolerance_floor_kg,
            :tolerance_source, :diff_kg, :diff_pct, :shadow_target, :shadow_source, :shadow_status, :shadow_reason)
    """, {**values, "row_id": row_id, "sheet_id": sheet_id, "checked_at": now.astimezone(timezone.utc).isoformat(),
          "check_version": record["v"], "fingerprint": fingerprint,
          "inputs": json.dumps(record, sort_keys=True, ensure_ascii=False),
          "photo_id": record["photo"]["id"], "photo_time": record["photo"]["time"], "customer": cells["customer"][0],
          "product_word": record["film_type"] or None, "machine": record["machine"] or None,
          "thickness": number("thickness_mic"), "width": number("width_mm"), "length": number("length_mm"),
          "net_kg": number("net_kg"), "tolerance_pct": float(tolerance["pct"]),
          "tolerance_floor_kg": float(tolerance["floor_kg"]), "tolerance_source": tolerance["source"]})
    return "written"


def _num(value):
    return None if value is None else float(value)
