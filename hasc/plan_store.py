"""KHSX imports in SQLite (decision 013 part 1, spec r3 R1-R5, R10): store, import, back-fill, withdraw.

The PDF bytes live in plan_files.content, so a file and its row commit together. Nothing here writes a file or uses
a name as a path, and machine lookup (hasc.plans) never reads these tables.

A plan file moves received -> importing -> imported | failed, and any of them can be withdrawn:

    received --claim--> importing --parse ok, one commit--> imported
                            |--error--> failed --retry--> received
    withdrawn keeps `withdrawn_from`, and a restore returns there ('importing' returns to 'received')
"""
import hashlib
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

from hasc import plan_import

SCAN_EVERY = timedelta(hours=1)
ERROR_LENGTH = 300
LINE_FIELDS = ("customer", "customer_key", "order_date", "product", "code", "core", "note")


def stamp(moment):
    """UTC with microseconds, so a lookup cutoff a fraction of a second apart still orders two receipts correctly."""
    return moment.astimezone(timezone.utc).isoformat(timespec="microseconds")


def parse_stamp(text):
    return datetime.fromisoformat(text)


def store_file(conn, content, name, source, user_id, now):
    """Insert a received file. Returns (id, created); created is False when these bytes are already stored."""
    digest = hashlib.sha256(content).hexdigest()
    with conn:
        created = conn.execute(
            "INSERT INTO plan_files (sha256, content, display_name, source, uploaded_by, received_at, status) "
            "VALUES (?, ?, ?, ?, ?, ?, 'received') ON CONFLICT (sha256) DO NOTHING", (digest, content, name, source, user_id, stamp(now))).rowcount == 1
    file_id = conn.execute("SELECT id FROM plan_files WHERE sha256 = ?", (digest,)).fetchone()[0]
    return file_id, created


def reset_importing(conn):
    """At worker start: a file left importing by a crash goes back to received."""
    with conn:
        return conn.execute("UPDATE plan_files SET status = 'received' WHERE status = 'importing'").rowcount


def importing_ids(conn):
    """The ids of the files now importing, for a log line that names a file by id and never by name."""
    return [row["id"] for row in conn.execute("SELECT id FROM plan_files WHERE status = 'importing' ORDER BY id")]


def claim_next(conn):
    """The oldest received file, now importing; None when there is none. The guard keeps a withdrawal that lands
    between the select and the update from being overwritten."""
    row = conn.execute("SELECT id FROM plan_files WHERE status = 'received' ORDER BY id LIMIT 1").fetchone()
    if row is None:
        return None
    with conn:
        claimed = conn.execute("UPDATE plan_files SET status = 'importing' WHERE id = ? AND status = 'received'",
                               (row["id"],)).rowcount
    return row["id"] if claimed else None


def _insert_line(conn, file_id, line, check):
    columns = {"file_id": file_id, "page": line.page, "position": line.position, "layout": line.layout,
               "machine": line.machine, "raw_text": line.raw, "check_status": check.status, "check_rule": check.rule,
               "check_reason": check.reason, "total_kl_off": int(plan_import.total_kl_off(line))}
    columns.update({field: getattr(line, field) for field in LINE_FIELDS})
    for name in plan_import.NUMBERS:
        columns[f"{name}_text"] = line.text(name)
        columns[name] = line.value(name)
    conn.execute(f"INSERT INTO plan_lines ({', '.join(columns)}) VALUES ({', '.join('?' * len(columns))})",
                 tuple(columns.values()))


def _write_import(conn, file_id, parsed, verdicts, when, source, seconds):
    """One transaction. The status change comes first and only `importing` can take it, so a file withdrawn while it
    was parsed gets no lines and the commit changes nothing."""
    layouts = [line.layout for line, _ in verdicts]
    statuses = [check.status for _, check in verdicts]
    conn.execute("BEGIN IMMEDIATE")
    try:
        changed = conn.execute("""
            UPDATE plan_files SET status = 'imported', error = NULL, plan_time = ?, plan_time_source = ?, pages = ?,
                lines_standard = ?, lines_song_sao = ?, lines_bag = ?, lines_unparsed = ?,
                lines_ok = ?, lines_ask = ?, lines_none = ?, lines_skipped = ?, import_seconds = ?
            WHERE id = ? AND status = 'importing'
        """, (stamp(when), source, parsed.pages, layouts.count("standard"), layouts.count("song_sao"),
               layouts.count("bag"), layouts.count("unparsed"), statuses.count("ok"), statuses.count("ask"),
               statuses.count("none"), parsed.skipped, seconds, file_id)).rowcount
        if changed:
            for line, check in verdicts:
                _insert_line(conn, file_id, line, check)
        conn.commit()
        return bool(changed)
    except BaseException:
        conn.rollback()
        raise


def _fail(conn, file_id, error):
    message = f"{type(error).__name__}: {error}"[:ERROR_LENGTH]
    with conn:
        conn.execute("UPDATE plan_files SET status = 'failed', error = ? WHERE id = ? AND status = 'importing'",
                     (message, file_id))


def import_next(conn):
    """R4: import at most one received file. Returns True when it took one (imported, failed or withdrawn meanwhile)."""
    file_id = claim_next(conn)
    if file_id is None:
        return False
    started = time.perf_counter()
    try:
        row = conn.execute("SELECT content, display_name, received_at FROM plan_files WHERE id = ?",
                           (file_id,)).fetchone()
        parsed = plan_import.parse_pdf(bytes(row["content"]))
        verdicts = [(line, plan_import.check_line(line)) for line in parsed.lines]
        when, source = plan_import.plan_time(parsed, row["display_name"], parse_stamp(row["received_at"]))
        _write_import(conn, file_id, parsed, verdicts, when, source, time.perf_counter() - started)
    except Exception as error:
        _fail(conn, file_id, error)
    return True


def _identity(stat):
    return stat.st_size, stat.st_mtime_ns, stat.st_ino


class FolderScan:
    """R5: back-fill from HASC_PLAN_DIR. A PDF is stored only when its size and mtime match the previous scan, so
    a file is taken at the earliest one scan after it stops changing. The folder is only read. A name that is absent
    from a scan is forgotten, so a later file under that name is a new file whatever its size and mtime. A scan that
    cannot list the folder (unset, missing, unreadable) forgets every name for the same reason."""

    def __init__(self):
        self.previous = {}
        self.handled = {}

    def _forget(self):
        self.previous, self.handled = {}, {}

    def run(self, conn, plan_dir, now):
        """Returns how many files were stored, or None when the folder is unset or missing."""
        try:
            if plan_dir is None or not Path(plan_dir).is_dir():
                self._forget()
                return None
            entries = sorted(Path(plan_dir).iterdir())
        except OSError:
            self._forget()
            raise
        seen, stored = {}, 0
        for path in entries:
            if path.suffix.lower() != ".pdf" or not path.is_file():
                continue
            try:
                seen[path.name] = before = _identity(path.stat())
            except OSError:
                continue
            if self.previous.get(path.name) != before or self.handled.get(path.name) == before:
                continue
            try:
                content = path.read_bytes()
                after = _identity(path.stat())
            except OSError:
                continue
            if after != before:  # it changed while it was read: store nothing, look again next scan
                seen[path.name] = after
                continue
            stored += store_file(conn, content, path.name, "folder", None, now)[1]
            self.handled[path.name] = before
        self.previous = seen
        self.handled = {name: key for name, key in self.handled.items() if name in seen}
        return stored


def withdraw(conn, file_id, user_id, now):
    """R10: any status can be withdrawn. Returns False when the file is missing or already withdrawn."""
    with conn:
        return conn.execute("""
            UPDATE plan_files SET status = 'withdrawn', withdrawn_from = status, withdrawn_by = ?, withdrawn_at = ?
            WHERE id = ? AND status != 'withdrawn'
        """, (user_id, stamp(now), file_id)).rowcount == 1


def restore(conn, file_id):
    """R10: back to the status before withdrawal; a file withdrawn mid-import returns to received."""
    with conn:
        return conn.execute("""
            UPDATE plan_files SET status = CASE withdrawn_from WHEN 'importing' THEN 'received' ELSE withdrawn_from END,
                withdrawn_from = NULL, withdrawn_by = NULL, withdrawn_at = NULL
            WHERE id = ? AND status = 'withdrawn'
        """, (file_id,)).rowcount == 1


def retry(conn, file_id):
    """R3: a failed import goes back to received."""
    with conn:
        return conn.execute("UPDATE plan_files SET status = 'received', error = NULL WHERE id = ? AND status = 'failed'",
                            (file_id,)).rowcount == 1
