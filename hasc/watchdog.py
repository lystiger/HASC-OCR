"""Health watchdog (traces-watchdog-spec R6-R11): python -m hasc.watchdog [--db PATH] run

The Windows task "HASC watchdog" runs it every 15 minutes as hasc. One run: check, store each check's state and queue
messages in one transaction, send them to ZALO_ALERT_CHAT_ID, once a day blank old raw replies, record the run. It
reports only, never repairs. Folders come from the database path as for the backup: <root>\\data\\hasc.db,
<root>\\config\\*.env, <root>\\logs. All times are Vietnam time. Message texts hold system state only: no customer,
sender or sheet value, and no exception message.
"""
import argparse
from dataclasses import dataclass
from datetime import datetime, time as clock_time, timedelta, timezone
import json
import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path
import shutil
import socket
import ssl
import subprocess
import sys
import time
import urllib.error
import urllib.request

from hasc import notify, traces
from hasc.budget import budget_status
from hasc.console import make_output_safe
from hasc.db import get_connection, get_default_db_path
from hasc.envfile import read_env
from hasc.intake import VN
from hasc.worker.gate import DAILY_CAP
from hasc.zalo.receiver import call

log = logging.getLogger("hasc.watchdog")

SERVICES = ("hasc-web", "hasc-worker", "hasc-redirect", "hasc-zalo")
WEBSITE_URL = "https://localhost/login"
WEBSITE_TIMEOUT = 10
MIN_FREE_BYTES = 5 * 1024 ** 3
GATE_MARGIN = timedelta(minutes=15)
BOT_SILENT = timedelta(minutes=10)
BACKUP_OLD = timedelta(hours=26)
QUEUED_OLD = timedelta(minutes=15)
RUNNING_OLD = timedelta(minutes=30)
FAILED_READS = 3
REMIND = timedelta(hours=6)
QUIET_FROM, QUIET_UNTIL = clock_time(22, 0), clock_time(6, 0)
MORNING_FROM, MORNING_UNTIL = clock_time(7, 30), clock_time(12, 0)

OK = ("ok", "")


def broken(reason: str):
    return ("broken", reason)


@dataclass(frozen=True)
class Setup:
    db: Path
    zalo_env: Path
    worker_env: Path
    backup_env: Path
    backup_status: Path
    log: Path

    @classmethod
    def of(cls, db_path):
        db = Path(db_path).resolve()
        config, logs = db.parent.parent / "config", db.parent.parent / "logs"

        def path(variable, default):
            return Path(os.environ.get(variable) or default)

        return cls(db, path("HASC_ZALO_ENV", config / "zalo.env"), path("HASC_WORKER_ENV", config / "worker.env"),
                   path("HASC_BACKUP_ENV", config / "backup.env"),
                   path("HASC_BACKUP_STATUS", logs / "backup-status.json"), logs / "watchdog.log")


class ServiceQueryError(OSError):
    pass


def service_running(name: str) -> bool:
    done = subprocess.run(["sc.exe", "query", name], capture_output=True, text=True, errors="replace", timeout=10)
    if done.returncode == 1060:  # no such service
        return False
    if done.returncode != 0:
        raise ServiceQueryError(f"sc query {name}: {done.returncode}")
    # "STATE              : 4  RUNNING"; 4 is SERVICE_RUNNING
    return any(line.split(":", 1)[0].strip() == "STATE" and line.split(":", 1)[1].split()[0] == "4"
               for line in done.stdout.splitlines() if ":" in line)


def website_status(url: str = WEBSITE_URL, timeout: float = WEBSITE_TIMEOUT) -> int:
    """The HTTP status of the login page. The default context trusts the Windows store, where the installer
    put HASC's own authority. No proxy: the website is this PC."""
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}),
                                         urllib.request.HTTPSHandler(context=ssl.create_default_context()))
    try:
        with opener.open(url, timeout=timeout) as response:
            return response.status
    except urllib.error.HTTPError as error:
        return error.code


def disk_free(path: Path) -> int:
    return shutil.disk_usage(path).free


@dataclass(frozen=True)
class Probes:
    service_running: object = service_running
    website_status: object = website_status
    disk_free: object = disk_free


def _time(value) -> datetime | None:
    try:
        moment = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)


# Each check returns OK, broken(reason), or None when it does not apply to this PC.

def check_services(conn, setup, now, probes):
    names = [s for s in SERVICES if s != "hasc-zalo" or setup.zalo_env.exists()]  # installed only with the bot
    down = [s for s in names if not probes.service_running(s)]
    return broken("không chạy: " + ", ".join(down)) if down else OK


def check_website(conn, setup, now, probes):
    try:
        status = probes.website_status()
    except OSError as error:  # URLError, timeouts and TLS errors are all OSError
        cause = getattr(error, "reason", error)
        if isinstance(cause, TimeoutError | socket.timeout):
            return broken(f"không trả lời trong {WEBSITE_TIMEOUT} giây")
        if isinstance(cause, ssl.SSLError):
            return broken("chứng chỉ HTTPS không được tin cậy")
        return broken("không kết nối được")
    return OK if status == 200 else broken(f"trả về HTTP {status}")


def check_disk(conn, setup, now, probes):
    free = probes.disk_free(setup.db.parent)
    return broken(f"ổ đĩa chỉ còn {free / 1024 ** 3:.1f} GB trống") if free < MIN_FREE_BYTES else OK


def check_gate(conn, setup, now, probes):
    values = read_env(setup.worker_env) if setup.worker_env.exists() else {}
    minutes = int(values.get("HASC_GATE_MINUTES") or 0)
    if minutes <= 0:
        return None
    limit = timedelta(minutes=2 * minutes) + GATE_MARGIN
    rows = conn.execute("SELECT received_at FROM zalo_inbox WHERE status = 'delivered'").fetchall()
    if not any(now - _time(r["received_at"]) > limit for r in rows):
        return OK
    midnight = datetime.combine(now.astimezone(VN).date(), clock_time(0), VN)
    used = conn.execute("SELECT COUNT(*) FROM gate_calls WHERE at >= ? AND at < ?",
                        (midnight.astimezone(timezone.utc).isoformat(),
                         (midnight + timedelta(days=1)).astimezone(timezone.utc).isoformat())).fetchone()[0]
    return broken("ảnh chờ quá lâu" + (", đã hết lượt gate hôm nay" if used >= DAILY_CAP else ""))


def check_bot(conn, setup, now, probes):
    if not setup.zalo_env.exists():
        return None
    row = conn.execute("SELECT last_ok_at FROM zalo_receiver WHERE id = 1").fetchone()
    last = _time(row["last_ok_at"]) if row and row["last_ok_at"] else None
    return OK if last and now - last <= BOT_SILENT else broken("hơn 10 phút chưa hỏi được tin từ Zalo")


def check_backup(conn, setup, now, probes):
    if not setup.backup_env.exists():
        return None
    try:
        data = json.loads(setup.backup_status.read_text(encoding="utf-8-sig"))
        value = data.get("ok_at")
    except (OSError, ValueError, AttributeError):
        return broken("không đọc được trạng thái sao lưu")
    ok_at = _time(value) if value else None
    if ok_at is None:
        return broken("chưa có bản sao lưu thành công")
    if ok_at > now:
        return broken("giờ của bản sao lưu cuối nằm trong tương lai")
    return broken("bản sao lưu thành công cuối đã quá 26 giờ") if now - ok_at > BACKUP_OLD else OK


def check_budget(conn, setup, now, probes):
    status = budget_status(conn, now.astimezone(VN).date())
    if not status["budget_vnd"]:
        return None
    if not status["level"]:
        return OK
    return broken(f"chi phí AI ghi nhận tháng này đã tới {status['share']:.0%} ngân sách")


def check_reads(conn, setup, now, probes):
    reasons = []
    for status, column, limit, text in (("queued", "queued_at", QUEUED_OLD, "chờ đọc quá 15 phút"),
                                        ("running", "started_at", RUNNING_OLD, "đang đọc quá 30 phút")):
        rows = conn.execute(f"SELECT {column} AS at FROM read_jobs WHERE status = ?", (status,)).fetchall()
        late = sum(1 for r in rows if r["at"] and now - _time(r["at"]) > limit)
        if late:
            reasons.append(f"{late} lượt {text}")
    failed = conn.execute("""
        SELECT COUNT(*) FROM read_jobs WHERE status = 'failed' AND date(substr(finished_at, 1, 19), '+7 hours') = ?
    """, (now.astimezone(VN).date().isoformat(),)).fetchone()[0]
    if failed >= FAILED_READS:
        reasons.append(f"{failed} lượt đọc lỗi hôm nay")
    return broken("; ".join(reasons)) if reasons else OK


CHECKS = {"services": check_services, "website": check_website, "disk": check_disk, "gate": check_gate,
          "bot": check_bot, "backup": check_backup, "budget": check_budget, "reads": check_reads}


def run_checks(conn, setup, now, probes, checks=CHECKS) -> dict:
    results = {}
    for name, check in checks.items():
        try:
            results[name] = check(conn, setup, now, probes)
        except Exception as error:
            log.warning("check %s failed: %s: %s", name, type(error).__name__, error)
            results[name] = broken(f"kiểm tra lỗi: {type(error).__name__}")
    return results


def _quiet(moment: datetime) -> bool:
    local = moment.astimezone(VN).time()
    return local >= QUIET_FROM or local < QUIET_UNTIL


def _broken_text(name, reason):
    return f"❌ HASC: {name} — {reason}"


def store_results(conn, results, now, chat_id) -> None:
    """Each check's state and the messages its change calls for. The caller commits both together."""
    def send(key, text):
        if chat_id:
            notify.queue(conn, chat_id, key, text, now)

    stamp = now.astimezone(timezone.utc).isoformat()
    for name, result in results.items():
        if result is None:
            conn.execute("DELETE FROM health_checks WHERE name = ?", (name,))
            continue
        state, reason = result
        row = conn.execute("SELECT * FROM health_checks WHERE name = ?", (name,)).fetchone()
        changed = row is None or row["state"] != state
        since = stamp if changed else row["since"]
        last_alert = None if row is None or changed else row["last_alert_at"]
        if state == "broken" and changed:
            send(f"{name}:broken:{stamp}", _broken_text(name, reason))
            last_alert = stamp
        elif state == "broken":
            slot = datetime.fromisoformat(last_alert) + REMIND
            if now >= slot:
                while slot + REMIND <= now:  # a PC that was off sends one reminder, not a backlog
                    slot += REMIND
                if not (_quiet(slot) or _quiet(now)):
                    send(f"{name}:remind:{slot.isoformat()}", _broken_text(name, reason))
                last_alert = slot.isoformat()
        elif row is not None and changed:
            send(f"{name}:ok:{stamp}", f"✅ HASC: {name} đã ổn lại")
        conn.execute("""
            INSERT INTO health_checks (name, state, since, reason, last_alert_at) VALUES (?, ?, ?, ?, ?)
            ON CONFLICT (name) DO UPDATE SET state = excluded.state, since = excluded.since,
                reason = excluded.reason, last_alert_at = excluded.last_alert_at
        """, (name, state, since, reason, last_alert))


def queue_morning(conn, results, now, chat_id) -> None:
    """One message a Vietnam day, from the first run in [07:30, 12:00); unsent at 12:00 it expires."""
    local = now.astimezone(VN)
    if not chat_id or not MORNING_FROM <= local.time() < MORNING_UNTIL:
        return
    day = local.strftime("%d/%m")
    down = [_broken_text(name, r[1]) for name, r in results.items() if r and r[0] == "broken"]
    text = "\n".join([f"HASC {day}, đang lỗi:", *down]) if down else f"HASC ổn ✓ {day}"
    notify.queue(conn, chat_id, f"morning:{local.date().isoformat()}", text, now,
                 expires_at=datetime.combine(local.date(), MORNING_UNTIL, VN))


def alert_settings(setup) -> tuple[str | None, str | None]:
    """(bot token, alert chat id) from zalo.env; either missing means nothing is sent."""
    try:
        values = read_env(setup.zalo_env) if setup.zalo_env.exists() else {}
    except (OSError, ValueError) as error:
        log.warning("zalo.env not read: %s", type(error).__name__)
        values = {}
    return values.get("ZALO_BOT_TOKEN") or None, values.get("ZALO_ALERT_CHAT_ID") or None


def run(conn, setup, probes=Probes(), clock=lambda: datetime.now(timezone.utc), call=call,
        monotonic=time.monotonic) -> dict:
    now = clock()
    token, chat_id = alert_settings(setup)
    if not token:
        chat_id = None
    results = run_checks(conn, setup, now, probes)
    with conn:  # committed before any sending starts
        store_results(conn, results, now, chat_id)
        queue_morning(conn, results, now, chat_id)
    if chat_id:
        try:
            notify.send_due(conn, token, call=call, clock=clock, monotonic=monotonic)
        except Exception as error:  # the run is still recorded; the next one sends the rest
            log.warning("sending stopped: %s", type(error).__name__)
    today = now.astimezone(VN).date().isoformat()
    retention_day = None
    try:
        if not conn.execute("SELECT 1 FROM watchdog_runs WHERE retention_day = ?", (today,)).fetchone():
            if traces.blank_old_replies(conn, now):
                retention_day = today
    except Exception as error:
        log.warning("retention stopped: %s: %s", type(error).__name__, error)
    with conn:
        conn.execute("INSERT INTO watchdog_runs (at, finished_at, retention_day) VALUES (?, ?, ?)",
                     (now.astimezone(timezone.utc).isoformat(), clock().astimezone(timezone.utc).isoformat(),
                      retention_day))
    log.info("run: %s", " ".join(f"{name}={r[0]}" for name, r in results.items() if r))
    return results


def _log_to(path: Path) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        handler = RotatingFileHandler(path, maxBytes=1024 * 1024, backupCount=1, encoding="utf-8")
    except OSError:
        handler = logging.StreamHandler()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s", handlers=[handler])


def main(argv=None) -> int:
    make_output_safe()
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--db", type=Path, default=None, help="database path (default: HASC_DB_PATH)")
    parser.add_argument("command", choices=("run",))
    args = parser.parse_args(argv)
    setup = Setup.of(args.db or get_default_db_path())
    _log_to(setup.log)
    try:
        conn = get_connection(setup.db)
        try:
            results = run(conn, setup)
        finally:
            conn.close()
    except Exception:
        log.exception("watchdog run failed")
        return 1
    for name, result in results.items():
        if result:
            print(f"{name}: {result[0]} {result[1]}".rstrip())
    return 0


if __name__ == "__main__":
    sys.exit(main())
