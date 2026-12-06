"""Nightly off-site backup (backup spec r1): made-up data, fake secrets, a real restic on a local repository."""
import bz2
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timedelta, timezone
import gc
import hashlib
import io
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import stat
import sys
import tempfile
import threading
import unittest
import urllib.request
from unittest import mock

from fastapi.testclient import TestClient

from hasc import backup
from hasc.db import create_sheet, create_user, get_connection
from hasc.web.app import create_app
from hasc.web.backup_status import read_backup_status
from hasc.web.security import hash_password

REPO_ROOT = Path(__file__).resolve().parent.parent
RESTIC_VERSION = "0.20.0"
RESTIC_LINUX_URL = f"https://github.com/restic/restic/releases/download/v{RESTIC_VERSION}/restic_{RESTIC_VERSION}_linux_amd64.bz2"
RESTIC_LINUX_SHA256 = "0ccd9fa7885074a24603b051e01bf9bd8b5e45d6a1791e9d9887e9e9372107f7"  # the release's SHA256SUMS
KEY_ID, APP_KEY, PASSWORD = "FAKEKEYID0123456789", "FAKEAPPKEY/abcdefghijklmnopqrstuvwxyz0123", "fake restic pass phrase 42"


def find_restic() -> str | None:
    if sys.platform == "win32":  # the real-restic tests and the sh stubs need a posix box; never fetch a Linux binary here
        return None
    on_path = shutil.which("restic")
    if on_path:
        return on_path
    cached = REPO_ROOT / ".venv" / f"restic-{RESTIC_VERSION}" / "restic"
    if not cached.exists():
        try:
            with urllib.request.urlopen(RESTIC_LINUX_URL, timeout=60) as r:
                packed = r.read()
        except OSError:
            return None
        if hashlib.sha256(packed).hexdigest() != RESTIC_LINUX_SHA256:
            return None
        cached.parent.mkdir(parents=True, exist_ok=True)
        cached.write_bytes(bz2.decompress(packed))
        cached.chmod(cached.stat().st_mode | stat.S_IXUSR)
    return str(cached)


RESTIC = find_restic()


class Install(unittest.TestCase):
    """A made-up C:\\HASC: data\\hasc.db with photos, config\\backup.env and logs."""
    restic = RESTIC

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "HASC"
        self.db_path = self.root / "data" / "hasc.db"
        self.repo = Path(self.tmp.name) / "repo"
        (self.root / "config").mkdir(parents=True)
        (self.root / "data" / "photos" / "2026").mkdir(parents=True)
        for i in range(3):
            (self.root / "data" / "photos" / "2026" / f"p{i}.jpg").write_bytes(os.urandom(2000) + bytes([i]))
        self.conn = get_connection(self.db_path)
        self.write_env()
        self.setup = backup.Setup(self.db_path, self.restic)

    def tearDown(self):
        self.conn.close()
        gc.collect()
        self.tmp.cleanup()

    def write_env(self, password=PASSWORD, key=APP_KEY, repository=None):
        (self.root / "config" / "backup.env").write_text(
            f"AWS_ACCESS_KEY_ID={KEY_ID}\nAWS_SECRET_ACCESS_KEY={key}\nRESTIC_PASSWORD={password}\n"
            f"RESTIC_REPOSITORY={repository or self.repo}\n", encoding="utf-8")

    def sheet(self, page_no):
        return create_sheet(self.conn, "form", "M1", "2026-12-04", 1, page_no)

    def cli(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = backup.main(["--db", str(self.db_path), "--restic", self.restic, *args])
        return code, out.getvalue(), err.getvalue()

    def assert_no_secret_anywhere(self, outcome, secrets):
        code, out, err = outcome
        self.assertEqual(code, 1)
        status = json.loads(self.setup.status.read_text(encoding="utf-8"))
        self.assertFalse(status["ok"])
        client = self.admin_client()
        with mock.patch.dict(os.environ, {"HASC_BACKUP_STATUS": str(self.setup.status)}):
            page = client.get("/ai").text
        self.assertIn("Sao lưu lỗi/quá hạn", page)
        for place, text in (("stdout", out), ("stderr", err), ("backup.log", self.setup.log.read_text(encoding="utf-8")),
                            ("status", self.setup.status.read_text(encoding="utf-8")), ("/ai page", page)):
            for secret in secrets:
                self.assertNotIn(secret, text, f"{secret!r} leaked into {place}")

    def admin_client(self):
        app = create_app(db_path=self.db_path)
        create_user(self.conn, "admin_user", hash_password("pass"), role="admin", active=1)
        client = TestClient(app)
        self.assertEqual(client.post("/api/login", json={"username": "admin_user", "password": "pass"}).status_code, 200)
        return client


@unittest.skipIf(sys.platform == "win32", "needs a posix restic binary")
@unittest.skipUnless(RESTIC, "no restic on PATH and the official linux release could not be downloaded")
class RunAndRestore(Install):
    def test_run_with_wal_writes_in_flight_then_restore_test_passes(self):
        self.assertEqual(backup.init_repository(self.setup), "Đã tạo kho lưu mới")
        self.assertEqual(backup.init_repository(self.setup), "Kho lưu đã có, giữ nguyên")
        reader = sqlite3.connect(self.db_path)  # an open reader keeps the WAL from being folded into the main file
        reader.execute("BEGIN").fetchall()
        reader.execute("SELECT COUNT(*) FROM sheets").fetchall()
        for page in range(1, 6):
            self.sheet(page)
        marker = self.sheet(99)
        self.assertGreater(os.path.getsize(f"{self.db_path}-wal"), 0)
        stop = threading.Event()

        def writer():
            conn = sqlite3.connect(self.db_path, timeout=30)
            page = 1000
            while not stop.is_set():
                conn.execute("INSERT INTO sheets (form, machine, production_date, shift, page_no, status_since) "
                             "VALUES ('form', 'M2', '2026-12-04', 1, ?, 'x')", (page,))
                conn.commit()
                page += 1
            conn.close()

        thread = threading.Thread(target=writer)
        thread.start()
        try:
            code, out, err = self.cli("run", "--prune")
        finally:
            stop.set()
            thread.join()
            reader.close()
        self.assertEqual((code, err), (0, ""), out)
        status = json.loads(self.setup.status.read_text(encoding="utf-8"))
        self.assertTrue(status["ok"])
        self.assertEqual(status["files"], 4)  # three photos and the database snapshot
        self.assertGreater(status["repo_bytes"], 0)
        target = Path(self.tmp.name) / "restored"
        code, out, err = self.cli("restore-test", str(target))
        self.assertEqual(code, 0, out + err)
        self.assertTrue(out.startswith("PASS"), out)
        restored = backup._restored(target, self.setup.snapshot_dir / "hasc.db")
        check = sqlite3.connect(restored)
        self.assertEqual(check.execute("PRAGMA integrity_check").fetchone()[0], "ok")
        self.assertEqual(check.execute("SELECT id FROM sheets WHERE page_no = 99").fetchone()[0], marker)
        check.close()

    def test_restore_test_refuses_a_target_inside_data_and_a_non_empty_target(self):
        backup.init_repository(self.setup)
        self.cli("run")
        before = sorted(p.name for p in (self.root / "data").rglob("*"))
        for target in (self.root / "data" / "restore", self.root / "data", self.root / "data" / "photos"):
            with self.subTest(target=target):
                code, out, err = self.cli("restore-test", str(target))
                self.assertEqual(code, 1)
                self.assertIn("không được nằm trong thư mục data", err)
        busy = Path(self.tmp.name) / "busy"
        busy.mkdir()
        (busy / "x.txt").write_text("x")
        code, out, err = self.cli("restore-test", str(busy))
        self.assertEqual((code, "phải trống" in err), (1, True))
        self.assertEqual([p.name for p in busy.iterdir()], ["x.txt"])
        self.assertEqual(before, sorted(p.name for p in (self.root / "data").rglob("*")))

    def photo_row(self, path, page):
        self.conn.execute("INSERT INTO photos (sheet_id, path, sha256, uploaded_at) VALUES (?, ?, ?, 'x')",
                          (self.sheet(page), str(path), Path(path).name))
        self.conn.commit()

    def test_a_missing_photos_folder_fails_the_run(self):
        backup.init_repository(self.setup)
        shutil.rmtree(self.root / "data" / "photos")
        code, out, err = self.cli("run")
        self.assertEqual(code, 1)
        self.assertIn("thư mục ảnh", err)
        status = json.loads(self.setup.status.read_text(encoding="utf-8"))
        self.assertFalse(status["ok"])

    def test_restore_test_names_the_photo_files_the_restore_lacks(self):
        backup.init_repository(self.setup)
        folder = self.root / "data" / "photos" / "2026"
        for i, p in enumerate(sorted(folder.iterdir())):
            self.photo_row(p, i + 1)
        self.assertEqual(self.cli("run")[0], 0)
        code, out, err = self.cli("restore-test", str(Path(self.tmp.name) / "r1"))
        self.assertEqual(code, 0, out + err)
        self.assertIn("0 photo file(s) missing", out)
        self.photo_row(folder / "never-saved.jpg", 50)  # a row whose file is not on disk
        code, out, err = self.cli("run")
        self.assertEqual(code, 1)  # the nightly run fails, naming the count, but still uploads the snapshot
        self.assertIn("1 ảnh", err)
        status = json.loads(self.setup.status.read_text(encoding="utf-8"))
        self.assertEqual((status["ok"], bool(status["snapshot_id"])), (False, True))
        self.assertIn("1 ảnh", status["error"])
        code, out, err = self.cli("restore-test", str(Path(self.tmp.name) / "r2"))
        self.assertEqual(code, 1)
        self.assertIn("FAIL (no photo file missing)", out)
        self.assertIn("1 photo file(s) missing", out)

    def test_an_incomplete_snapshot_is_never_forgotten_and_never_displaces_a_complete_one(self):
        backup.init_repository(self.setup)
        folder = self.root / "data" / "photos" / "2026"
        for i, p in enumerate(sorted(folder.iterdir())):
            self.photo_row(p, i + 1)
        env = self.setup.load_env()
        snap = backup.snapshot_db(self.setup)  # A: a complete snapshot from an earlier day, tagged as a good run tags it
        self.setup.restic_ok(env, "A", "backup", "--tag", "hasc", "--tag", "ok", "--time", "2026-11-30 10:00:00", str(snap), str(self.setup.photos))
        self.photo_row(folder / "never-saved.jpg", 50)
        self.assertEqual(self.cli("run")[0], 1)  # B: a photo is missing, so the snapshot stays untagged
        bad = json.loads(self.setup.status.read_text(encoding="utf-8"))["snapshot_id"]
        self.conn.execute("DELETE FROM photos WHERE path LIKE '%never-saved.jpg'")
        self.conn.commit()
        self.assertEqual(self.cli("run", "--prune")[0], 0)  # C: healthy again, with retention
        good = json.loads(self.setup.status.read_text(encoding="utf-8"))["snapshot_id"]
        snaps = {x["id"]: x for x in json.loads(self.setup.restic_run(env, "snapshots", "--json").stdout)}
        self.assertEqual(len(snaps), 3)  # A kept, B not forgotten, C new
        self.assertIn("ok", snaps[good]["tags"])
        self.assertNotIn("ok", snaps[bad]["tags"])
        self.assertTrue(any("ok" in x["tags"] and x["id"] not in (good, bad) for x in snaps.values()))

    @unittest.skipIf(hasattr(os, "geteuid") and os.geteuid() == 0, "root reads a chmod 000 file")
    def test_a_snapshot_restic_exits_3_on_is_never_tagged_ok_or_forgotten(self):
        backup.init_repository(self.setup)
        env = self.setup.load_env()
        snap = backup.snapshot_db(self.setup)  # A: complete, from an earlier day, tagged as a good run tags it
        self.setup.restic_ok(env, "A", "backup", "--tag", "hasc", "--tag", "ok", "--time", "2026-11-30 10:00:00", str(snap), str(self.setup.photos))
        unreadable = self.root / "data" / "photos" / "2026" / "p0.jpg"
        unreadable.chmod(0)
        try:
            code, out, err = self.cli("run")  # B: the file exists but cannot be read, restic exits 3
        finally:
            unreadable.chmod(0o644)
        self.assertEqual(code, 1)
        self.assertEqual(self.cli("run", "--prune")[0], 0)  # C: healthy, with retention
        snaps = json.loads(self.setup.restic_run(env, "snapshots", "--json").stdout)
        tags = sorted(tuple(x["tags"]) for x in snaps)
        self.assertEqual(tags, [("hasc",), ("hasc", "ok"), ("hasc", "ok")])  # A and C tagged, B (exit 3) not, and B was kept
        old = next(x for x in snaps if x["time"].startswith("2026-11-30"))
        out_dir = Path(self.tmp.name) / "a-restored"
        self.setup.restic_ok(env, "restore A", "restore", old["id"], "--target", str(out_dir))
        self.assertEqual(len(list(out_dir.rglob("p?.jpg"))), 3)  # every photo A holds is still there

    def test_restore_test_leaves_no_sqlite_files_in_the_data_folder(self):
        backup.init_repository(self.setup)
        self.sheet(1)
        self.assertEqual(self.cli("run")[0], 0)
        self.conn.close()
        for suffix in ("-wal", "-shm"):
            Path(f"{self.db_path}{suffix}").unlink(missing_ok=True)
        before = sorted(str(p) for p in (self.root / "data").rglob("*"))
        code, out, err = self.cli("restore-test", str(Path(self.tmp.name) / "r"))
        self.assertEqual(code, 0, out + err)
        self.assertEqual(before, sorted(str(p) for p in (self.root / "data").rglob("*")))

    def test_a_password_with_spaces_and_accents_works_untrimmed(self):
        password = " mật khẩu  42 "
        self.write_env(password=password)
        self.assertEqual(backup.init_repository(self.setup), "Đã tạo kho lưu mới")
        self.assertEqual(self.cli("run")[0], 0)
        self.assertEqual(self.setup.load_env()["RESTIC_PASSWORD"], password)

    def test_a_bad_password_leaks_nothing_and_is_a_failed_run(self):
        backup.init_repository(self.setup)
        self.write_env(password="another fake pass phrase 7")
        self.assert_no_secret_anywhere(self.cli("run"), ["another fake pass phrase 7", APP_KEY, KEY_ID])


@unittest.skipIf(sys.platform == "win32", "needs a posix restic binary")
@unittest.skipUnless(RESTIC, "no restic on PATH and the official linux release could not be downloaded")
class RestoreTimestampErrors(Install):
    """Windows restic restores security descriptors, so setting a folder's timestamp can fail after the data is in."""
    restic = RESTIC
    FOLDER_ERROR = ('echo "ignoring error for $t: failed to restore timestamp of \\"$t\\": Access is denied." >&2\n'
                    'echo "Fatal: There were 1 errors" >&2')

    def restore_with(self, errors, name, missing_photo=False):
        """Real backup, then a restore through a wrapper that runs the real restore and exits 1 with `errors` on stderr."""
        backup.init_repository(self.setup)
        photos = sorted((self.root / "data" / "photos" / "2026").iterdir()) + ([self.root / "never-saved.jpg"] if missing_photo else [])
        for i, p in enumerate(photos):
            self.conn.execute("INSERT INTO photos (sheet_id, path, sha256, uploaded_at) VALUES (?, ?, ?, 'x')",
                              (self.sheet(i + 1), str(p), p.name))
        self.conn.commit()
        self.cli("run")
        wrapper = Path(self.tmp.name) / "restic-wrap"
        wrapper.write_text(f'#!/bin/sh\n"{RESTIC}" "$@"\n[ "$1" = restore ] || exit $?\nfor t; do :; done\n{errors}\nexit 1\n')
        wrapper.chmod(0o755)
        self.restic = str(wrapper)
        return self.cli("restore-test", str(Path(self.tmp.name) / name))

    def test_exit_1_with_only_folder_timestamp_errors_and_good_data_passes(self):
        code, out, err = self.restore_with(self.FOLDER_ERROR, "r1")
        self.assertEqual(code, 0, out + err)
        self.assertTrue(out.startswith("PASS"), out)
        self.assertIn("ignored 1 folder timestamp error(s)", self.setup.log.read_text(encoding="utf-8"))

    def test_exit_1_with_another_error_fails(self):
        code, out, err = self.restore_with(self.FOLDER_ERROR + '\necho "ignoring error for x: no space left" >&2', "r2")
        self.assertEqual(code, 1)
        self.assertIn("FAILED", err)

    def test_exit_1_with_timestamp_errors_but_a_missing_photo_fails(self):
        code, out, err = self.restore_with(self.FOLDER_ERROR, "r3", missing_photo=True)
        self.assertEqual(code, 1)
        self.assertIn("FAIL (no photo file missing)", out)


@unittest.skipIf(sys.platform == "win32", "the restic stubs are sh scripts")
class Leaks(Install):
    restic = None

    def stub(self, body):
        path = Path(self.tmp.name) / "restic-stub"
        path.write_text("#!/bin/sh\n" + body)
        path.chmod(0o755)
        self.setup = backup.Setup(self.db_path, str(path))
        self.restic = str(path)

    def test_a_restic_that_prints_its_secrets_is_blanked_out_everywhere(self):
        self.stub('echo "Fatal: Access Denied for key $AWS_ACCESS_KEY_ID secret $AWS_SECRET_ACCESS_KEY pass $RESTIC_PASSWORD repo $RESTIC_REPOSITORY" >&2\n'
                  'echo "{\\"message_type\\":\\"error\\",\\"k\\":\\"$AWS_SECRET_ACCESS_KEY\\"}"\nexit 1\n')
        self.assert_no_secret_anywhere(self.cli("run"), [KEY_ID, APP_KEY, PASSWORD, str(self.repo)])
        self.assertIn("***", self.setup.log.read_text(encoding="utf-8"))  # the line is there, blanked

    def test_a_run_unlocks_stale_locks_before_it_backs_up(self):
        self.stub('echo "$1" >> "$0.calls"\n'
                  '[ "$1" = backup ] && echo \'{"message_type":"summary","snapshot_id":"abc","total_files_processed":4,"data_added":9}\'\n'
                  '[ "$1" = stats ] && echo \'{"total_size":5}\'\n'
                  'exit 0\n')
        self.assertEqual(self.cli("run")[0], 0)
        self.assertEqual(Path(self.restic + ".calls").read_text().split()[:2], ["unlock", "backup"])

    def test_a_failed_stats_makes_the_run_fail(self):
        self.stub('[ "$1" = backup ] && echo \'{"message_type":"summary","snapshot_id":"abc","total_files_processed":4,"data_added":9}\'\n'
                  '[ "$1" = stats ] && exit 1\nexit 0\n')
        code, out, err = self.cli("run")
        self.assertEqual(code, 1)
        self.assertFalse(json.loads(self.setup.status.read_text(encoding="utf-8"))["ok"])

    def test_leftover_restic_overrides_are_not_passed_on(self):
        self.stub('env | grep "^RESTIC_" > "$0.env"\nexit 1\n')
        leftovers = {"RESTIC_PASSWORD_FILE": "/x/pw", "RESTIC_PASSWORD_COMMAND": "echo hi", "RESTIC_REPOSITORY_FILE": "/x/repo"}
        with mock.patch.dict(os.environ, leftovers):
            self.cli("run")
        seen = Path(self.restic + ".env").read_text()
        self.assertIn("RESTIC_PASSWORD=", seen)
        for name in leftovers:
            self.assertNotIn(name, seen)

    def test_no_secret_is_ever_on_a_command_line(self):
        self.stub('echo "$@" > "$0.args"\nexit 1\n')
        self.cli("run")
        args = Path(self.restic + ".args").read_text()
        for secret in (KEY_ID, APP_KEY, PASSWORD):
            self.assertNotIn(secret, args)


class Status(unittest.TestCase):
    NOW = datetime(2026, 12, 5, 12, 0, tzinfo=timezone.utc)

    def read(self, data):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "backup-status.json"
            if data is not None:
                path.write_text(data if isinstance(data, str) else json.dumps(data), encoding="utf-8")
            return read_backup_status(str(path), self.NOW)

    def good(self, hours_ago, **extra):
        at = (self.NOW - timedelta(hours=hours_ago)).isoformat()
        return {"at": at, "ok_at": at, "ok": True, "files": 11, "repo_bytes": 3 * 1024 * 1024, "error": None, **extra}

    def test_ok_overdue_failed_and_not_configured(self):
        ok = self.read(self.good(5))
        self.assertEqual((ok["state"], ok["photos"], ok["size"]), ("ok", 10, "3,0 MB"))
        self.assertEqual(self.read(self.good(37))["state"], "bad")
        self.assertEqual(self.read(self.good(35))["state"], "ok")
        failed = self.read({**self.good(30), "ok": False, "error": "x"})
        self.assertEqual(failed["state"], "bad")
        self.assertEqual(failed["ok_at"], self.NOW - timedelta(hours=30))
        self.assertEqual(self.read(None), {"state": "off"})
        self.assertEqual(self.read("not json")["state"], "bad")

    def test_backup_env_decides_whether_it_is_switched_on(self):
        with tempfile.TemporaryDirectory() as d:
            env, status = Path(d) / "backup.env", Path(d) / "backup-status.json"
            env.write_text("x")
            setup_at = self.NOW - timedelta(hours=10)
            os.utime(env, (setup_at.timestamp(), setup_at.timestamp()))
            read = lambda: read_backup_status(str(status), self.NOW, str(env))
            self.assertEqual(read()["state"], "wait")  # set up 10 h ago, no run yet
            late = self.NOW - timedelta(hours=37)
            os.utime(env, (late.timestamp(), late.timestamp()))
            self.assertEqual((read()["state"], read()["ok_at"]), ("bad", None))  # the first run never wrote a status
            status.write_text(json.dumps({**self.good(5)}), encoding="utf-8")
            self.assertEqual(read()["state"], "ok")
            env.unlink()
            status.write_text(json.dumps({**self.good(50), "ok": False}), encoding="utf-8")
            self.assertEqual(read(), {"state": "off"})  # leftover status, backup switched off

    def test_backup_env_removed_between_the_checks_means_off_not_an_error(self):
        with tempfile.TemporaryDirectory() as d:
            env = Path(d) / "backup.env"
            env.write_text("x")
            with mock.patch("hasc.web.backup_status.os.path.getmtime", side_effect=FileNotFoundError):
                self.assertEqual(read_backup_status(str(Path(d) / "none.json"), self.NOW, str(env)), {"state": "off"})

    def test_the_banner_follows_backup_env(self):
        with tempfile.TemporaryDirectory() as d:
            db = Path(d) / "t.db"
            app = create_app(db_path=db)
            conn = get_connection(db)
            create_user(conn, "admin_user", hash_password("pass"), role="admin", active=1)
            conn.close()
            env, status = Path(d) / "backup.env", Path(d) / "backup-status.json"
            client = TestClient(app)
            client.post("/api/login", json={"username": "admin_user", "password": "pass"})

            def office():
                with mock.patch.dict(os.environ, {"HASC_BACKUP_STATUS": str(status), "HASC_BACKUP_ENV": str(env)}):
                    return client.get("/office").text, client.get("/ai").text

            env.write_text("x")
            old = (datetime.now(timezone.utc) - timedelta(hours=40)).timestamp()
            os.utime(env, (old, old))
            page, ai = office()
            self.assertIn("Sao lưu dữ liệu đang lỗi hoặc quá hạn (lần tốt gần nhất: chưa có)", page)
            self.assertIn("Sao lưu lỗi/quá hạn", ai)
            env.unlink()
            status.write_text(json.dumps({"ok": False, "ok_at": None}), encoding="utf-8")
            page, ai = office()
            self.assertNotIn("Sao lưu dữ liệu đang lỗi", page)
            self.assertIn("Chưa bật sao lưu", ai)

    def test_the_red_banner_is_for_admins_on_a_failed_or_overdue_backup_only(self):
        with tempfile.TemporaryDirectory() as d:
            db = Path(d) / "t.db"
            app = create_app(db_path=db)
            conn = get_connection(db)
            for n, r in (("emp_user", "employee"), ("boss_user", "boss"), ("admin_user", "admin")):
                create_user(conn, n, hash_password("pass"), role=r, active=1)
            conn.close()
            status = Path(d) / "backup-status.json"
            now = datetime.now(timezone.utc)

            def seen(user, data):
                status.unlink(missing_ok=True)
                if data is not None:
                    status.write_text(json.dumps(data), encoding="utf-8")
                client = TestClient(app)
                client.post("/api/login", json={"username": user, "password": "pass"})
                with mock.patch.dict(os.environ, {"HASC_BACKUP_STATUS": str(status)}):
                    pages = [client.get(path).text for path in ("/office", "/ai")]
                return ["Sao lưu dữ liệu đang lỗi hoặc quá hạn" in text for text in pages][0]

            ok = {"ok": True, "ok_at": (now - timedelta(hours=2)).isoformat(), "files": 3}
            overdue = {**ok, "ok_at": (now - timedelta(hours=40)).isoformat()}
            failed = {**ok, "ok": False, "error": "x"}
            self.assertTrue(seen("admin_user", failed))
            self.assertTrue(seen("admin_user", overdue))
            for data in (ok, None):
                self.assertFalse(seen("admin_user", data))
            for user in ("emp_user", "boss_user"):
                for data in (failed, overdue, ok, None):
                    self.assertFalse(seen(user, data), user)
            client = TestClient(app)
            client.post("/api/login", json={"username": "admin_user", "password": "pass"})
            status.write_text(json.dumps(failed), encoding="utf-8")
            with mock.patch.dict(os.environ, {"HASC_BACKUP_STATUS": str(status)}):
                office = client.get("/office").text
                ai = client.get("/ai").text
            self.assertRegex(office, r'alert--error budget-alert" role="alert" id="backup-banner">\s*Sao lưu dữ liệu đang lỗi hoặc quá hạn \(lần tốt gần nhất: \d\d/\d\d/\d{4} \d\d:\d\d\)\. <a href="/ai">Xem</a>')
            self.assertLess(ai.index('id="zalo-senders"'), ai.index('id="backup-card"'))
            self.assertIn("<h2 class=\"card__title\">Sao lưu dữ liệu</h2>", ai)

    def test_the_ai_page_shows_each_state_to_admins_only(self):
        with tempfile.TemporaryDirectory() as d:
            db = Path(d) / "t.db"
            app = create_app(db_path=db)
            conn = get_connection(db)
            for n, r in (("boss_user", "boss"), ("admin_user", "admin")):
                create_user(conn, n, hash_password("pass"), role=r, active=1)
            conn.close()
            status = Path(d) / "backup-status.json"

            def page(user, data):
                status.unlink(missing_ok=True)
                if data is not None:
                    status.write_text(json.dumps(data), encoding="utf-8")
                client = TestClient(app)
                client.post("/api/login", json={"username": user, "password": "pass"})
                with mock.patch.dict(os.environ, {"HASC_BACKUP_STATUS": str(status)}):
                    return client.get("/ai").text

            now = datetime.now(timezone.utc)
            fresh = {"ok": True, "ok_at": (now - timedelta(hours=2)).isoformat(), "files": 11, "repo_bytes": 5 * 1024 ** 3}
            text = page("admin_user", fresh)
            self.assertRegex(text, r"Sao lưu: \d\d/\d\d/\d{4} \d\d:\d\d OK, <span class=\"num\">10</span> ảnh, 5,0 GB")
            self.assertNotIn("alert--error\" id=\"backup-line\"", text)
            late = page("admin_user", {**fresh, "ok_at": (now - timedelta(hours=40)).isoformat()})
            self.assertRegex(late, r'alert--error" id="backup-line" role="alert">Sao lưu lỗi/quá hạn: \d\d/\d\d/\d{4}')
            failed = page("admin_user", {**fresh, "ok": False})
            self.assertIn("Sao lưu lỗi/quá hạn", failed)
            self.assertIn("Chưa bật sao lưu", page("admin_user", None))
            self.assertNotIn("backup-line", page("boss_user", fresh))


class Pin(unittest.TestCase):
    def test_restic_is_pinned_by_url_and_sha256_and_lands_in_bin(self):
        build = (REPO_ROOT / "windows" / "build_bundle.ps1").read_text(encoding="utf-8")
        url = re.search(r'\$ResticUrl = "([^"]+)"', build).group(1)
        sha = re.search(r'\$ResticSha256 = "([0-9a-f]{64})"', build).group(1)
        self.assertEqual(url, f"https://github.com/restic/restic/releases/download/v{RESTIC_VERSION}/restic_{RESTIC_VERSION}_windows_amd64.zip")
        self.assertEqual(sha, "bba9061c3dce081701ab353ec8cb73a78be73b71a538aad560f2d1067602b7fe")  # SHA256SUMS of the release
        self.assertIn('Get-Checked $ResticUrl "$work\\restic.zip" $ResticSha256', build)
        self.assertIn('"$stage\\bin\\restic.exe"', build)
        install = (REPO_ROOT / "windows" / "install.ps1").read_text(encoding="utf-8")
        self.assertIn('"bin\\restic.exe"', install)


class SetupScript(unittest.TestCase):
    def text(self, name):
        return (REPO_ROOT / "windows" / name).read_text(encoding="utf-8")

    def test_backup_setup_takes_secrets_from_stdin_only_and_never_reinitialises(self):
        script = self.text("backup-setup.ps1")
        self.assertIn("StdIn.ReadLine()", script)
        self.assertNotRegex(script, r"(?i)param\([^)]*(AccessKey|SecretKey|ResticPassword|Repository|AwsSecret)")
        for name in ("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "RESTIC_PASSWORD", "RESTIC_REPOSITORY"):
            self.assertIn(name, script)
        self.assertNotIn("restic init", script)  # `hasc.backup init` creates the repository only when it does not exist
        self.assertIn("hasc.backup", script)

    def test_setup_init_does_not_redirect_into_backup_log(self):
        # hasc.backup opens backup.log itself; a cmd redirect holding it open makes that append fail on Windows.
        script = self.text("backup-setup.ps1")
        init = next(l for l in script.splitlines() if "hasc.backup" in l and " init " in l)
        self.assertNotIn("backup.log", init)
        self.assertIn("backup-setup.log", init)

    def test_install_registers_the_task_only_when_backup_env_exists(self):
        install = self.text("install.ps1")
        self.assertTrue(re.search(r'if \(Test-Path \$backupEnv\) \{[^}]*Register-BackupTask', install))
        self.assertNotIn("Read-Text \"Backup", install)
        common = self.text("common.ps1")
        for part in ("-StartWhenAvailable", "-MultipleInstances IgnoreNew", "-Hours 3", '-Daily -At "02:00"', "SeBatchLogonRight", "-Password"):
            self.assertIn(part, common)
        self.assertIn("HASC backup", self.text("delete.ps1"))

    def test_windows_scripts_follow_the_round_3_and_4_fixes(self):
        setup, common, install, delete = (self.text(n) for n in ("backup-setup.ps1", "common.ps1", "install.ps1", "delete.ps1"))
        init = next(line for line in setup.splitlines() if "Invoke-AsHasc" in line and "init" in line)
        self.assertIn('`"$Py`"', init)  # the executable is quoted
        self.assertTrue(init.rstrip().endswith("$Code"))  # run from HASC-OCR, where the hasc package is
        self.assertLess(setup.index("--env-file"), setup.index("copy /y `\"$draft"))  # probe the draft, then replace backup.env
        self.assertIn("UTF8Encoding $false", setup)
        self.assertNotIn("-Encoding ASCII", setup)
        self.assertIn("LastTaskResult", setup)
        self.assertIn("-WorkingDirectory (Join-Path $InstallDir \"HASC-OCR\")", common)
        self.assertLess(install.index("Stop-BackupTask"), install.index("robocopy.exe"))
        self.assertIn("Unregister-ScheduledTask -TaskName \"HASC backup\"", install)  # no backup.env: no task
        self.assertLess(delete.index("Stop-BackupTask"), delete.index("robocopy.exe"))
        self.assertIn("HASC_BACKUP_ENV", install)
        # the draft is unique, in logs (config is EFS-encrypted: admin cannot create files there), deleted in finally; the old env is restored if registration throws
        self.assertIn('Join-Path $Logs "backup.env.$stamp.new"', setup)
        self.assertNotIn('Join-Path $Config "backup.env.$stamp.new"', setup)
        self.assertIn('Join-Path $Config "backup.env.$stamp.old"', setup)  # the old copy is made as hasc, in config
        self.assertIn("[guid]::NewGuid()", setup)
        self.assertRegex(setup, r"finally \{\s*Remove-Item \$draft -Force")
        for text in (setup, install):  # round 6: leftovers of an interrupted setup are deleted
            self.assertIn('Remove-Item (Join-Path $Logs "backup.env.*.new"), (Join-Path $Config "backup.env.*.new"), (Join-Path $Config "backup.env.*.old") -Force', text)
        self.assertRegex(setup, r"try \{ Register-BackupTask \$InstallDir \}\s*catch \{[^}]*copy /y `\"\$old`\" `\"\$live")
        # round 5
        self.assertNotIn("cipher", setup)  # no EFS hand-over: the draft is in logs and only hasc writes to config
        self.assertNotIn("[IO.File]::WriteAllText($live", setup)  # admin never creates a file in config
        self.assertRegex(setup, r'Mutex\(\$false, "Global\\HascBackupSetup"\)')
        self.assertIn("$mutex.WaitOne(0)", setup)
        self.assertRegex(setup, r"finally \{\s*\$mutex\.ReleaseMutex\(\)")
        self.assertRegex(setup, r"\$keepOld = \$true\s*if \(\$hadEnv\)[^\n]*\n\s*\$keepOld = \$false")  # a failed copy back keeps .old
        self.assertIn("if (-not $keepOld) { Remove-Item $old", setup)
        self.assertRegex(install, r"try \{ Register-BackupTask \$InstallDir \}\s*catch \{ Write-Warning")  # registration is not fatal
        self.assertLess(install.index("$script:FilesTouched = $true"), install.index("robocopy.exe"))
        self.assertLess(delete.index("$script:FilesTouched = $true"), delete.index("robocopy.exe"))
        for text in (install, delete):
            self.assertIn("if ($script:BackupTaskDisabled -and -not $script:FilesTouched) { Enable-ScheduledTask", text)
        stop = common[common.index("function Stop-BackupTask"):common.index("function Test-HascPassword")]
        self.assertIn('-ErrorAction Stop', stop)
        self.assertIn('Category -eq "ObjectNotFound"', stop)
        self.assertIn('$busy = @("Running", "Queued")', stop)
        # stdin: bytes as UTF-8 from the stdin handle, no console encoding call
        self.assertIn("[Console]::OpenStandardInput()", setup)
        self.assertNotRegex(setup, r"\[Console\]::InputEncoding\s*=")
        self.assertNotIn("[Console]::In.ReadLine()", setup)
        # the stop helper throws when the task still runs, does not swallow the stop error, and flags only what it disabled
        stop = common[common.index("function Stop-BackupTask"):common.index("function Test-HascPassword")]
        self.assertNotIn("SilentlyContinue\n    for", stop)
        self.assertRegex(stop, r'Stop-ScheduledTask -TaskName "HASC backup" \}')
        self.assertIn("throw", stop)
        self.assertIn('if ($task.State -ne "Disabled") { $script:BackupTaskDisabled = $true }', stop)
        # re-enable only when this run disabled it


if __name__ == "__main__":
    unittest.main()
