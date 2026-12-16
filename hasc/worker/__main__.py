"""Reading worker. Run: python -m hasc.worker [--once]

Reads HASC_DB_PATH for the database and HASC_WORKER_ENV for the reader's settings file. Without
--once it keeps polling for queued jobs. With --once it works the queue until it is empty and exits.
With HASC_GATE_MINUTES set, it also gates delivered Zalo photos before reading (zalo-intake spec R1).
Each loop runs the gate when due, the plan folder scan when due, imports at most one KHSX plan, then drains the reads
(khsx-import spec R4). A weight check follows each read. The first start of v2.1.3 queues every sheet with a no-plan row
once, and the first start of v2.1.4 every sheet with an ok, lệch, unclear-plan or no-plan row. A sweep rechecks the last 45 days
at start and then every 10 minutes (weight-check spec K14). Without --once, a loop that did nothing sleeps POLL_SECONDS.
"""
import argparse
from datetime import date, datetime, time as clock, timedelta, timezone
import tempfile
import time
from pathlib import Path

from hasc import plan_store, weight_runner
from hasc.console import make_output_safe
from hasc.db import get_connection, get_default_photos_dir
from hasc.intake import VN
from hasc.worker.config import cloud_reader_from_env, worker_settings
from hasc.worker.gate import run_gate_batch
from hasc.worker.jobs import recover_running_jobs, run_pending

POLL_SECONDS = 5
MORNING_BATCH = clock(8, 30)  # photos sent at the 07:00 shift change are gated before the 9:00 summary


def gate_due(last_batch: datetime | None, last_morning: date | None, now: datetime, minutes: int) -> bool:
    """A batch at start, every `minutes`, and once at the first loop at or after 08:30 Vietnam time each day."""
    if minutes <= 0:
        return False
    if last_batch is None or now - last_batch >= timedelta(minutes=minutes):
        return True
    local = now.astimezone(VN)
    return local.time() >= MORNING_BATCH and last_morning != local.date()


class Loop:
    """One worker loop. `step` does a pass and says whether it did any work."""

    def __init__(self, conn, reader, scratch, photos_dir, settings, clock):
        self.conn, self.reader, self.scratch = conn, reader, Path(scratch)
        self.photos_dir, self.settings, self.clock = photos_dir, settings, clock
        self.last_batch = self.last_morning = self.last_scan = None
        self.folder = plan_store.FolderScan()
        self.folder_noted = False
        self.reset_due = False
        self.last_sweep = None
        self.requeue_steps = [("no plan", weight_runner.requeue_no_plan), ("kg per metre", weight_runner.requeue_kg_per_m)]
        self.weight = weight_runner.Counts()

    def step(self):
        now = self.clock()
        self._gate(now)
        self._plan_folder(now)
        imported = self._plan_import()
        self._weight_requeue(now)
        self._weight_drain(now)
        reads = run_pending(self.conn, self.reader, self.scratch, photos_dir=self.photos_dir,
                            plan_dir=self.settings.plan_dir, clock=self.clock, weight=self.weight)
        self._weight_sweep(now)
        return bool(imported or reads)

    def _weight_requeue(self, now):
        """Each once-only requeue step runs on its own: a failure leaves that step for the next pass and never skips
        the other."""
        for step in tuple(self.requeue_steps):
            label, requeue = step
            try:
                queued = requeue(self.conn, now)
            except Exception as error:  # reading must go on; the next pass retries
                self.weight.failed += 1
                print(f"Weight requeue ({label}) failed: {type(error).__name__}", flush=True)
                continue
            self.requeue_steps.remove(step)
            if queued is not None:
                print(f"Weight recheck ({label}): {queued} sheets queued once", flush=True)

    def _weight_drain(self, now):
        try:
            counts = weight_runner.drain(self.conn, now)
        except Exception as error:  # reading must go on; the queue rows stay and the next pass retries them
            self.weight.failed += 1
            print(f"Weight recheck failed: {type(error).__name__}", flush=True)
            return
        self.weight.add(counts)
        if counts.written or counts.failed:
            print(f"Weight recheck: {counts.written} written, {counts.failed} failed", flush=True)

    def _weight_sweep(self, now):
        if self.last_sweep is not None and now - self.last_sweep < weight_runner.SWEEP_EVERY:
            return
        self.last_sweep = now
        try:
            counts = weight_runner.sweep(self.conn, now)
        except Exception as error:  # reading must go on; the next sweep retries
            self.weight.failed += 1
            print(f"Weight sweep failed: {type(error).__name__}", flush=True)
            return
        self.weight.add(counts)
        if counts.written or counts.failed:
            print(f"Weight sweep: {counts.written} written, {counts.failed} failed", flush=True)

    def _gate(self, now):
        if not gate_due(self.last_batch, self.last_morning, now, self.settings.gate_minutes):
            return
        self.last_batch = now
        if now.astimezone(VN).time() >= MORNING_BATCH:
            self.last_morning = now.astimezone(VN).date()
        try:
            counts = run_gate_batch(self.conn, self.reader.cloud, self.photos_dir, now, clock=self.clock)
            print(f"Gate: {counts}", flush=True)
        except Exception as error:  # reading must go on; the next batch retries the photos
            print(f"Gate batch failed: {type(error).__name__}: {error}", flush=True)

    def _plan_import(self):
        if self.reset_due:  # nothing is in flight here, so every importing file is left over from a failed reset
            self._reset_importing()
        try:
            return plan_store.import_next(self.conn)
        except Exception as error:  # reading must go on; the file goes back to received and the next loop retries it
            # the type and the file id only: the message can hold a path with a customer's name
            print(f"Plan import failed: {type(error).__name__}{self._importing_note()}", flush=True)
            self._reset_importing()
            return False

    def _importing_note(self):
        try:
            ids = plan_store.importing_ids(self.conn)
        except Exception:
            return ""
        return f" (plan file {', '.join(map(str, ids))})" if ids else ""

    def _reset_importing(self):
        """A file left importing goes back to received. When that write fails too, the next step tries again."""
        try:
            plan_store.reset_importing(self.conn)
            self.reset_due = False
        except Exception:
            self.reset_due = True

    def _plan_folder(self, now):
        if self.last_scan is not None and now - self.last_scan < plan_store.SCAN_EVERY:
            return
        self.last_scan = now
        try:
            stored = self.folder.run(self.conn, self.settings.plan_dir, now)
        except Exception as error:  # a bad folder must not stop reading
            print(f"Plan folder scan failed: {type(error).__name__}", flush=True)  # no message: it can hold a path
            return
        if stored is None and not self.folder_noted:
            self.folder_noted = True
            print("Plan folder not set or not found (HASC_PLAN_DIR): back-fill skipped", flush=True)
        elif stored:
            print(f"Plan folder: {stored} new file(s) stored", flush=True)


def main(argv=None, reader_factory=None, photos_dir=None, clock=None, sleep=time.sleep):
    make_output_safe()
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--once", action="store_true", help="work the queue until it is empty, then exit")
    parser.add_argument("--photos-dir", type=Path, default=None, help="directory where photos are stored")
    args = parser.parse_args(argv)
    settings = worker_settings()
    conn = get_connection()
    resolved_photos_dir = photos_dir or args.photos_dir or get_default_photos_dir()
    try:
        reader = (reader_factory or cloud_reader_from_env)()
        recover_running_jobs(conn)
        plan_store.reset_importing(conn)
        with tempfile.TemporaryDirectory() as scratch:
            loop = Loop(conn, reader, scratch, resolved_photos_dir, settings,
                        clock or (lambda: datetime.now(timezone.utc)))
            while True:
                done = loop.step()
                if not done:
                    if args.once:
                        return
                    sleep(POLL_SECONDS)
    finally:
        conn.close()


if __name__ == "__main__":
    main()
