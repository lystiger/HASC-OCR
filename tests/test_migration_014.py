"""Migration 014 (KHSX import spec r4, criterion 1): on an empty database and on one built by 001-013 with data."""
import gc
import shutil
import sqlite3
import tempfile
import unittest
from pathlib import Path

from hasc.db import get_connection
from hasc.db.migrations import get_migrations_dir, migrate

NEW_TABLES = {"plan_files", "plan_lines", "plan_line_edits"}
NOW = "2026-12-01T01:00:00+00:00"

# One row in every table that exists at 013, written with the columns that table needs and nothing else.
ROWS = [
    "INSERT INTO users (username, password_hash, role, created_at) VALUES ('anh', 'x', 'admin', '%(now)s')",
    "INSERT INTO sessions (id, user_id, created_at, expires_at) VALUES ('s1', 1, '%(now)s', '%(now)s')",
    "INSERT INTO sheets (form, machine, production_date, shift, status_since) VALUES ('F', 'T1', '2026-11-30', 1, '%(now)s')",
    "INSERT INTO photos (sheet_id, path, sha256, uploaded_at) VALUES (1, '/p/a.jpg', 'aa', '%(now)s')",
    "INSERT INTO read_jobs (photo_id, queued_at) VALUES (1, '%(now)s')",
    "INSERT INTO page_values (sheet_id, field, value) VALUES (1, 'day', '30')",
    "INSERT INTO rows (sheet_id, row_key, position) VALUES (1, '1', 1)",
    "INSERT INTO cells (row_id, field, value) VALUES (1, 'net_kg', '13,2')",
    "INSERT INTO not_running (machine, production_date, shift, reason, marked_at) VALUES ('T6', '2026-11-30', 2, 'x', '%(now)s')",
    "INSERT INTO events (at, user_id, action, sheet_id) VALUES ('%(now)s', 1, 'moved', 1)",
    "INSERT INTO app_settings (key, value, updated_at) VALUES ('budget', '1', '%(now)s')",
    "INSERT INTO zalo_inbox (chat_id, chat_type, message_id, staging, command, received_at, status) "
    "VALUES ('c', 'PRIVATE', 'm', 0, 0, '%(now)s', 'received')",
    "INSERT INTO zalo_receiver (id, heartbeat_at) VALUES (1, '%(now)s')",
    "INSERT INTO zalo_summary (production_date, chat_id, status) VALUES ('2026-11-30', 'c', 'sent')",
    "INSERT INTO zalo_senders (sender_id, joined_at) VALUES ('u1', '%(now)s')",
    "INSERT INTO gate_calls (inbox_id, at, ok) VALUES (1, '%(now)s', 1)",
    "INSERT INTO ai_calls (at, kind, outcome) VALUES ('%(now)s', 'read', 'ok')",
    "INSERT INTO health_checks (name, state, since) VALUES ('website', 'ok', '%(now)s')",
    "INSERT INTO notifications (key, chat_id, text, status, created_at, expires_at) "
    "VALUES ('k', 'c', 't', 'sent', '%(now)s', '%(now)s')",
    "INSERT INTO watchdog_runs (at, finished_at) VALUES ('%(now)s', '%(now)s')",
]


class Migration014(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.root = Path(tmp.name)
        self.addCleanup(tmp.cleanup)
        self.addCleanup(gc.collect)

    def tables(self, conn):
        return {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}

    def test_criterion_1_applies_on_an_empty_database(self):
        conn = get_connection(self.root / "empty.db")
        self.addCleanup(conn.close)
        self.assertTrue(NEW_TABLES <= self.tables(conn))
        self.assertIn("014_plan_import.sql", [r[0] for r in conn.execute("SELECT version FROM schema_migrations")])
        for table in NEW_TABLES:
            self.assertEqual(conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0], 0)

    def test_criterion_1_applies_on_a_database_built_by_001_to_013_with_rows_in_every_table(self):
        old = self.root / "upto013"
        old.mkdir()
        for sql in get_migrations_dir().glob("*.sql"):
            if sql.name < "014":
                shutil.copy(sql, old)
        conn = get_connection(self.root / "full.db", auto_migrate=False)
        self.addCleanup(conn.close)
        migrate(conn, old)
        through_014 = self.root / "upto014"  # later migrations are not this test's business
        through_014.mkdir()
        for sql in get_migrations_dir().glob("*.sql"):
            if sql.name < "015":
                shutil.copy(sql, through_014)
        for statement in ROWS:
            conn.execute(statement % {"now": NOW})
        conn.commit()
        before = self.tables(conn) - {"sqlite_sequence", "schema_migrations"}
        empty = [t for t in before if conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] == 0]
        self.assertEqual(empty, [], "every table at 013 must hold a row before 014 applies")
        snapshot = {t: [tuple(r) for r in conn.execute(f"SELECT * FROM {t} ORDER BY 1, 2")] for t in before}

        self.assertEqual(migrate(conn, through_014), ["014_plan_import.sql"])

        self.assertEqual(self.tables(conn) - {"sqlite_sequence", "schema_migrations"}, before | NEW_TABLES)
        after = {t: [tuple(r) for r in conn.execute(f"SELECT * FROM {t} ORDER BY 1, 2")] for t in before}
        self.assertEqual(after, snapshot)
        self.assertEqual(conn.execute("PRAGMA foreign_key_check").fetchall(), [])
        conn.execute("INSERT INTO plan_files (sha256, content, display_name, source, uploaded_by, received_at, status) "
                     "VALUES ('h', x'504b0304', 'a.xlsx', 'web', 1, ?, 'received')", (NOW,))
        conn.execute("INSERT INTO plan_lines (file_id, sheet, row, layout, machine, check_status, check_rule) "
                     "VALUES (1, 'KHSX 12.26', 12, 'standard', 'T1', 'ask', 2)")
        conn.execute("INSERT INTO plan_line_edits (line_id, action, user_id, at) VALUES (1, 'keep', 1, ?)", (NOW,))
        conn.commit()

    def test_criterion_1_the_new_tables_refuse_values_outside_their_vocabulary(self):
        conn = get_connection(self.root / "checks.db")
        self.addCleanup(conn.close)
        insert = ("INSERT INTO plan_files (sha256, content, display_name, source, received_at, status) "
                  "VALUES (?, x'00', 'a', ?, ?, ?)")
        conn.execute(insert, ("a", "folder", NOW, "received"))
        for args in (("a", "folder", NOW, "received"), ("b", "ftp", NOW, "received"), ("c", "web", NOW, "done")):
            with self.subTest(args), self.assertRaises(sqlite3.IntegrityError):
                conn.execute(insert, args)

    def test_criterion_1_plan_lines_hold_sheet_row_and_formula_and_the_vocabulary_of_r4(self):
        conn = get_connection(self.root / "lines.db")
        self.addCleanup(conn.close)
        columns = {r["name"] for r in conn.execute("PRAGMA table_info(plan_lines)")}
        self.assertTrue({"sheet", "row", "kl_formula"} <= columns)
        self.assertFalse({"page", "position", "raw_text"} & columns)
        conn.execute("INSERT INTO plan_files (sha256, content, display_name, source, received_at, status) "
                     "VALUES ('h', x'504b0304', 'a.xlsx', 'web', ?, 'received')", (NOW,))
        insert = ("INSERT INTO plan_lines (file_id, sheet, row, layout, machine, check_status, check_rule) "
                  "VALUES (1, ?, ?, ?, 'T1', ?, 5)")
        conn.execute(insert, ("KHSX 12.26", 12, "standard", "ok"))
        for args in (("KHSX 12.26", 12, "standard", "ok"), ("s", 1, "bag", "ok"), ("s", 1, "standard", "none")):
            with self.subTest(args), self.assertRaises(sqlite3.IntegrityError):  # same sheet and row; old vocabulary
                conn.execute(insert, args)
        for source in ("saved", "received"):
            conn.execute("UPDATE plan_files SET plan_time_source = ?", (source,))
        for source in ("header", "file_name"):
            with self.subTest(source), self.assertRaises(sqlite3.IntegrityError):
                conn.execute("UPDATE plan_files SET plan_time_source = ?", (source,))

    def test_criterion_1_applying_twice_changes_nothing(self):
        conn = get_connection(self.root / "twice.db")
        self.addCleanup(conn.close)
        self.assertEqual(migrate(conn), [])


if __name__ == "__main__":
    unittest.main()
