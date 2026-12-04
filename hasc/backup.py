"""Nightly off-site backup (spec backup-spec r1): python -m hasc.backup [--db PATH] run | init | restore-test TARGET

`run` snapshots the database with SQLite's backup API (consistent while the app writes), checks it, uploads
it and the photos with restic, thins old snapshots and writes logs\\backup-status.json for the /ai page.
Folders are found from the database path: <root>\\data\\hasc.db, <root>\\config\\backup.env,
<root>\\logs, <root>\\bin\\restic.exe. Secrets live only in backup.env and in restic's environment: they
are never put on a command line, and every line written anywhere has them blanked out first.
"""
import argparse
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import sqlite3
import shutil
import subprocess
import sys
import tempfile

from hasc.console import make_output_safe
from hasc.db import get_default_db_path, get_default_photos_dir

REQUIRED_KEYS = ("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "RESTIC_PASSWORD", "RESTIC_REPOSITORY")
# restic reads these before RESTIC_PASSWORD / RESTIC_REPOSITORY: a leftover from a manual restore must not win.
RESTIC_OVERRIDES = ("RESTIC_PASSWORD_FILE", "RESTIC_PASSWORD_COMMAND", "RESTIC_REPOSITORY_FILE")
LOG_LIMIT = 10 * 1024 * 1024
KEEP = ("--keep-daily", "7", "--keep-weekly", "4", "--keep-monthly", "12")
RESTIC_NO_REPOSITORY = 10  # `restic cat config` on a repository that does not exist yet
SUNDAY = 6


class BackupError(Exception):
    """A failed step. The message is ours, short and free of secrets: it goes into the status file."""


class Setup:
    def __init__(self, db_path, restic=None):
        self.db = Path(db_path).resolve()
        self.data = self.db.parent
        self.root = self.data.parent
        self.env_file = self.root / "config" / "backup.env"
        self.logs = self.root / "logs"
        self.log = self.logs / "backup.log"
        self.status = self.logs / "backup-status.json"
        self.snapshot_dir = self.data / "backups" / "nightly"
        self.photos = get_default_photos_dir(db_path=self.db)
        bundled = self.root / "bin" / "restic.exe"
        self.restic = str(restic or os.environ.get("HASC_RESTIC") or (bundled if bundled.exists() else "restic"))
        self.secrets: dict[str, str] = {}

    def scrub(self, text: str) -> str:
        for value in self.secrets.values():
            if value:
                text = text.replace(value, "***")
        return text

    def load_env(self) -> dict[str, str]:
        try:
            lines = self.env_file.read_text(encoding="utf-8-sig").splitlines()  # a password keeps its spaces
        except OSError:
            raise BackupError("Không đọc được backup.env") from None
        values = {}
        for line in lines:
            key, sep, value = line.partition("=")
            if sep and not line.lstrip().startswith("#"):
                values[key.strip()] = value
        missing = [k for k in REQUIRED_KEYS if not values.get(k)]
        if missing:
            raise BackupError("backup.env thiếu " + ", ".join(missing))
        self.secrets = {k: values[k] for k in REQUIRED_KEYS}  # the repository locator names the bucket: logs never hold it
        return {k: values[k] for k in REQUIRED_KEYS}

    def write_log(self, text: str) -> None:
        self.logs.mkdir(parents=True, exist_ok=True)
        if self.log.exists() and self.log.stat().st_size > LOG_LIMIT:
            self.log.replace(self.log.with_name("backup.log.1"))
        stamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
        with open(self.log, "a", encoding="utf-8") as f:
            f.write(f"[{stamp}] {self.scrub(text).rstrip()}\n")

    def restic_run(self, env: dict[str, str], *args: str) -> subprocess.CompletedProcess:
        """Runs restic with the secrets in its environment, logs its output blanked out, never raises on exit code."""
        try:
            clean = {k: v for k, v in os.environ.items() if k not in RESTIC_OVERRIDES}
            done = subprocess.run([self.restic, *args], env={**clean, **env}, stdin=subprocess.DEVNULL,
                                  capture_output=True, text=True, encoding="utf-8", errors="replace")
        except OSError:
            raise BackupError("Không chạy được restic") from None
        shown = [line for line in done.stdout.splitlines() if '"message_type":"status"' not in line]
        self.write_log(f"restic {args[0]} -> {done.returncode}\n" + "\n".join(shown + done.stderr.splitlines()))
        return done

    def restic_ok(self, env, step: str, *args: str) -> subprocess.CompletedProcess:
        done = self.restic_run(env, *args)
        if done.returncode != 0:
            raise BackupError(f"{step} thất bại (mã {done.returncode}), xem backup.log")
        return done


def integrity_ok(path: Path) -> bool:
    conn = sqlite3.connect(path)
    try:
        return conn.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
    finally:
        conn.close()


def photo_paths(db: Path) -> list[str]:
    conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    try:
        return [r[0] for r in conn.execute("SELECT path FROM photos")]
    finally:
        conn.close()


def snapshot_db(setup: Setup) -> Path:
    setup.snapshot_dir.mkdir(parents=True, exist_ok=True)
    target = setup.snapshot_dir / "hasc.db"
    for stale in (target, target.with_name("hasc.db-wal"), target.with_name("hasc.db-shm")):
        stale.unlink(missing_ok=True)
    source = sqlite3.connect(f"file:{setup.db}?mode=ro", uri=True, timeout=30)
    try:
        copy = sqlite3.connect(target)
        try:
            source.backup(copy)
        finally:
            copy.close()
    finally:
        source.close()
    if not integrity_ok(target):
        raise BackupError("Bản sao cơ sở dữ liệu không qua kiểm tra toàn vẹn")
    return target


def _read_status(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def write_status(setup: Setup, now: datetime, result: dict, error: str | None) -> None:
    """ok_at (last good backup) is kept from the run before, so the page can name it after a failure."""
    previous = _read_status(setup.status)
    ok = error is None
    status = {
        "at": now.isoformat(timespec="seconds"), "ok": ok,
        "snapshot_id": result.get("snapshot_id"), "files": result.get("files"),
        "added_bytes": result.get("added_bytes"), "repo_bytes": result.get("repo_bytes", previous.get("repo_bytes")),
        "error": error, "ok_at": now.isoformat(timespec="seconds") if ok else previous.get("ok_at"),
    }
    setup.logs.mkdir(parents=True, exist_ok=True)
    temp = setup.status.with_name(setup.status.name + ".new")
    temp.write_text(json.dumps(status, ensure_ascii=False), encoding="utf-8")
    temp.replace(setup.status)


def _summary(stdout: str) -> dict:
    for line in reversed(stdout.splitlines()):
        try:
            data = json.loads(line)
        except ValueError:
            continue
        if isinstance(data, dict) and data.get("message_type") == "summary":
            return data
    raise BackupError("restic không báo kết quả sao lưu")


def run_backup(setup: Setup, prune: bool = False, now: datetime | None = None) -> dict:
    now = now or datetime.now(timezone.utc)
    result: dict = {}
    error = None
    try:
        env = setup.load_env()
        snap = snapshot_db(setup)
        setup.restic_ok(env, "Mở khoá kho lưu", "unlock")
        if not setup.photos.is_dir():
            raise BackupError("Không thấy thư mục ảnh")
        # Every photo the database lists must be on disk. The backup still goes ahead (the rest is worth
        # keeping), but the run ends as a failure naming the count, so the office sees it.
        absent = sum(not (Path(p) if Path(p).is_absolute() else setup.photos / p).is_file() for p in photo_paths(snap))
        # unlock only removes stale locks. After a reboot a dead run's lock can survive the first try if its
        # process id was reused; it goes once it is over 30 minutes old, so a later night's run clears it.
        done = setup.restic_ok(env, "Sao lưu", "backup", "--json", "--tag", "hasc", str(snap), str(setup.photos))
        summary = _summary(done.stdout)
        result = {"snapshot_id": summary.get("snapshot_id"), "files": summary.get("total_files_processed"),
                  "added_bytes": summary.get("data_added")}
        if absent:  # no retention after an incomplete backup: the older complete snapshots must survive
            raise BackupError(f"Đã sao lưu, nhưng {absent} ảnh trong cơ sở dữ liệu không còn tệp trên đĩa")
        forget = ["forget", *KEEP] + (["--prune"] if prune or now.astimezone().weekday() == SUNDAY else [])
        setup.restic_ok(env, "Dọn bản cũ", *forget)
        stats = setup.restic_ok(env, "Đọc kích thước kho", "stats", "--mode", "raw-data", "--json")
        try:
            result["repo_bytes"] = json.loads(stats.stdout)["total_size"]
        except (ValueError, KeyError, TypeError):
            raise BackupError("restic không báo kích thước kho") from None
    except BackupError as e:
        error = str(e)
    except Exception as e:  # sqlite or file errors: name the kind, never the text, which may hold a path or value
        error = f"Lỗi khi sao lưu ({type(e).__name__})"
    write_status(setup, now, result, error)
    setup.write_log("OK" if error is None else f"FAILED: {error}")
    if error:
        raise BackupError(error)
    return result


def init_repository(setup: Setup) -> str:
    """Makes the repository only if it does not exist: any other failure (password, network) stops here."""
    env = setup.load_env()
    probe = setup.restic_run(env, "cat", "config")
    if probe.returncode == 0:
        return "Kho lưu đã có, giữ nguyên"
    if probe.returncode != RESTIC_NO_REPOSITORY:
        raise BackupError(f"Không mở được kho lưu (mã {probe.returncode}), xem backup.log")
    setup.restic_ok(env, "Tạo kho lưu", "init")
    return "Đã tạo kho lưu mới"


def _restored(target: Path, source: Path) -> Path:
    """Where restic puts `source` under `target`: the drive letter becomes a folder (C:\\x -> target\\C\\x)."""
    drive = source.drive.rstrip(":").lstrip("\\/")
    return target.joinpath(drive, *source.parts[1:]) if drive else target.joinpath(*source.parts[1:])


def _count_files(folder: Path) -> int:
    return sum(1 for p in folder.rglob("*") if p.is_file()) if folder.is_dir() else 0


def _scalar(path: Path, sql: str) -> int:
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        return conn.execute(sql).fetchone()[0]
    finally:
        conn.close()


def _live_sheets(setup: Setup, workdir: Path) -> int:
    """Counts sheets from a copy in `workdir` (inside the restore target): opening a WAL database, even
    read-only, can leave -wal and -shm files in data. A checkpoint between the two copies would tear them,
    so the -wal goes first, then the main file, and a main file that changed meanwhile is copied again."""
    copy = workdir / "hasc.db"
    for _ in range(3):
        for suffix in ("-wal", "-shm", ""):  # nothing from the last attempt: a WAL that is gone must not linger
            Path(f"{copy}{suffix}").unlink(missing_ok=True)
        before = os.stat(setup.db)
        for suffix in ("-wal", ""):
            if os.path.exists(f"{setup.db}{suffix}"):
                shutil.copyfile(f"{setup.db}{suffix}", f"{copy}{suffix}")
        after = os.stat(setup.db)
        if (before.st_size, before.st_mtime_ns) == (after.st_size, after.st_mtime_ns):
            return _scalar(copy, "SELECT COUNT(*) FROM sheets")
    raise BackupError("Cơ sở dữ liệu đang thay đổi, thử lại sau")


def _missing_photos(db: Path, target: Path, setup: Setup) -> int:
    paths = photo_paths(db)
    return sum(not _restored(target, Path(p) if Path(p).is_absolute() else setup.photos / p).is_file() for p in paths)


def restore_test(setup: Setup, target) -> tuple[bool, str]:
    target = Path(target).resolve()
    if target == setup.data or setup.data in target.parents:
        raise BackupError("Thư mục khôi phục không được nằm trong thư mục data")
    if target.exists() and (not target.is_dir() or any(target.iterdir())):
        raise BackupError("Thư mục khôi phục phải trống")
    env = setup.load_env()
    target.mkdir(parents=True, exist_ok=True)
    setup.restic_ok(env, "Khôi phục", "restore", "latest", "--tag", "hasc", "--target", str(target))
    db = _restored(target, setup.snapshot_dir / "hasc.db")
    photos = _restored(target, setup.photos)
    if not db.is_file():
        return False, "FAIL: bản khôi phục không có hasc.db"
    work = Path(tempfile.mkdtemp(prefix="live-", dir=target))  # not %TEMP%: that is outside the encrypted tree
    try:
        sheets, live_sheets = _scalar(db, "SELECT COUNT(*) FROM sheets"), _live_sheets(setup, work)
    finally:
        shutil.rmtree(work, ignore_errors=True)
    rows = _scalar(db, "SELECT COUNT(*) FROM photos")
    files, live_files = _count_files(photos), _count_files(setup.photos)
    missing = _missing_photos(db, target, setup)
    # The live data moves on after the snapshot, so the restore may hold less than live but never more,
    # and it must hold the file of every photo its own database lists.
    checks = {"integrity_check": integrity_ok(db), "sheets <= live": sheets <= live_sheets, "no photo file missing": missing == 0,
              "photo files <= live": files <= live_files}
    line = f"sheets {sheets}/{live_sheets}, photo rows {rows}, photo files {files}/{live_files}, {missing} photo file(s) missing"
    failed = [name for name, passed in checks.items() if not passed]
    return (not failed), ("PASS: " + line if not failed else f"FAIL ({', '.join(failed)}): {line}")


def main(argv=None) -> int:
    make_output_safe()
    parser = argparse.ArgumentParser(prog="hasc.backup", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--db", type=Path, default=None, help="database path (default HASC_DB_PATH)")
    parser.add_argument("--env-file", type=Path, default=None, help="settings file to use instead of config\\backup.env (setup probes new keys with it)")
    parser.add_argument("--restic", default=None, help="restic executable (default bin\\restic.exe, else restic on PATH)")
    sub = parser.add_subparsers(dest="command", required=True)
    run = sub.add_parser("run", help="back up now")
    run.add_argument("--prune", action="store_true", help="also prune (always on Sundays)")
    sub.add_parser("init", help="create the repository if it does not exist")
    test = sub.add_parser("restore-test", help="restore the latest snapshot into an empty folder and check it")
    test.add_argument("target", type=Path)
    args = parser.parse_args(argv)
    setup = Setup(args.db or get_default_db_path(), args.restic)
    if args.env_file:
        setup.env_file = args.env_file
    try:
        if args.command == "run":
            result = run_backup(setup, prune=args.prune)
            print(f"OK snapshot {result.get('snapshot_id')}, {result.get('files')} files, {result.get('added_bytes')} bytes added")
        elif args.command == "init":
            print(init_repository(setup))
        else:
            passed, line = restore_test(setup, args.target)
            print(line)
            return 0 if passed else 1
    except BackupError as e:
        print(f"FAILED: {setup.scrub(str(e))}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
