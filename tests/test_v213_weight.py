"""v2.1.3 R1 (row machines, Máy Chia) and R2 (a plan applies to rows that have none yet). Made-up data only."""
import unittest
from datetime import date, datetime, timedelta, timezone

from hasc import plan_targets, weight_runner
from hasc.excel import build_daily_report
from hasc.excel.book import build_book
from hasc.excel.daily_report import OVER_LIMIT_NOTE, _over_limit_rows
from hasc.web.office import get_office_sheets
from hasc.web.weight_view import row_views
from tests.test_row_machines import PLANS, START, product
from tests.weight_kit import NOW, PLAN_TIME, SENT, WeightDb, plan_came_later

from hasc.plans import assign_row_machines

DAY = timedelta(days=1)


def written(rows):
    return [(r["cells"]["machine"]["value"], bool(r["cells"]["machine"].get("inherited")),
             bool(r["cells"]["machine"].get("doubt"))) for r in rows]


class RowMachines(unittest.TestCase):
    def test_a1_a_written_other_machine_replaces_the_carry_and_is_carried_with_doubt(self):
        rows = [product(machine="T6"), product(), product(machine="Máy Chia"), product(), product()]
        assign_row_machines(rows, PLANS, START)
        self.assertEqual(written(rows), [("T6", False, False), ("T6", True, False), ("Máy Chia", False, False),
                                         ("Máy Chia", True, True), ("Máy Chia", True, True)])

    def test_a1_recognised_machines_carry_as_before(self):
        rows = [product(machine="T6"), product(), product(machine="T1"), product()]
        assign_row_machines(rows, PLANS, START)
        self.assertEqual(written(rows), [("T6", False, False), ("T6", True, False), ("T1", False, False),
                                         ("T1", True, False)])

    def test_a1_a_recognised_machine_after_maychia_carries_clean(self):
        rows = [product(machine="  Máy Chia "), product(), product(machine="t 6"), product()]
        assign_row_machines(rows, PLANS, START)
        self.assertEqual(written(rows)[1:], [("  Máy Chia ".strip(), True, True), ("t 6", False, False),
                                             ("T6", True, False)])


class MachineNotChecked(WeightDb):
    def test_a2_a_maychia_row_is_not_checked_and_shows_a_dash_with_a_line(self):
        _, (line,) = self.plan({"kl": 49.7})
        sheet, (chia, normal) = self.sheet({"machine": "Máy Chia", "net_kg": "80"}, {"machine": "T6", "net_kg": "80"})
        self.check(sheet)
        check = self.current(chia)
        self.assertEqual((check["status"], check["reason"], check["target_kg"], check["plan_file_id"],
                          check["plan_line_ids"], check["shadow_target"]),
                         ("no_rule", "machine_not_checked", None, None, None, None))
        self.assertEqual(self.current(normal)["status"], "over_limit")
        view = row_views(self.conn, sheet)[chia]
        self.assertEqual((view["label"], view["tone"], view["lines"]), ("—", "neutral", ["Máy Chia: không kiểm cân"]))
        self.assertEqual(_over_limit_rows(self.conn, sheet), {normal})

    def test_a2_the_machine_is_folded_for_case_accents_spaces_and_d_stroke(self):
        self.plan({"kl": 49.7})
        sheet, rows = self.sheet(*({"machine": m} for m in ("MAY CHIA", "may  chia", "Máy-Chia".replace("-", " "))))
        self.check(sheet)
        self.assertEqual([self.current(r)["reason"] for r in rows], ["machine_not_checked"] * 3)

    def test_a2_a_website_sheet_with_maychia_in_its_row_cell_is_not_checked_either(self):
        self.plan({"kl": 49.7})
        sheet, (row,) = self.sheet({"machine": "Máy Chia"}, photo="web")
        self.check(sheet)
        self.assertEqual(self.current(row)["reason"], "machine_not_checked")

    def test_a2_a_maychia_row_with_missing_inputs_is_still_not_a_check_problem(self):
        sheet, (row,) = self.sheet({"machine": "Máy Chia", "net_kg": None})
        self.check(sheet)
        self.assertEqual(self.current(row)["reason"], "machine_not_checked")


def lines_for(conn, at):
    return plan_targets.candidate_lines(conn, "ACME", 45, 1200, at, {})


class LaterPlans(WeightDb):
    def test_a3_a_plan_after_the_photo_is_used_when_no_plan_came_before(self):
        file_id, (line,) = self.plan({"kl": 49.7}, plan_time=SENT + 11 * DAY)
        sheet, (row,) = self.sheet({"net_kg": "49.7"})
        self.check(sheet)
        check = self.current(row)
        self.assertEqual((check["status"], check["plan_file_id"]), ("ok", file_id))
        self.assertTrue(plan_came_later(check))
        self.assertIn("KH nhận sau ngày làm", row_views(self.conn, sheet)[row]["lines"])

    def test_a3_the_oldest_later_plan_wins(self):
        newer, _ = self.plan({"kl": 80}, plan_time=SENT + 20 * DAY)
        older, _ = self.plan({"kl": 49.7}, plan_time=SENT + 5 * DAY)
        self.assertEqual({r["file_id"] for r in lines_for(self.conn, SENT)}, {older})

    def test_a3_equal_later_plan_times_take_the_earlier_received_file(self):
        first, _ = self.plan({"kl": 49.7}, plan_time=SENT + DAY)
        self.plan({"kl": 80}, plan_time=SENT + DAY)
        self.assertEqual({r["file_id"] for r in lines_for(self.conn, SENT)}, {first})

    def test_a3_a_plan_before_the_photo_is_unchanged_and_not_marked_later(self):
        before, (line,) = self.plan({"kl": 49.7}, plan_time=SENT - 2 * DAY)
        self.plan({"kl": 80}, plan_time=SENT + 5 * DAY)
        sheet, (row,) = self.sheet({"net_kg": "49.7"})
        self.check(sheet)
        check = self.current(row)
        self.assertEqual((check["plan_file_id"], check["status"], plan_came_later(check)), (before, "ok", False))
        self.assertNotIn("KH nhận sau ngày làm", row_views(self.conn, sheet)[row]["lines"])

    def test_a3_photo_15_12_with_plans_14_12_and_20_12_uses_14_12(self):
        photo = datetime(2026, 12, 15, 3, 0, tzinfo=timezone.utc)
        a, _ = self.plan({"kl": 49.7}, plan_time=datetime(2026, 12, 14, 3, 0, tzinfo=timezone.utc))
        self.plan({"kl": 80}, plan_time=datetime(2026, 12, 20, 3, 0, tzinfo=timezone.utc))
        self.assertEqual({r["file_id"] for r in lines_for(self.conn, photo)}, {a})

    def test_a3_photo_03_12_with_only_plan_14_12_uses_it(self):
        photo = datetime(2026, 12, 3, 3, 0, tzinfo=timezone.utc)
        a, _ = self.plan({"kl": 49.7}, plan_time=datetime(2026, 12, 14, 3, 0, tzinfo=timezone.utc))
        self.assertEqual({r["file_id"] for r in lines_for(self.conn, photo)}, {a})

    def test_a3_the_r9_selector_never_looks_past_the_photo_time(self):
        self.plan({"kl": 49.7}, plan_time=SENT + DAY)
        self.assertTrue(lines_for(self.conn, SENT))
        self.assertEqual(plan_targets.candidate_lines(self.conn, "ACME", 45, 1200, SENT, {}, later=False), [])
        self.assertIsNone(plan_targets.current_plan_line(self.conn, "ACME", 45, 1200, SENT, {}))

    def test_a3_a_withdrawn_later_plan_is_not_used(self):
        self.plan({"kl": 49.7}, plan_time=SENT + DAY, status="withdrawn")
        self.assertEqual(lines_for(self.conn, SENT), [])

    def test_a3_a_row_keeps_its_plan_when_a_second_import_comes_after_its_photo(self):
        a, (line,) = self.plan({"kl": 49.7}, plan_time=SENT - 2 * DAY)
        sheet, (row,) = self.sheet({"net_kg": "49.7"})
        self.check(sheet)
        self.plan({"kl": 80}, plan_time=SENT + 3 * DAY)  # plan B, imported after the row's photo
        weight_runner.sweep(self.conn, NOW + timedelta(minutes=10), aliases={})
        self.check(sheet, now=NOW + timedelta(hours=1))
        self.assertEqual((self.current(row)["plan_file_id"], self.current(row)["status"]), (a, "ok"))
        self.assertEqual(len(self.checks(row)), 1)

    def test_a3_a_row_checked_against_a_later_plan_keeps_it_when_a_newer_plan_comes(self):
        b, _ = self.plan({"kl": 49.7}, plan_time=SENT + 3 * DAY)
        sheet, (row,) = self.sheet({"net_kg": "49.7"})
        self.check(sheet)
        self.plan({"kl": 80}, plan_time=SENT + 9 * DAY)
        self.check(sheet, now=NOW + timedelta(hours=1))
        self.assertEqual((self.current(row)["plan_file_id"], self.current(row)["status"]), (b, "ok"))
        self.assertEqual(len(self.checks(row)), 1)


class KeepsItsPlan(WeightDb):
    """TEST r1 F02: a row already checked against a plan file keeps it while its customer, thickness, width and photo
    are unchanged, whatever workbook is received later (R2.4)."""
    A_TIME = datetime(2026, 12, 14, 3, 0, tzinfo=timezone.utc)

    def checked_roll(self, sent, **row):
        a, _ = self.plan({"kl": 49.7}, plan_time=self.A_TIME, name="A")
        sheet, (roll,) = self.sheet({"net_kg": "49.7", **row}, sent=sent)
        self.check(sheet)
        self.assertEqual((self.current(roll)["plan_file_id"], self.current(roll)["status"]), (a, "ok"))
        return a, sheet, roll

    def test_f02_a_03_12_roll_keeps_the_14_12_plan_when_a_workbook_saved_10_12_is_received_22_12(self):
        a, sheet, roll = self.checked_roll(datetime(2026, 12, 3, 3, 0, tzinfo=timezone.utc))
        self.assertTrue(plan_came_later(self.current(roll)))
        # saved 10/12 (plan_time), received 22/12: candidate_lines alone would now pick it, as the older later file
        b, _ = self.plan({"kl": 100}, plan_time=datetime(2026, 12, 10, 3, 0, tzinfo=timezone.utc), name="B")
        self.assertEqual({r["file_id"] for r in lines_for(self.conn, datetime(2026, 12, 3, 3, 0, tzinfo=timezone.utc))}, {b})
        self.check(sheet, now=NOW + timedelta(days=9))
        check = self.current(roll)
        self.assertEqual((check["plan_file_id"], check["status"], check["target_kg"]), (a, "ok", 49.7))
        self.assertTrue(plan_came_later(check))
        self.assertEqual(len(self.checks(roll)), 1)

    def test_f02_a_15_12_roll_keeps_its_file_when_a_second_workbook_with_the_same_plan_time_is_received_24_12(self):
        a, sheet, roll = self.checked_roll(datetime(2026, 12, 15, 3, 0, tzinfo=timezone.utc))
        self.assertFalse(plan_came_later(self.current(roll)))
        b, _ = self.plan({"kl": 100}, plan_time=self.A_TIME, name="B")  # same saved time, received later: R9 would pick it
        self.assertEqual({r["file_id"] for r in lines_for(self.conn, datetime(2026, 12, 15, 3, 0, tzinfo=timezone.utc))}, {b})
        self.check(sheet, now=NOW + timedelta(days=10))
        check = self.current(roll)
        self.assertEqual((check["plan_file_id"], check["status"], check["target_kg"]), (a, "ok", 49.7))
        self.assertEqual(len(self.checks(roll)), 1)

    def test_f02_an_edit_of_the_kept_line_still_reaches_the_row(self):
        a, sheet, roll = self.checked_roll(datetime(2026, 12, 15, 3, 0, tzinfo=timezone.utc))
        self.plan({"kl": 100}, plan_time=self.A_TIME, name="B")
        self.set_cell(roll, "net_kg", "100")  # the net changed: same file, new judgement
        self.check(sheet, now=NOW + timedelta(hours=1))
        check = self.current(roll)
        self.assertEqual((check["plan_file_id"], check["status"]), (a, "over_limit"))

    def reselected(self, change):
        """Check a roll against A, add a newer-received file B for the same key, apply `change`, recheck: the file used."""
        a, sheet, roll = self.checked_roll(datetime(2026, 12, 15, 3, 0, tzinfo=timezone.utc))
        b, _ = self.plan({"kl": 100}, {"kl": 100, "thickness": 50}, {"kl": 100, "customer": "OTHER"},
                         {"kl": 100, "width": 1300}, plan_time=self.A_TIME, name="B")
        change(sheet, roll, a, b)
        self.check(sheet, now=NOW + timedelta(hours=1))
        return a, b, self.current(roll)

    def test_f02_a_changed_customer_reselects(self):
        self.plan({"customer": "OTHER", "kl": 100}, plan_time=self.A_TIME - DAY)
        a, b, check = self.reselected(lambda sheet, roll, a, b: self.set_cell(roll, "customer", "OTHER"))
        self.assertNotEqual(check["plan_file_id"], a)
        self.assertEqual((check["status"], check["target_kg"]), ("over_limit", 100))

    def test_f02_a_changed_thickness_reselects(self):
        a, b, check = self.reselected(lambda sheet, roll, a, b: self.set_cell(roll, "thickness_mic", "50"))
        self.assertEqual((check["plan_file_id"], check["target_kg"]), (b, 100))

    def test_f02_a_changed_width_reselects(self):
        a, b, check = self.reselected(lambda sheet, roll, a, b: self.set_cell(roll, "width_mm", "1300"))
        self.assertEqual((check["plan_file_id"], check["target_kg"]), (b, 100))

    def test_f02_a_changed_photo_id_reselects(self):
        def other_photo(sheet, roll, a, b):
            from hasc.db import create_photo
            photo = create_photo(self.conn, sheet_id=sheet, path="q.jpg", sha256="other",
                                 uploaded_at=datetime(2026, 12, 16, 3, 0, tzinfo=timezone.utc).isoformat())
            self.conn.execute("UPDATE cells SET source_photo_id = ? WHERE row_id = ?", (photo, roll))
            self.conn.commit()
        a, b, check = self.reselected(other_photo)
        self.assertEqual((check["plan_file_id"], check["status"]), (b, "over_limit"))

    def test_f02_a_changed_photo_time_reselects(self):
        def later_send(sheet, roll, a, b):
            self.conn.execute("UPDATE zalo_inbox SET sent_at = ? WHERE sheet_id = ?",
                              (datetime(2026, 12, 15, 5, 0, tzinfo=timezone.utc).isoformat(), sheet))
            self.conn.commit()
        a, b, check = self.reselected(later_send)
        self.assertEqual((check["plan_file_id"], check["status"]), (b, "over_limit"))

    def test_r2_02_a_capitalisation_only_edit_of_an_unmapped_customer_keeps_the_locked_plan(self):
        a, _ = self.plan({"kl": 49.7, "customer": "Probe Roll Customer"}, plan_time=self.A_TIME, name="A")
        sheet, (roll,) = self.sheet({"net_kg": "49.7", "customer": "Probe Roll Customer"},
                                    sent=datetime(2026, 12, 15, 3, 0, tzinfo=timezone.utc))
        self.check(sheet)
        self.assertEqual((self.current(roll)["plan_file_id"], self.current(roll)["status"]), (a, "ok"))
        self.plan({"kl": 100, "customer": "Probe Roll Customer"}, plan_time=self.A_TIME, name="B")  # newer, same time
        self.set_cell(roll, "customer", "probe roll customer")
        self.check(sheet, now=NOW + timedelta(hours=1))
        self.assertEqual((self.current(roll)["plan_file_id"], self.current(roll)["target_kg"]), (a, 49.7))

    def test_r2_03_an_equivalent_offset_photo_time_keeps_the_locked_plan(self):
        a, sheet, roll = self.checked_roll(datetime(2026, 12, 15, 3, 0, tzinfo=timezone.utc))
        stored = datetime.fromisoformat(self.current(roll)["photo_time"]).astimezone(timezone(timedelta(hours=7)))
        self.conn.execute("UPDATE weight_checks SET photo_time = ? WHERE row_id = ?", (stored.isoformat(), roll))
        self.conn.commit()
        self.plan({"kl": 100}, plan_time=self.A_TIME, name="B")
        self.check(sheet, now=NOW + timedelta(hours=1))
        self.assertEqual((self.current(roll)["plan_file_id"], self.current(roll)["target_kg"]), (a, 49.7))

    def test_r2_03_inputs_that_are_not_an_object_fall_back_without_raising(self):
        a, sheet, roll = self.checked_roll(datetime(2026, 12, 15, 3, 0, tzinfo=timezone.utc))
        for bad in ("[]", "null", "not json"):
            self.conn.execute("UPDATE weight_checks SET inputs = ? WHERE row_id = ?", (bad, roll))
            self.conn.commit()
            self.check(sheet, now=NOW + timedelta(hours=1))
            self.assertEqual(self.current(roll)["status"], "ok", bad)

    def test_f02_a_withdrawn_plan_file_is_not_kept(self):
        def withdraw(sheet, roll, a, b):
            self.conn.execute("UPDATE plan_files SET status = 'withdrawn' WHERE id = ?", (a,))
            self.conn.commit()
        a, b, check = self.reselected(withdraw)
        self.assertEqual((check["plan_file_id"], check["status"]), (b, "over_limit"))

    def test_f02_a_kept_file_that_no_longer_holds_the_key_is_not_kept(self):
        def drop_line(sheet, roll, a, b):
            self.conn.execute("DELETE FROM plan_lines WHERE file_id = ?", (a,))
            self.conn.commit()
        a, b, check = self.reselected(drop_line)
        self.assertEqual((check["plan_file_id"], check["status"]), (b, "over_limit"))

    def test_f02_a_row_that_had_no_plan_still_takes_a_new_one(self):
        sheet, (roll,) = self.sheet({"net_kg": "49.7"})
        self.check(sheet)
        self.assertEqual(self.current(roll)["reason"], "no_plan")
        a, _ = self.plan({"kl": 49.7}, plan_time=SENT + DAY)
        self.check(sheet, now=NOW + timedelta(hours=1))
        self.assertEqual((self.current(roll)["plan_file_id"], self.current(roll)["status"]), (a, "ok"))


class UpgradedMaychia(WeightDb):
    """TEST r1 F01/F11: a database upgraded from v2.1.2 holds `over_limit` / `ok` checks on rolls that are on Máy Chia."""
    OLD = SENT - 97 * DAY

    def legacy_roll(self, photo, **kw):
        """A 97-day-old roll that v2.1.2 weighed (it checked it as T6, over the limit), now written Máy Chia."""
        sheet, (row,) = self.sheet({"machine": "T6", "net_kg": "80"}, photo=photo, sent=self.OLD, **kw)
        self.check(sheet, now=self.OLD + DAY)
        self.assertEqual(self.current(row)["status"], "over_limit")
        self.set_cell(row, "machine", "Máy Chia")  # as an upgraded row reads: the stored check is the old one
        self.conn.execute("UPDATE sheets SET status = 'reviewed' WHERE id = ?", (sheet,))
        self.conn.commit()
        return sheet, row

    def notes(self, day):
        sheets = [build_daily_report(self.conn, day, clean=True).active,
                  *build_book(self.conn, day, day, clean=True).worksheets]
        return [str(c.value) for ws in sheets for r in ws.iter_rows() for c in r if c.value is not None]

    def test_f01_old_over_limit_maychia_rolls_are_requeued_and_stop_counting_as_lech_can(self):
        self.plan({"kl": 49.7}, plan_time=self.OLD - 2 * DAY)
        zalo, zalo_row = self.legacy_roll("zalo")
        web, web_row = self.legacy_roll("web", shift=2)
        listed = {s["id"]: s["weight"]["label"] for s in get_office_sheets(self.conn, include_all_statuses=True)}
        self.assertEqual((listed[zalo], listed[web]), ("1 lệch", "1 lệch"))  # what the upgrade would show without the fix
        self.assertEqual(len([c for c in self.notes(date(2026, 12, 13)) if OVER_LIMIT_NOTE.format(1) in c]), 4)  # 2 shifts x daily, book
        self.assertEqual(weight_runner.requeue_no_plan(self.conn, NOW), 2)
        self.assertEqual(self.queued(), sorted([zalo, web]))
        self.drain()
        for row in (zalo_row, web_row):
            check = self.current(row)
            self.assertEqual((check["status"], check["reason"], check["target_kg"]), ("no_rule", "machine_not_checked", None))
        listed = {s["id"]: s["weight"]["label"] for s in get_office_sheets(self.conn, include_all_statuses=True)}
        self.assertEqual((listed[zalo], listed[web]), ("—", "—"))
        self.assertEqual(_over_limit_rows(self.conn, zalo) | _over_limit_rows(self.conn, web), set())
        self.assertFalse([c for c in self.notes(date(2026, 12, 13)) if "lệch cân" in c])
        self.assertIsNone(weight_runner.requeue_no_plan(self.conn, NOW))

    def test_f01_old_ok_and_plan_conflict_maychia_rolls_are_requeued_too(self):
        self.plan({"kl": 49.7}, {"kl": 70})
        sheet_ok, (ok_row,) = self.sheet({"machine": "T6"}, sent=self.OLD)
        self.plan({"customer": "OTHER", "kl": 49.7}, plan_time=self.OLD - DAY)
        sheet_conflict, (conflict_row,) = self.sheet({"machine": "T6"}, sent=SENT, shift=2)
        self.check(sheet_conflict)
        self.assertEqual(self.current(conflict_row)["reason"], "plan_conflict")
        self.check(sheet_ok, now=self.OLD + DAY)
        for row in (ok_row, conflict_row):
            self.set_cell(row, "machine", "máy-chia".replace("-", " "))
        self.assertEqual(weight_runner.requeue_no_plan(self.conn, NOW), 2)
        self.drain()
        self.assertEqual([self.current(r)["reason"] for r in (ok_row, conflict_row)], ["machine_not_checked"] * 2)

    def test_f01_a_maychia_row_already_not_checked_and_other_machines_are_not_requeued(self):
        self.plan({"kl": 49.7})
        done, _ = self.sheet({"machine": "Máy Chia"})
        self.check(done)
        normal, _ = self.sheet({"machine": "T6"}, shift=2)
        self.check(normal)
        self.assertEqual(weight_runner.requeue_no_plan(self.conn, NOW), 0)
        self.assertEqual(self.queued(), [])

    def test_f01_a_sheet_whose_own_machine_is_maychia_is_requeued(self):
        self.plan({"kl": 49.7})
        sheet, (row,) = self.sheet({"machine": None, "net_kg": "80"}, machine="T6", photo="web")
        self.check(sheet)
        self.assertEqual(self.current(row)["status"], "over_limit")
        self.conn.execute("UPDATE sheets SET machine = 'Máy Chia' WHERE id = ?", (sheet,))
        self.conn.commit()
        self.assertEqual(weight_runner.requeue_no_plan(self.conn, NOW), 1)
        self.drain()
        self.assertEqual(self.current(row)["reason"], "machine_not_checked")

    def test_f11_an_invalid_only_sheet_with_a_retained_no_plan_check_is_not_queued(self):
        sheet, (row,) = self.sheet({"net_kg": "49.7"})
        self.check(sheet)
        self.assertEqual(self.current(row)["reason"], "no_plan")
        self.conn.execute("UPDATE rows SET invalid = 1 WHERE sheet_id = ?", (sheet,))
        self.conn.commit()
        live, (live_row,) = self.sheet({"net_kg": "49.7"}, shift=2)
        self.check(live)
        self.assertEqual(weight_runner.requeue_no_plan(self.conn, NOW), 1)
        self.assertEqual(self.queued(), [live])
        self.assertEqual(self.app_setting(), "1")

    def test_f11_an_invalid_maychia_row_does_not_queue_its_sheet_either(self):
        self.plan({"kl": 49.7})
        sheet, (row,) = self.sheet({"machine": "T6", "net_kg": "80"})
        self.check(sheet)
        self.set_cell(row, "machine", "Máy Chia")
        self.conn.execute("UPDATE rows SET invalid = 1 WHERE id = ?", (row,))
        self.conn.commit()
        self.assertEqual(weight_runner.requeue_no_plan(self.conn, NOW), 0)
        self.assertEqual(self.queued(), [])

    def app_setting(self):
        return self.conn.execute("SELECT value FROM app_settings WHERE key = ?", (weight_runner.REQUEUE_KEY,)).fetchone()[0]


class RequeueNoPlan(WeightDb):
    def test_a4_every_no_plan_sheet_is_queued_once_even_when_older_than_45_days(self):
        old = SENT - 60 * DAY
        sheet_old, (row_old,) = self.sheet({"net_kg": "49.7"}, sent=old)
        sheet_new, (row_new,) = self.sheet({"net_kg": "49.7"}, shift=2)
        sheet_ok, (row_ok,) = self.sheet({"customer": "OTHER"}, shift=1, page_no=2)
        self.check(sheet_old, now=old + DAY)
        self.check(sheet_new)
        self.plan({"customer": "OTHER", "kl": 49.7}, plan_time=SENT - DAY)
        self.check(sheet_ok)
        self.assertEqual(self.current(row_old)["reason"], "no_plan")
        self.assertEqual(self.queued(), [])
        self.assertEqual(weight_runner.requeue_no_plan(self.conn, NOW), 2)
        self.assertEqual(self.queued(), sorted([sheet_old, sheet_new]))
        self.drain()
        self.assertEqual(self.queued(), [])
        self.assertIsNone(weight_runner.requeue_no_plan(self.conn, NOW))
        self.assertEqual(self.queued(), [])

    def test_a4_the_requeued_old_sheet_finds_the_later_plan(self):
        old = SENT - 60 * DAY
        sheet, (row,) = self.sheet({"net_kg": "49.7"}, sent=old)
        self.check(sheet, now=old + DAY)
        file_id, _ = self.plan({"kl": 49.7}, plan_time=SENT)
        weight_runner.requeue_no_plan(self.conn, NOW)
        self.drain()
        self.assertEqual((self.current(row)["status"], self.current(row)["plan_file_id"]), ("ok", file_id))

    def test_a4_a_second_worker_start_does_not_queue_again(self):
        sheet, (row,) = self.sheet({"net_kg": "49.7"})
        self.check(sheet)
        self.assertEqual(weight_runner.requeue_no_plan(self.conn, NOW), 1)
        self.drain()
        self.assertEqual(self.current(row)["reason"], "no_plan")
        second = self.connect()
        self.assertIsNone(weight_runner.requeue_no_plan(second, NOW + DAY))
        self.assertEqual(self.queued(), [])

    def test_a4_the_worker_loop_requeues_on_its_first_pass_only_and_logs_the_count(self):
        from contextlib import redirect_stdout
        import io
        from hasc.worker.__main__ import Loop
        from hasc.worker.config import WorkerSettings
        from tests.test_worker import FakeReader

        old = SENT - 60 * DAY
        sheet, (row,) = self.sheet({"net_kg": "49.7"}, sent=old)
        self.check(sheet, now=old + DAY)
        self.plan({"kl": 49.7}, plan_time=SENT)
        out = io.StringIO()
        with redirect_stdout(out):
            Loop(self.conn, FakeReader(), self.root, self.root, WorkerSettings(), lambda: NOW).step()
            Loop(self.conn, FakeReader(), self.root, self.root, WorkerSettings(), lambda: NOW + DAY).step()
        # v2.1.4 R3.2: the no-plan sheet is also in the kg per metre pass, so each step logs its own count once
        self.assertEqual(out.getvalue().count("(no plan): 1 sheets queued once"), 1)
        self.assertEqual(out.getvalue().count("(kg per metre): 1 sheets queued once"), 1)
        self.assertEqual(self.current(row)["status"], "ok")


if __name__ == "__main__":
    unittest.main()
